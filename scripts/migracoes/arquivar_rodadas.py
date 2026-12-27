#!/usr/bin/env python3
"""Arquiva rodadas antigas em outra planilha e enxuga as abas de origem.

Motivo: em 26/12/2026 a planilha do experimento estava com 9.602.351 celulas
alocadas (limite de 10 milhoes), a maior parte rodadas repetidas.

Modos, sempre nesta ordem:
    medir     conta as celulas alocadas; falha acima de --alerta (padrao 80%)
    copiar    copia as abas inteiras para a planilha de arquivo, com carimbo
    conferir  compara origem e copia, linha a linha
    enxugar   compara de novo e so entao apaga da origem o que esta no arquivo

Regras de enxugamento:
    ultima    mantem a ultima linha de cada id_chamado E a ultima linha de cada
              linha_planilha. As duas chaves sao usadas pelos leitores
              (auditar_alinhamento_id.py le por linha), entao todo leitor que
              monta {chave: ultima linha} recebe o mesmo resultado de antes.
    esvaziar  mantem cabecalho e LINHAS_VAZIAS linhas em branco. A aba nao e
              removida porque `append_aba` a recriaria com 20.000 linhas.
    retirar   remove a aba. No arquivo ficam os valores (sem formula viva) e,
              em aba propria, o texto das formulas.

Uma linha so e apagada quando a linha de mesma posicao no arquivo e identica.
Sem --aplicar nada e gravado. `enxugar` exige tambem --confirmar ENXUGAR.
O log mostra apenas nomes de abas e contagens (o repositorio e publico).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import planilha as pl  # noqa: E402

RAIZ = Path(__file__).resolve().parents[2]
CONFIG_PADRAO = RAIZ / "config_experimento.json"

LIMITE_CELULAS = 10_000_000
LINHAS_VAZIAS = 100
BLOCO_LEITURA = 10_000
BLOCO_ESCRITA = 2_000
SUFIXO_FORMULAS = "__FORMULAS"


def montar_plano(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """{aba: {regra, id, linha}}; id e linha sao indices 0-based das colunas."""
    mm = config["multimodelo"]
    abas = config["abas_experimento"]
    plano: dict[str, dict[str, Any]] = {}
    for m in mm["modelos_leves"]:
        plano[mm["aba_classificacao"].replace("{modelo}", m)] = {
            "regra": "ultima", "id": 2, "linha": 1}
    plano[abas["snapshot_etapa_1"]] = {"regra": "ultima", "id": 2, "linha": 1}
    plano[abas["log_linha_a_linha"]] = {"regra": "esvaziar"}
    for m in [*mm["modelos_leves"], "lstm"]:
        plano[mm["aba_reclassificacao"].replace("{modelo}", m)] = {"regra": "esvaziar"}
    plano[mm["aba_turnos"].replace("TURNOS", "RECLASS_TURNOS")] = {"regra": "esvaziar"}
    for aba in config.get("arquivo_rodadas", {}).get("abas_retirar", []):
        plano[aba] = {"regra": "retirar"}
    return plano


# ---------- logica pura ----------

def aparar(linha: list[Any]) -> list[Any]:
    """Remove celulas vazias do fim; a API omite umas e devolve outras como ''."""
    fim = len(linha)
    while fim and linha[fim - 1] in ("", None):
        fim -= 1
    return ["" if c is None else c for c in linha[:fim]]


def comparar(origem: list[list[Any]], copia: list[list[Any]]) -> tuple[int, int]:
    """(linhas iguais desde o inicio, linhas divergentes na parte comum)."""
    comum = min(len(origem), len(copia))
    iguais = [aparar(origem[i]) == aparar(copia[i]) for i in range(comum)]
    divergentes = iguais.count(False)
    prefixo = iguais.index(False) if divergentes else comum
    return prefixo, divergentes


def _chave(valor: Any) -> str:
    s = str(valor if valor is not None else "").strip()
    try:
        return str(int(float(s))) if s else ""
    except (TypeError, ValueError, OverflowError):
        return s


def linhas_a_apagar(valores: list[list[Any]], col_id: int, col_linha: int,
                    arquivadas: int) -> list[int]:
    """Indices 0-based (0 = cabecalho) que sao rodadas superadas.

    Linha sem id fica. So entram linhas de indice menor que `arquivadas`.
    """
    ultimo_id: dict[str, int] = {}
    ultima_linha: dict[str, int] = {}
    sem_id = set()
    for i, r in enumerate(valores[1:], start=1):
        cid = _chave(r[col_id]) if len(r) > col_id else ""
        pos = _chave(r[col_linha]) if len(r) > col_linha else ""
        if not cid:
            sem_id.add(i)
            continue
        ultimo_id[cid] = i
        ultima_linha[pos] = i
    manter = set(ultimo_id.values()) | set(ultima_linha.values()) | sem_id
    return [i for i in range(1, min(len(valores), arquivadas)) if i not in manter]


def em_faixas(indices: list[int]) -> list[tuple[int, int]]:
    """Agrupa indices em faixas [inicio, fim) da ultima para a primeira."""
    faixas: list[list[int]] = []
    for i in sorted(indices):
        if faixas and faixas[-1][1] == i:
            faixas[-1][1] = i + 1
        else:
            faixas.append([i, i + 1])
    return [(a, b) for a, b in reversed(faixas)]


def pedidos_apagar(sheet_id: int, indices: list[int]) -> list[dict[str, Any]]:
    return [{"deleteDimension": {"range": {
        "sheetId": sheet_id, "dimension": "ROWS", "startIndex": a, "endIndex": b}}}
        for a, b in em_faixas(indices)]


def pedidos_esvaziar(sheet_id: int, linhas_grade: int, n_valores: int,
                     arquivadas: int) -> list[dict[str, Any]]:
    """Apaga as linhas arquivadas; linhas chegadas depois da copia permanecem."""
    if n_valores > arquivadas:
        return pedidos_apagar(sheet_id, list(range(1, arquivadas)))
    pedidos: list[dict[str, Any]] = [{"updateCells": {
        "range": {"sheetId": sheet_id, "startRowIndex": 1,
                  "endRowIndex": min(LINHAS_VAZIAS + 1, linhas_grade)},
        "fields": "userEnteredValue"}}]
    if linhas_grade > LINHAS_VAZIAS + 1:
        pedidos.append({"deleteDimension": {"range": {
            "sheetId": sheet_id, "dimension": "ROWS",
            "startIndex": LINHAS_VAZIAS + 1, "endIndex": linhas_grade}}})
    return pedidos


# ---------- acesso a planilha ----------

def tentar(fn, rotulo: str):
    return pl._com_retry(fn, base=30, rotulo=rotulo)  # noqa: SLF001


def abas_de(sh) -> dict[str, Any]:
    return {ws.title: ws for ws in tentar(sh.worksheets, "listar abas")}


def ler_tudo(ws, render: str = "UNFORMATTED_VALUE") -> list[list[Any]]:
    """Le a aba em blocos, preservando a posicao das linhas em branco."""
    ultima_col = pl._coluna_letra(ws.col_count)  # noqa: SLF001
    saida: list[list[Any]] = []
    for ini in range(1, ws.row_count + 1, BLOCO_LEITURA):
        fim = min(ini + BLOCO_LEITURA - 1, ws.row_count)
        bloco = tentar(lambda a=ini, b=fim: ws.get_values(
            f"A{a}:{ultima_col}{b}", value_render_option=render), f"ler {ws.title}")
        saida.extend([list(r) for r in bloco])
        saida.extend([[] for _ in range((fim - ini + 1) - len(bloco))])
    while saida and not aparar(saida[-1]):
        saida.pop()
    return saida


def escrever_valores(ws, valores: list[list[Any]], n_cols: int) -> None:
    letra = pl._coluna_letra(n_cols)  # noqa: SLF001
    for ini in range(0, len(valores), BLOCO_ESCRITA):
        bloco = [["" if c is None else c for c in r[:n_cols]] + [""] * (n_cols - len(r))
                 for r in valores[ini:ini + BLOCO_ESCRITA]]
        tentar(lambda b=bloco, i=ini: ws.update(
            range_name=f"A{i + 1}:{letra}{i + len(b)}", values=b,
            value_input_option="RAW"), f"gravar {ws.title}")


def total_celulas(abas: dict[str, Any]) -> int:
    return sum(ws.row_count * ws.col_count for ws in abas.values())


def eh_formula(texto: Any, valor: Any) -> bool:
    return isinstance(texto, str) and texto.startswith("=") and texto != valor


# ---------- modos ----------

def medir(sh, alerta: float) -> int:
    total = total_celulas(abas_de(sh))
    uso = total / LIMITE_CELULAS
    print(f"celulas alocadas: {total} ({uso:.1%} do limite)")
    if uso > alerta:
        print(f"::error::Planilha do experimento em {uso:.1%} do limite de celulas "
              f"(alerta em {alerta:.0%}). Arquive as rodadas antigas.")
        return 1
    return 0


def copiar(sh, arq, plano, carimbo: str, aplicar: bool) -> int:
    origem, destino = abas_de(sh), abas_de(arq)
    a_copiar = [a for a in plano if a in origem and f"{a}__{carimbo}" not in destino]
    novas = sum(origem[a].row_count * origem[a].col_count for a in a_copiar)
    previsto = total_celulas(destino) + novas
    print(f"abas a copiar: {len(a_copiar)} | celulas: {novas} | arquivo ficaria em {previsto}")
    if previsto > LIMITE_CELULAS * 0.95:
        print("o arquivo nao comporta a copia; use outra planilha.", file=sys.stderr)
        return 1
    for aba in a_copiar:
        ws, nome = origem[aba], f"{aba}__{carimbo}"
        print(f"  {aba}: {ws.row_count} x {ws.col_count}")
        if not aplicar:
            continue
        formulas = valores = None
        if plano[aba]["regra"] == "retirar":
            valores = ler_tudo(ws)
            formulas = ler_tudo(ws, "FORMULA")
        novo = ws.copy_to(arq.id)
        copia = arq.get_worksheet_by_id(novo["sheetId"])
        if formulas is not None:
            n = sum(eh_formula(c, valores[i][j] if i < len(valores) and j < len(valores[i]) else "")
                    for i, r in enumerate(formulas) for j, c in enumerate(r))
            erros = sum(isinstance(c, str) and c.startswith("#") and c.rstrip("!?").isupper()
                        for r in valores for c in r)
            print(f"    formulas: {n} | celulas com erro na origem: {erros}")
            if n:
                escrever_valores(copia, valores, ws.col_count)
                nome_f = f"{nome}{SUFIXO_FORMULAS}"
                ws_f = tentar(lambda: arq.add_worksheet(
                    nome_f, rows=len(formulas), cols=ws.col_count), "criar aba")
                escrever_valores(ws_f, formulas, ws.col_count)
        # O nome definitivo so entra no fim: copia interrompida nao passa por pronta.
        tentar(lambda: copia.update_title(nome), "renomear")
    print("copia concluida." if aplicar else "modo=dry-run (nada copiado).")
    return 0


def conferir_aba(origem_ws, copia_ws) -> tuple[list[list[Any]], int, bool]:
    """(valores da origem, linhas arquivadas iguais, tudo confere)."""
    valores, copia = ler_tudo(origem_ws), ler_tudo(copia_ws)
    prefixo, divergentes = comparar(valores, copia)
    ok = divergentes == 0 and len(copia) <= len(valores) and prefixo == len(copia) > 1
    print(f"  {origem_ws.title}: origem={len(valores)} copia={len(copia)} iguais={prefixo} "
          f"divergentes={divergentes} {'OK' if ok else 'NAO CONFERE'}")
    return valores, prefixo, ok


def referencias_por_formula(abas, plano) -> dict[str, int]:
    """Formulas de abas fora do plano que citam alguma aba do plano."""
    padrao = re.compile("|".join(re.escape(a) + r"(?![A-Za-z0-9_])" for a in plano))
    achados: dict[str, int] = {}
    for nome, ws in abas.items():
        if nome in plano:
            continue
        n = sum(isinstance(c, str) and c.startswith("=") and bool(padrao.search(c))
                for r in ler_tudo(ws, "FORMULA") for c in r)
        if n:
            achados[nome] = n
    return achados


def conferir(sh, arq, plano, carimbo: str) -> int:
    origem, destino = abas_de(sh), abas_de(arq)
    falhas = 0
    for aba, regra in plano.items():
        if aba not in origem:
            print(f"  {aba}: ausente na origem")
            continue
        copia = destino.get(f"{aba}__{carimbo}")
        if copia is None:
            print(f"  {aba}: SEM COPIA")
            falhas += 1
            continue
        valores, arquivadas, ok = conferir_aba(origem[aba], copia)
        falhas += not ok
        if ok and regra["regra"] == "ultima":
            fora = linhas_a_apagar(valores, regra["id"], regra["linha"], arquivadas)
            print(f"    sairiam {len(fora)} linhas em {len(em_faixas(fora))} faixas; "
                  f"ficariam {len(valores) - 1 - len(fora)}")
    refs = referencias_por_formula(origem, plano)
    print(f"formulas de outras abas que citam as abas do plano: {refs or 'nenhuma'}")
    print("conferencia OK." if not falhas and not refs else f"conferencia com pendencia: {falhas}")
    return 1 if falhas or refs else 0


def enxugar(sh, arq, plano, carimbo: str, aplicar: bool) -> int:
    origem, destino = abas_de(sh), abas_de(arq)
    antes, falhas = total_celulas(origem), 0
    for aba, regra in plano.items():
        ws, copia = origem.get(aba), destino.get(f"{aba}__{carimbo}")
        if ws is None or copia is None:
            print(f"  {aba}: pulada (sem origem ou sem copia)")
            falhas += ws is not None
            continue
        valores, arquivadas, ok = conferir_aba(ws, copia)
        if not ok or (regra["regra"] == "retirar" and len(valores) != arquivadas):
            print(f"  {aba}: nada apagado, a copia nao confere.", file=sys.stderr)
            falhas += 1
            continue
        esperado: list[list[Any]] | None = None
        if regra["regra"] == "ultima":
            fora = linhas_a_apagar(valores, regra["id"], regra["linha"], arquivadas)
            pedidos = pedidos_apagar(ws.id, fora)
            excluidas = set(fora)
            esperado = [r for i, r in enumerate(valores) if i not in excluidas]
        elif regra["regra"] == "esvaziar":
            pedidos = pedidos_esvaziar(ws.id, ws.row_count, len(valores), arquivadas)
            esperado = [valores[0], *valores[arquivadas:]]
        else:
            pedidos = [{"deleteSheet": {"sheetId": ws.id}}]
        if not aplicar or not pedidos:
            continue
        # Um unico batchUpdate por aba: ou tudo entra, ou nada entra. Sem retry,
        # porque repetir uma exclusao ja gravada apagaria outras linhas.
        sh.batch_update({"requests": pedidos})
        if esperado is not None:
            depois = ler_tudo(tentar(lambda i=ws.id: sh.get_worksheet_by_id(i), "reabrir"))
            prefixo, divergentes = comparar(esperado, depois)
            if divergentes or prefixo < len(esperado):
                print(f"  {aba}: resultado diferente do esperado; parando.", file=sys.stderr)
                return 1
            print(f"    ficou com {len(depois)} linhas, como esperado")
    depois_total = total_celulas(abas_de(sh))
    print(f"celulas antes={antes} depois={depois_total} liberadas={antes - depois_total}")
    if not aplicar:
        print("modo=dry-run (nada apagado).")
    return 1 if falhas else 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("modo", choices=["medir", "copiar", "conferir", "enxugar"])
    p.add_argument("--config", type=Path, default=CONFIG_PADRAO)
    p.add_argument("--credenciais", default=None)
    p.add_argument("--carimbo", default="", help="AAAAMMDD da copia no arquivo")
    p.add_argument("--abas", default="", help="limita a estas abas, separadas por virgula")
    p.add_argument("--alerta", type=float, default=0.80)
    p.add_argument("--aplicar", action="store_true")
    p.add_argument("--confirmar", default="")
    args = p.parse_args()

    config = json.loads(args.config.read_text(encoding="utf-8"))
    sh = pl.abrir_planilha(pl.id_planilha(config), args.credenciais)
    if args.modo == "medir":
        return medir(sh, args.alerta)

    if not re.fullmatch(r"\d{8}", args.carimbo):
        print("--carimbo AAAAMMDD e obrigatorio.", file=sys.stderr)
        return 2
    if args.modo == "enxugar" and args.aplicar and args.confirmar != "ENXUGAR":
        print("enxugar com --aplicar exige --confirmar ENXUGAR.", file=sys.stderr)
        return 2
    plano = montar_plano(config)
    if args.abas:
        pedidas = [a.strip() for a in args.abas.split(",") if a.strip()]
        fora = [a for a in pedidas if a not in plano]
        if fora:
            print(f"abas fora do plano: {fora}", file=sys.stderr)
            return 2
        plano = {a: plano[a] for a in pedidas}
    id_arquivo = os.getenv("ARQUIVO_SPREADSHEET_ID", "").strip()
    if not id_arquivo:
        print("defina ARQUIVO_SPREADSHEET_ID (Secret no CI).", file=sys.stderr)
        return 2
    arq = pl.abrir_planilha(id_arquivo, args.credenciais)
    if args.modo == "copiar":
        return copiar(sh, arq, plano, args.carimbo, args.aplicar)
    if args.modo == "conferir":
        return conferir(sh, arq, plano, args.carimbo)
    return enxugar(sh, arq, plano, args.carimbo, args.aplicar)


if __name__ == "__main__":
    raise SystemExit(main())

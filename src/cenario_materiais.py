#!/usr/bin/env python3
"""E se Materiais ficasse so com estoque, insumo e ferramenta? Continua o cenario de Projeto.

O servico comum que estava em Materiais vai para a categoria do objeto do titulo. Quem
continua sem destino entra no limbo, junto com o que sobrou das etapas anteriores.
Simulacao, so leitura da origem. Titulos e palavras vao so para a planilha restrita.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assistente_chamados as ac  # noqa: E402
import cenario_projeto as cp  # noqa: E402
import comparar_atraso_assistente as ca  # noqa: E402
import planilha  # noqa: E402
from piores_casos import COMUNS  # noqa: E402

MATERIAIS = "Suprimentos / Apoio Técnico > Materiais"
ESTOQUE = "Suprimentos / Apoio Técnico > Material de estoque, insumo e ferramenta"
ANTES, DEPOIS = "Com Elaboração de projeto e sem Limpeza", "E Materiais só com estoque, insumo e ferramenta"
_MATERIAL = re.compile(r"\b((?<!restos de )materia(l|is)|insumos?|estoque|almoxarifado|suprimentos)\b")
LIMBO = "Sem destino"
CAB_RESUMO = [*cp.CAB_RESUMO[:-1], "Acerto nos chamados que eram de Materiais, sorteado"]
CAB_LISTA = ["ID Chamado", "Ano", "Título", "Categoria corrigida hoje", "Como ficaria", "Motivo", "Sua avaliação"]
CAB_LIMBO = ["ID Chamado", "Ano", "Título", "Categoria corrigida hoje", "Etapa", "Palavras do título", "Para onde as palavras apontam", "Sua avaliação"]
CAB_PALAVRAS = ["Palavra", "Chamados no limbo", "Chamados com destino que usam a palavra", "Categoria que mais usa", "Parte da palavra nessa categoria", "Situação"]


def regras(ps) -> list:
    extras = (("ferramenta ou insumo", ESTOQUE, r"cimento|areia|pregos?|parafusos?|abracadeiras?|carro de mao|andaimes?|extensao|cones?|transformador\w*|lona|escada|cola"),
              ("entulho", "Área Externa e Ambiental > Poda, roçagem, drenagem e área externa", r"restos de materia(l|is)"),
              ("suporte", ps.ASSENTO, r"porta papel|suportes?|estantes?|prateleiras?|lousa|tvs?"),
              ("chave", ps.propor(ps.EP + "Esquadrias, porta, portão e janelas"), r"chaves?"),
              ("cloro", ps.propor(ps.HI + "ETA / ETE"), r"cloro"), ("filtro", ps.propor(ps.HIDRAULICA), r"filtros?"),
              ("telha", ps.GOTEIRA, r"telhas?"), ("outro setor", ps.FORA, r"hdmi|maquina fotografica|telefone"))
    return [(k, d, re.compile(rf"\b({v})\b")) for k, d, v in extras] + cp.regras(ps)


def cenarios(regs, y, ps) -> tuple[dict, np.ndarray, list, np.ndarray]:
    alvos, _, _ = cp.cenarios(regs, y, ps)
    antes, R = alvos[cp.COM], regras(ps)
    depois, motivo, eram = antes.copy(), [""] * len(antes), antes == MATERIAIS
    for i, c in enumerate(antes):
        t = ac.norm(regs[i]["titulo"])
        if eram[i]:
            motivo[i], depois[i] = ("material ou estoque", ESTOQUE) if _MATERIAL.search(t) else cp.objeto(regs[i]["titulo"], R)
        elif c is None and alvos[cp.AGORA][i] == cp.LIMPEZA and _MATERIAL.search(t):
            motivo[i], depois[i] = "saiu do limbo, material ou estoque", ESTOQUE
    return {ANTES: antes, DEPOIS: depois}, eram, motivo, alvos[cp.AGORA]


def palavras(titulo: str) -> list[str]:
    return [w for w in dict.fromkeys(re.findall(r"[a-z]{4,}", ac.norm(titulo))) if w not in COMUNS]


def limbo(regs, y, z, origem, ps, minimo: int = 5, parte: float = 0.5) -> tuple[list, list]:
    usa: dict = {}
    for r, c in zip(regs, z):
        if c is not None:
            for w in palavras(r["titulo"]):
                usa.setdefault(w, Counter())[c] += 1
    presos = [i for i, c in enumerate(z) if c is None]
    cont = Counter(w for i in presos for w in palavras(regs[i]["titulo"]))

    def casa(w):
        v = usa.get(w, Counter())
        total = sum(v.values())
        c, q = v.most_common(1)[0] if v else ("", 0)
        return total, c, q / total if total else 0.0

    linhas = []
    for w, q in cont.items():
        total, c, p = casa(w)
        linhas.append([w, q, total, c, round(p, 4), "Só no limbo" if not total else "Rara, menos de 5 chamados" if total < minimo else "Aponta uma categoria" if p >= parte else "Espalhada em várias"])
    linhas.sort(key=lambda r: (-r[1], r[5], r[0]))
    lista = []
    for i in presos:
        P = palavras(regs[i]["titulo"])
        aponta = [f"{w}, {c.split(' > ')[-1]} ({p:.0%})" for w in P for total, c, p in [casa(w)] if total >= minimo and p >= parte]
        lista.append([regs[i]["id"], regs[i]["abertura"].year, str(regs[i]["titulo"])[:150], y[i], "Materiais" if origem[i] == MATERIAIS else "Projeto e Limpeza", ", ".join(P), "; ".join(aponta), "Pendente"])
    return sorted(lista, key=lambda r: (r[6] == "", r[4], r[1])), linhas


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--credenciais", default=None)
    ap.add_argument("--aplicar", action="store_true")
    args = ap.parse_args()
    import proposta_segunda as ps
    config = json.loads((planilha.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    sh = planilha.abrir_planilha(planilha.id_planilha(config), args.credenciais)
    hist = planilha.abrir_planilha(os.environ["HISTORICO_SPREADSHEET_ID"], args.credenciais)
    regs, y, grupos = ca.montar(sh, hist, config)
    alvos, eram, motivo, origem = cenarios(regs, y, ps)
    z = alvos[DEPOIS]
    print("DESTINO " + json.dumps(Counter(str(c) for c, e in zip(z, eram) if e).most_common(), ensure_ascii=False))
    print("MOTIVO " + json.dumps(Counter(m for m in motivo if m).most_common(), ensure_ascii=False))
    lista_limbo, lista_palavras = limbo(regs, y, z, origem, ps)
    print("LIMBO " + json.dumps({"chamados": len(lista_limbo), "por etapa": Counter(r[4] for r in lista_limbo), "com pista": sum(bool(r[6]) for r in lista_limbo),
                                 "palavras": len(lista_palavras), "situacao": Counter(r[5] for r in lista_palavras)}, ensure_ascii=False))
    resumo, categorias, pares = cp.medir(regs, y, grupos, alvos, eram, base=ANTES, final=DEPOIS)
    for nome, linhas in (("RESUMO", [CAB_RESUMO] + resumo), ("PARES", pares), ("CATEGORIA", categorias)):
        for r in linhas:
            print(f"{nome} " + json.dumps(r, ensure_ascii=False))
    if not args.aplicar:
        print("modo=dry-run (nada gravado).")
        return 0
    lista = [[regs[i]["id"], regs[i]["abertura"].year, str(regs[i]["titulo"])[:150], y[i], z[i] or LIMBO, motivo[i], "Pendente"] for i, m in enumerate(motivo) if m]
    lista.sort(key=lambda r: (r[4] != LIMBO, r[4] == ESTOQUE, r[4], r[1]))
    destino = planilha.abrir_planilha(os.environ["ASSISTENTE_SPREADSHEET_ID"], args.credenciais)
    ac.gravar(destino, "Cenário Materiais, resumo", CAB_RESUMO, resumo, [4, 5, 6, 7, 8, 9, 10])
    ac.gravar(destino, "Cenário Materiais, chamados", CAB_LISTA, lista, [])
    ac.gravar(destino, "Limbo, chamados", CAB_LIMBO, lista_limbo, [])
    ac.gravar(destino, "Limbo, palavras", CAB_PALAVRAS, lista_palavras, [5])
    print("abas gravadas.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

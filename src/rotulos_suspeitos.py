#!/usr/bin/env python3
"""Lista os chamados cuja categoria conferida destoa do texto, para uma pessoa conferir.

Dois sinais, nenhum deles viu o rotulo do proprio chamado: o motor, treinado sem a parte
em que o chamado esta (5 partes, textos iguais juntos), e os dez chamados mais parecidos.
Alta: o motor passa de 80% e a categoria indicada e a mais comum entre os parecidos.
Media: so um dos dois. Texto como na abertura. A lista aponta, quem decide e a pessoa.
Nada e gravado por cima de uma avaliacao ja preenchida.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from joblib import Parallel, delayed

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assistente_chamados as ac  # noqa: E402
import cenario_materiais as cm  # noqa: E402
import comparar_atraso_assistente as ca  # noqa: E402
import construir_grupos_textuais as cgt  # noqa: E402
import planilha  # noqa: E402
from hierarquia_categorias import Hierarquia  # noqa: E402
from modelo_proprio import hash_estavel  # noqa: E402
from prova_cega import limpo  # noqa: E402
from tipo_manutencao import familia  # noqa: E402
from visao_chamado import Vetores, so_pedido, visao  # noqa: E402

LIMITE, VIZINHOS, PREVENTIVA = 0.8, 10, "Manutenção Preventiva"
ABA, ABA_RESUMO = "Rótulos suspeitos", "Rótulos suspeitos, resumo"
CAB = ["Prioridade", "ID Chamado", "Ano", "Título", "Descrição na abertura", "Categoria corrigida hoje", "Como ficaria", "O texto indica", "Confiança do motor",
       "Parecidos com a categoria indicada, de 10", "Tipo de troca", "De onde vem a categoria", "Sua avaliação", "Motivo"]
CAB_RESUMO = ["Como ficaria", "O texto indica", "Alta", "Média", "Total"]


def indicar(regs, z, grupos, k: int = 5, jobs: int = 4) -> tuple[np.ndarray, np.ndarray]:
    parte, vis = (np.array([hash_estavel(g, 7) for g in grupos]) * k).astype(int), [visao(r, 0) for r in regs]
    quem, conf = np.empty(len(z), dtype=object), np.zeros(len(z))

    def uma(i):
        a, b = np.flatnonzero(parte != i), np.flatnonzero(parte == i)
        V = Vetores(ca.BASE)
        X, T = V.fit_transform([vis[j] for j in a]), V.transform([vis[j] for j in b])
        m = Hierarquia(peso="balanced").treinar(X, z[a])
        rigido, solto = m.pesos(T, True).argmax(axis=1), m.pesos(T, False)
        return b, m.classes_[rigido], solto[np.arange(len(b)), rigido]

    for b, p, c in Parallel(n_jobs=jobs)(delayed(uma)(i) for i in range(k)):
        quem[b], conf[b] = p, c
    return quem, conf


def votos(regs, z, grupos, alvos, k: int = VIZINHOS, bloco: int = 400) -> list[Counter]:
    """Categoria dos k mais parecidos, um por texto, fora os de texto igual ao do chamado."""
    X, saida = Vetores(ca.BASE).fit_transform([visao(r, 0) for r in regs]).tocsr(), []
    for i in range(0, len(alvos), bloco):
        parte = alvos[i: i + bloco]
        for linha, t in zip((X[parte] @ X.T).toarray(), parte):
            usados, v = {grupos[t]}, Counter()
            for j in np.argsort(-linha):
                if linha[j] <= 0 or sum(v.values()) == k:
                    break
                if grupos[j] not in usados:
                    usados.add(grupos[j])
                    v[z[j]] += 1
            saida.append(v)
    return saida


def prioridade(conf: float, indicada: str, v: Counter, limite: float = LIMITE) -> str:
    comum = bool(v) and v[indicada] == max(v.values())
    return "Alta" if conf >= limite and comum else "Média" if conf >= limite or comum else ""


def principal(y, z) -> dict:
    """Para onde vai a maior parte de cada categoria de hoje; sair disso foi a regra, e nao so o nome."""
    conta: dict = {}
    for a, b in zip(y, z):
        conta.setdefault(a, Counter())[b] += 1
    return {a: c.most_common(1)[0][0] for a, c in conta.items()}


def montar_lista(regs, y, z, grupos, conferencia: dict) -> tuple[list, list, dict]:
    quem, conf = indicar(regs, z, grupos)
    alvos, maior = np.flatnonzero(quem != z), principal(y, z)
    linhas = []
    for i, v in zip(alvos, votos(regs, z, grupos, alvos)):
        p = prioridade(conf[i], quem[i], v)
        if not p:
            continue
        a, b = familia(z[i]) == PREVENTIVA, familia(quem[i]) == PREVENTIVA
        tipo = "Preventiva ou corretiva" if a != b else "Mesmo grupo" if familia(z[i]) == familia(quem[i]) else "Outro grupo"
        origem = "Regra do cenário novo" if maior[y[i]] != z[i] else conferencia.get(regs[i]["id"], "")
        linhas.append([p, regs[i]["id"], regs[i]["abertura"].year, limpo(regs[i]["titulo"], 160), limpo(so_pedido(regs[i]["descricao"]).removeprefix("Descrição - "), 300),
                       y[i], z[i], quem[i], round(float(conf[i]), 4), v[quem[i]], tipo, origem, "Pendente", ""])
    pares = Counter((r[6], r[7]) for r in linhas)
    linhas.sort(key=lambda r: (r[0] != "Alta", -pares[(r[6], r[7])], r[6], r[7], -r[8]))
    alta = Counter((r[6], r[7]) for r in linhas if r[0] == "Alta")
    resumo = [[a, b, alta[(a, b)], q - alta[(a, b)], q] for (a, b), q in sorted(pares.items(), key=lambda x: (-alta[x[0]], -x[1], x[0]))]
    return linhas, resumo, {"chamados": len(z), "motor discorda": len(alvos), "alta": sum(r[0] == "Alta" for r in linhas), "media": sum(r[0] != "Alta" for r in linhas)}


def ja_avaliada(destino) -> bool:
    if ABA not in [w.title for w in destino.worksheets()]:
        return False
    return any(str(r["Sua avaliação"]).strip() not in ("", "Pendente") or str(r["Motivo"]).strip() for r in ac.ler_colunas(destino, ABA, ["Sua avaliação", "Motivo"]))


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
    conferencia = {ac.chave(r["id"]): "Corrigida na conferência" if r["categoria_manual"] and cgt.referencia_humana(r) == r["categoria_manual"] != r["categoria_historica"]
                   else "Mantida na conferência" for r in cgt.ler_registros(sh, config)}
    z = cm.cenarios(regs, y, ps)[0][cm.DEPOIS]
    fica = [i for i, c in enumerate(z) if c is not None]
    regs, y, grupos, z = [regs[i] for i in fica], [y[i] for i in fica], [grupos[i] for i in fica], z[fica]
    linhas, resumo, conta = montar_lista(regs, y, z, grupos, conferencia)
    print("SUSPEITOS " + json.dumps(conta, ensure_ascii=False))
    print("PRINCIPAL " + json.dumps({a: b for a, b in principal(y, z).items() if a != b}, ensure_ascii=False))
    for n, c in (("TIPO", 10), ("ORIGEM", 11), ("ANO", 2)):
        print(f"{n} " + json.dumps(sorted(Counter(f"{r[0]} {r[c]}" for r in linhas).items()), ensure_ascii=False))
    for r in resumo[:25]:
        print("PAR " + json.dumps(r, ensure_ascii=False))
    if not args.aplicar:
        print("modo=dry-run (nada gravado).")
        return 0
    destino = planilha.abrir_planilha(os.environ["ASSISTENTE_SPREADSHEET_ID"], args.credenciais)
    if ja_avaliada(destino):
        print("a lista ja tem avaliacao preenchida, nada gravado.")
        return 1
    ac.gravar(destino, ABA, CAB, linhas, [9])
    ac.gravar(destino, ABA_RESUMO, CAB_RESUMO, resumo, [])
    print("abas gravadas.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

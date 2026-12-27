#!/usr/bin/env python3
"""Lado a lado: a categoria de hoje e a que ficaria com a segunda proposta de nomes.

Mede de novo as situacoes e, com --aplicar, grava tres abas na planilha restrita do
assistente. O log so tem agregados. Nada e gravado nos chamados nem no GLPI.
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
from sklearn.metrics import accuracy_score, f1_score

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assistente_chamados as ac  # noqa: E402
import comparar_atraso_assistente as ca  # noqa: E402
import planilha  # noqa: E402
from hierarquia_categorias import Hierarquia  # noqa: E402
from separar_tomada import GRUPOS, TOMADA, separar  # noqa: E402
from visao_chamado import Vetores, visao  # noqa: E402

HOJE, DEPOIS = "Como está hoje", "Como ficaria"
SEPARADA = ", com tomada separada"
JANELAS = ((0.7, 0.8), (0.8, 0.9), (0.9, 1.0))
CAB_RESUMO = ["Situação", "Categorias", "Acerto, 70% sorteado", "F1 das categorias em média, 70% sorteado", "Acerto em chamados novos", "F1 das categorias em média, chamados novos"]
CAB_CATEGORIAS = ["Categoria hoje", "Chamados hoje", "Acerto hoje", "F1 hoje", "Como ficaria", "Chamados que vão desta para ela", "O que muda",
                  "Total de chamados como ficaria", "Acerto como ficaria", "F1 como ficaria", "Amostra"]
CAB_CHAMADOS = ["ID Chamado", "Ano", "Categoria hoje", "Como ficaria", "O que muda", "Se tomada for separada"]


def o_que_muda(hoje: str, depois: str, ps) -> str:
    if hoje == depois:
        return "Nada"
    return "Só o nome ou junção" if ps.ler_nova(ps.propor(hoje)) == depois else "Vai para outra categoria"


def montar_abas(regs, y, grupos, ps, jobs: int = 4) -> tuple[list, list, list]:
    y = np.array(y, dtype=object)
    titulo = [ac.norm(r["titulo"]) for r in regs]
    depois = np.array([ps.nova(c, r["titulo"]) for c, r in zip(y, regs)], dtype=object)
    com_tomada = np.array([bool(GRUPOS[0][1].search(t)) for t in titulo])
    eletrica = ps.ler_nova(ps.propor(ps.TOMADAS))
    alvos = {HOJE: y, HOJE + SEPARADA: np.array([separar(c, t) for c, t in zip(y, titulo)], dtype=object),
             DEPOIS: depois, DEPOIS + SEPARADA: np.array([TOMADA if c == eletrica and k else c for c, k in zip(depois, com_tomada)], dtype=object)}
    o, n = np.argsort([r["abertura"].timestamp() for r in regs], kind="stable"), len(y)
    partes = [ca.sortear(y, grupos, s, True) for s in (1, 2, 3)] + [(o[: int(n * i)], o[int(n * i): int(n * f)]) for i, f in JANELAS]
    vis = [visao(r, 0) for r in regs]

    def rodada(a, b):
        V = Vetores(ca.BASE)
        X, T = V.fit_transform([vis[k] for k in a]), V.transform([vis[k] for k in b])
        return {m: Hierarquia(peso="balanced").treinar(X, z[a]).prever(T, True) for m, z in alvos.items()}

    S = Parallel(n_jobs=jobs)(delayed(rodada)(a, b) for a, b in partes)
    resumo = []
    for m, z in alvos.items():
        v = [(z[b].astype(str), s[m].astype(str)) for (_, b), s in zip(partes, S)]
        ac_, f1 = [accuracy_score(p, q) for p, q in v], [f1_score(p, q, average="macro", zero_division=0) for p, q in v]
        resumo.append([m, len(set(z)), *(round(float(np.mean(x)), 4) for x in (ac_[:3], f1[:3], ac_[3:], f1[3:]))])

    def medir(m):
        z, saida = alvos[m], {}
        for c in set(z):
            p, q = [z[b] == c for _, b in partes[:3]], [s[m] == c for s in S[:3]]
            total = sum(int(x.sum()) for x in p)
            saida[c] = (round(sum(int((x & w).sum()) for x, w in zip(p, q)) / total, 4) if total else "",
                        round(float(np.mean([f1_score(x, w, zero_division=0) for x, w in zip(p, q)])), 4), total / 3)
        return saida

    antes, novo = medir(HOJE), medir(DEPOIS)
    n_hoje, n_depois, pares = Counter(y), Counter(depois), Counter(zip(y, depois))
    categorias = [[c, n_hoje[c], *antes[c][:2], d, q, o_que_muda(c, d, ps), n_depois[d], *novo[d][:2],
                   "Pequena, menos de 30 no teste" if min(antes[c][2], novo[d][2]) < 30 else ""]
                  for (c, d), q in sorted(pares.items(), key=lambda x: (x[0][0], -x[1]))]
    ordem = {"Vai para outra categoria": 0, "Só o nome ou junção": 1, "Nada": 2}
    chamados = [[r["id"], r["abertura"].year, c, d, o_que_muda(c, d, ps), TOMADA if t != d else ""]
                for r, c, d, t in zip(regs, y, depois, alvos[DEPOIS + SEPARADA])]
    chamados.sort(key=lambda x: (ordem[x[4]], x[2], x[3], x[1]))
    return resumo, categorias, chamados


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--credenciais", default=None)
    ap.add_argument("--aplicar", action="store_true")
    args = ap.parse_args()
    import proposta_segunda as ps
    config = json.loads((planilha.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    sh = planilha.abrir_planilha(planilha.id_planilha(config), args.credenciais)
    hist = planilha.abrir_planilha(os.environ["HISTORICO_SPREADSHEET_ID"], args.credenciais)
    resumo, categorias, chamados = montar_abas(*ca.montar(sh, hist, config), ps)
    print("RESUMO " + json.dumps([CAB_RESUMO] + resumo, ensure_ascii=False))
    for r in categorias:
        print("CATEGORIA " + json.dumps(r, ensure_ascii=False))
    print(f"CHAMADOS linhas={len(chamados)} o que muda={dict(Counter(r[4] for r in chamados))} tomada={sum(bool(r[5]) for r in chamados)}")
    if not args.aplicar:
        print("modo=dry-run (nada gravado).")
        return 0
    destino = planilha.abrir_planilha(os.environ["ASSISTENTE_SPREADSHEET_ID"], args.credenciais)
    ac.gravar(destino, "Hoje e depois, resumo", CAB_RESUMO, resumo, [3, 4, 5, 6])
    ac.gravar(destino, "Hoje e depois, categorias", CAB_CATEGORIAS, categorias, [3, 4, 9, 10])
    ac.gravar(destino, "Hoje e depois, chamados", CAB_CHAMADOS, chamados, [])
    print("abas gravadas.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

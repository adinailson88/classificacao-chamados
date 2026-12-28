#!/usr/bin/env python3
"""Abre as categorias mais fracas da segunda proposta. So leitura das planilhas de origem.

Cada chamado e respondido por um modelo que nao o viu (5 partes, textos iguais juntos).
Palavras e titulos vao so para a planilha restrita; o log tem apenas contagens.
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
from joblib import Parallel, delayed
from sklearn.metrics import f1_score

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assistente_chamados as ac  # noqa: E402
import comparar_atraso_assistente as ca  # noqa: E402
import planilha  # noqa: E402
from hierarquia_categorias import Hierarquia  # noqa: E402
from modelo_proprio import hash_estavel  # noqa: E402
from visao_chamado import Vetores, visao  # noqa: E402

PERIODOS = (("até 2018", 0, 2018), ("2019 a 2021", 2019, 2021), ("2022 a 2024", 2022, 2024), ("2025 e 2026", 2025, 2026))
CAB_CASOS = ["Como ficaria", "Chamados", "Acerto", "F1", "De onde vêm", "Para onde o modelo manda os que erra", "De quem ele puxa por engano",
             *(p[0].capitalize() for p in PERIODOS), "Sem objeto conhecido no título", "Títulos com até 2 palavras"]
CAB_PALAVRAS = ["Como ficaria", "Palavra", "Chamados desta com a palavra", "Parte desta categoria", "Chamados no total com a palavra", "Parte da palavra que cai nesta", "Outra categoria que mais usa a palavra"]
CAB_LISTA = ["Como ficaria", "ID Chamado", "Ano", "Título", "Categoria corrigida hoje", "O modelo respondeu", "Acertou"]
COMUNS = set("para com que por uma um dos das nos nas pelo pela sala bloco campus esta este essa esse foram favor solicito solicitacao solicitamos gentileza bom boa dia tarde noite prezados prezado "
             "nao sao como mais muito tambem ser foi tem estao necessario necessaria servico manutencao ufsb universidade predio".split())


def curto(c: str) -> str:
    return c.split(" > ")[-1] + (", na preventiva" if c.startswith("Manutenção Preventiva") else "")


def lista(contagem: Counter, total: int, n: int = 5) -> str:
    return "; ".join(f"{curto(c)} {q} ({q / total:.0%})" for c, q in contagem.most_common(n)) if total else ""


def responder(regs, z, grupos, jobs: int = 4, k: int = 5) -> np.ndarray:
    parte = (np.array([hash_estavel(g, 7) for g in grupos]) * k).astype(int)
    vis, saida = [visao(r, 0) for r in regs], np.empty(len(z), dtype=object)

    def uma(i):
        a, b = np.flatnonzero(parte != i), np.flatnonzero(parte == i)
        V = Vetores(ca.BASE)
        X, T = V.fit_transform([vis[j] for j in a]), V.transform([vis[j] for j in b])
        return b, Hierarquia(peso="balanced").treinar(X, z[a]).prever(T, True)

    for b, p in Parallel(n_jobs=jobs)(delayed(uma)(i) for i in range(k)):
        saida[b] = p
    return saida


def dissecar(regs, y, z, prev, ps, corte: float = 0.75) -> tuple[list, list, list]:
    y, z, prev = (np.array(v, dtype=object) for v in (y, z, prev))
    titulo = [ac.norm(r["titulo"]) for r in regs]
    termos = [{w for w in re.findall(r"[a-z]{4,}", f"{t} {ac.norm(r['descricao'])}") if w not in COMUNS} for t, r in zip(titulo, regs)]
    ano, total = np.array([r["abertura"].year for r in regs]), Counter(w for s in termos for w in s)
    onde: dict = {}
    for s, c in zip(termos, z):
        for w in s:
            onde.setdefault(w, Counter())[c] += 1
    f1 = {c: f1_score(z == c, prev == c, zero_division=0) for c in set(z)}
    casos, palavras, chamados = [], [], []
    for c in sorted((c for c in f1 if f1[c] < corte), key=lambda c: -np.sum(z == c) * (1 - f1[c])):
        k, puxa = np.flatnonzero(z == c), np.flatnonzero((z != c) & (prev == c))
        erra = k[prev[k] != c]
        casos.append([c, len(k), round(1 - len(erra) / len(k), 4), round(float(f1[c]), 4), lista(Counter(y[k]), len(k)), lista(Counter(prev[erra]), len(k)),
                      lista(Counter(z[puxa]), len(puxa)), *(int(np.sum((ano[k] >= a) & (ano[k] <= b))) for _, a, b in PERIODOS),
                      round(float(np.mean([ps.objeto_citado(titulo[i])[1] is None for i in k])), 4) if c == ps.PISO else "", round(float(np.mean([len(titulo[i].split()) <= 2 for i in k])), 4)])
        dentro = Counter(w for i in k for w in termos[i])
        fortes = [(w, q) for w, q in dentro.items() if q >= max(4, 0.03 * len(k)) and q / total[w] >= 2 * len(k) / len(z)]
        for w, q in sorted(fortes, key=lambda x: -x[1])[:15]:
            fora = Counter({d: n for d, n in onde[w].items() if d != c}).most_common(1)
            palavras.append([c, w, q, round(q / len(k), 4), total[w], round(q / total[w], 4), f"{curto(fora[0][0])} {fora[0][1]}" if fora else ""])
        for i in sorted(k, key=lambda i: (prev[i] == c, prev[i], ano[i])):
            chamados.append([c, regs[i]["id"], int(ano[i]), str(regs[i]["titulo"])[:150], y[i], prev[i], "Sim" if prev[i] == c else "Não"])
    return casos, palavras, chamados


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
    z = np.array([ps.nova(c, r["titulo"]) for c, r in zip(y, regs)], dtype=object)
    prev = responder(regs, z, grupos)
    casos, palavras, chamados = dissecar(regs, y, z, prev, ps)
    print(f"chamados={len(z)} categorias={len(set(z))} acerto={np.mean(z == prev):.4f} casos={len(casos)} chamados nos casos={len(chamados)} "
          f"erros nos casos={sum(r[6] == 'Não' for r in chamados)} de {np.sum(z != prev)} palavras={len(palavras)}")
    for r in casos:
        print("CASO " + json.dumps(r, ensure_ascii=False))
    if not args.aplicar:
        print("modo=dry-run (nada gravado).")
        return 0
    destino = planilha.abrir_planilha(os.environ["ASSISTENTE_SPREADSHEET_ID"], args.credenciais)
    ac.gravar(destino, "Piores casos", CAB_CASOS, casos, [3, 4, 12, 13])
    ac.gravar(destino, "Piores casos, palavras", CAB_PALAVRAS, palavras, [4, 6])
    ac.gravar(destino, "Piores casos, chamados", CAB_LISTA, chamados, [])
    print("abas gravadas.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

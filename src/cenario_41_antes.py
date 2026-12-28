#!/usr/bin/env python3
"""As 41 categorias medidas com a categoria de antes da correcao do autor.

A mesma regra que leva a categoria corrigida para as 41 e aplicada a categoria que o chamado
tinha antes. Os dois rotulos respondem pelos mesmos chamados e pelas mesmas divisoes, com o
texto que existe na abertura. So le as planilhas e imprime agregados, nada e gravado.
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
from sklearn.metrics import cohen_kappa_score, f1_score

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cenario_41 as c4  # noqa: E402
import cenario_materiais as cm  # noqa: E402
import comparar_atraso_assistente as ca  # noqa: E402
import planilha  # noqa: E402
import proposta_taxonomia as ps  # noqa: E402
from cenario_projeto import AGORA, JANELAS  # noqa: E402
from hierarquia_categorias import Hierarquia  # noqa: E402
from visao_chamado import Vetores, visao  # noqa: E402

HOJE, SEGUNDA, S43, S41 = "Nomes de hoje", "Segunda proposta", "43 categorias", "41 categorias"
ANTES, CORRIGIDA = "antes da correcao", "corrigida"


def situacoes(regs, y) -> dict:
    """Rotulo de cada situacao; None marca quem ficou sem destino."""
    y = np.array(y, dtype=object)
    alvos, _, _, segunda = cm.cenarios(regs, y, ps)
    z = alvos[cm.DEPOIS]
    return {HOJE: y, SEGUNDA: segunda, S43: z, S41: c4.trocar(z, c4.mapas(ps)[c4.C41])}


def iguais_minimo(regs, original: dict, minimo: int = 5) -> list[dict]:
    regs = [r for r in regs if original.get(r["id"])]
    a, b = Counter(original[r["id"]] for r in regs), Counter(r["ref"] for r in regs)
    return [r for r in regs if a[original[r["id"]]] >= minimo and b[r["ref"]] >= minimo]


def prever(regs, grupos, rotulos: dict, jobs: int = 4) -> tuple[list, list]:
    """Tres sorteios 70/30 e tres periodos so com o passado, iguais para todos os rotulos."""
    o, n = np.argsort([r["abertura"].timestamp() for r in regs], kind="stable"), len(regs)
    partes = [ca.sortear(rotulos[ANTES][HOJE], grupos, s, True) for s in (1, 2, 3)] + [(o[: int(n * i)], o[int(n * i): int(n * f)]) for i, f in JANELAS]
    partes, vis = [(np.asarray(a), np.asarray(b)) for a, b in partes], [visao(r, 0) for r in regs]

    def rodada(a, b):
        V = Vetores(ca.BASE)
        X, T = V.fit_transform([vis[k] for k in a]), V.transform([vis[k] for k in b])
        return {(q, m): Hierarquia(peso="balanced").treinar(X, z[a].astype(str)).prever(T, True) for q, v in rotulos.items() for m, z in v.items()}

    return partes, Parallel(n_jobs=jobs)(delayed(rodada)(a, b) for a, b in partes)


def medir(rotulos: dict, partes: list, S: list) -> dict:
    def nota(treino, gabarito, m):
        z = rotulos[gabarito][m]
        L = [(np.mean(z[b] == s[treino, m]), cohen_kappa_score(z[b].astype(str), s[treino, m].astype(str)),
              f1_score(z[b].astype(str), s[treino, m].astype(str), average="macro", zero_division=0)) for (_, b), s in zip(partes, S)]
        L = np.array(L)
        return {"sorteio": [round(float(v), 4) for v in L[:3].mean(axis=0)], "novos": [round(float(v), 4) for v in L[3:].mean(axis=0)],
                "partes": [round(float(v), 4) for v in L[:, 0]]}

    def nome(q, c, fatia):
        z, v = rotulos[q][S41], []
        for (_, b), s in list(zip(partes, S))[fatia]:
            k, p = z[b] == c, s[q, S41] == c
            if k.any():
                v.append((k.sum(), np.mean(p[k]), f1_score(k, p, zero_division=0)))
        return [round(float(x), 4) for x in np.mean(v, axis=0)] if v else ["", "", ""]

    resumo = [{"rotulo": q, "situacao": m, "categorias": len(set(z)), **nota(q, q, m)} for q, v in rotulos.items() for m, z in v.items()]
    cruzado = [{"treino": t, "gabarito": g, **nota(t, g, S41)} for t in rotulos for g in rotulos]
    nomes = [{"nome": c, "chamados": {q: int(np.sum(rotulos[q][S41] == c)) for q in rotulos},
              "sorteio": {q: nome(q, c, slice(0, 3)) for q in rotulos}, "novos": {q: nome(q, c, slice(3, 6)) for q in rotulos}}
             for c in sorted(set(rotulos[ANTES][S41]) | set(rotulos[CORRIGIDA][S41]))]
    return {"RESUMO": resumo, "CRUZADO": cruzado, "NOME": nomes}


def correcoes(rotulos: dict) -> dict:
    """Das correcoes do autor, quantas a regra ja faz sozinha partindo da categoria de antes."""
    a, b = rotulos[ANTES], rotulos[CORRIGIDA]
    k = a[HOJE] != b[HOJE]
    prev = np.array([x.startswith(ps.MP) != y.startswith(ps.MP) for x, y in zip(a[HOJE], b[HOJE])])
    resta = a[S41] != b[S41]
    return {"n": len(k), "corrigidos": int(k.sum()), "destes, entre corretiva e preventiva": int(prev.sum()),
            "ainda diferentes nas 41": int((k & resta).sum()), "destes, entre corretiva e preventiva nas 41": int((prev & resta).sum()),
            "maiores": Counter(f"{x} -> {y}" for x, y in zip(a[S41][resta], b[S41][resta])).most_common(8)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--credenciais", default=None)
    args = ap.parse_args()
    config = json.loads((planilha.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    sh = planilha.abrir_planilha(planilha.id_planilha(config), args.credenciais)
    hist = planilha.abrir_planilha(os.environ["HISTORICO_SPREADSHEET_ID"], args.credenciais)
    original = ps.ler_originais(sh, config)
    regs = iguais_minimo(ca.montar(sh, hist, config, 0)[0], original)
    rotulos = {ANTES: situacoes(regs, [original[r["id"]] for r in regs]), CORRIGIDA: situacoes(regs, [r["ref"] for r in regs])}
    fica = np.array([a is not None and b is not None for a, b in zip(rotulos[ANTES][S43], rotulos[CORRIGIDA][S43])])
    print("BASE " + json.dumps({"n": len(regs), "sem destino": {q: int(sum(c is None for c in v[S43])) for q, v in rotulos.items()}, "na conta": int(fica.sum())}, ensure_ascii=False))
    regs = [r for r, f in zip(regs, fica) if f]
    rotulos = {q: {m: z[fica] for m, z in v.items()} for q, v in rotulos.items()}
    print("CORRECOES " + json.dumps(correcoes(rotulos), ensure_ascii=False))
    for nome, linhas in medir(rotulos, *prever(regs, [r["grupo"] for r in regs], rotulos)).items():
        for r in linhas:
            print(f"{nome} " + json.dumps(r, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

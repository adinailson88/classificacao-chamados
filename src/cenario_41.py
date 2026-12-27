#!/usr/bin/env python3
"""E se Camera e Ventilador nao virassem categorias? Continua o cenario de Materiais.

Camera entra em Ponto de rede. Ventilador e exaustor entram na corretiva de ar condicionado
split, que troca de nome. A linha "lido como 41" pega as respostas do modelo de 43 e junta os
nomes depois, para separar o que e so ter menos categorias do que o modelo aprende melhor.
Simulacao, so leitura da origem. Titulos vao so para a planilha restrita.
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
from sklearn.metrics import f1_score

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assistente_chamados as ac  # noqa: E402
import cenario_materiais as cm  # noqa: E402
import comparar_atraso_assistente as ca  # noqa: E402
import planilha  # noqa: E402
from cenario_projeto import JANELAS  # noqa: E402
from hierarquia_categorias import Hierarquia  # noqa: E402
from visao_chamado import Vetores, visao  # noqa: E402

AR = "Climatização > Ar condicionado, ventilador e exaustor"
C43, SEM_CAMERA, SEM_VENT, C41 = "43 categorias, com as duas", "42, sem Câmera", "42, sem Ventilador", "41 categorias, sem as duas"
LIDO = "43 categorias, lido como 41"
CAB_RESUMO = ["Situação", "Categorias", "Chamados na conta", "Acerto, 70% sorteado", "F1 macro, 70% sorteado", "Acerto, chamados novos", "F1 macro, chamados novos",
              "Acerto nos chamados de câmera e ventilador, sorteado"]
CAB_F1 = ["Categoria", "F1 com 43, sorteado", "F1 com 41, sorteado", "F1 com 43, chamados novos", "F1 com 41, chamados novos"]
CAB_LISTA = ["ID Chamado", "Ano", "Título", "Categoria corrigida hoje", "Com 43", "Com 41", "Sua avaliação"]


def mapas(ps) -> dict:
    rede = {ps.CAMERA: ps.propor(ps.REDE)}
    ar = {ps.VENTILADOR: AR, ps.SPLIT: AR}
    return {C43: {}, SEM_CAMERA: rede, SEM_VENT: ar, C41: {**rede, **ar}}


def trocar(z, mapa) -> np.ndarray:
    return np.array([mapa.get(c, c) for c in z], dtype=object)


def medir(regs, y, z, grupos, M: dict, eram, jobs: int = 4) -> tuple[list, list, list]:
    """z sem None. Os mesmos sorteios e janelas para todas as situacoes."""
    y, o, n = np.array(y, dtype=object), np.argsort([r["abertura"].timestamp() for r in regs], kind="stable"), len(z)
    partes = [ca.sortear(y, grupos, s, True) for s in (1, 2, 3)] + [(o[: int(n * i)], o[int(n * i): int(n * f)]) for i, f in JANELAS]
    partes = [(np.asarray(a), np.asarray(b)) for a, b in partes]
    vis, alvos = [visao(r, 0) for r in regs], {m: trocar(z, mapa) for m, mapa in M.items()}

    def rodada(a, b):
        V = Vetores(ca.BASE)
        X, T = V.fit_transform([vis[k] for k in a]), V.transform([vis[k] for k in b])
        return {m: Hierarquia(peso="balanced").treinar(X, v[a].astype(str)).prever(T, True) for m, v in alvos.items()}

    S = Parallel(n_jobs=jobs)(delayed(rodada)(a, b) for a, b in partes)
    for s in S:
        s[LIDO] = trocar(s[C43], M[C41])
    alvos[LIDO] = alvos[C41]
    macro = lambda v, p: f1_score(v.astype(str), p.astype(str), average="macro", zero_division=0)  # noqa: E731
    resumo, partes_ac = [], []
    for m in (C43, LIDO, SEM_CAMERA, SEM_VENT, C41):
        v = alvos[m]
        L = np.array([((v[b] == s[m]).mean(), macro(v[b], s[m]), (v[b] == s[m])[eram[b]].mean() if eram[b].any() else np.nan) for (_, b), s in zip(partes, S)])
        resumo.append([m, len(set(v)), n, *(round(float(x), 4) for x in (L[:3, 0].mean(), L[:3, 1].mean(), L[3:, 0].mean(), L[3:, 1].mean(), L[:3, 2].mean()))])
        partes_ac.append([m, *(round(float(x), 4) for x in L[:, 0])])

    def f1(m, c, fatia):
        q = [f1_score(alvos[m][b] == c, s[m] == c, zero_division=0) for (_, b), s in list(zip(partes, S))[fatia] if (alvos[m][b] == c).any()]
        return round(float(np.mean(q)), 4) if q else ""

    nomes = sorted(set(M[C41]) | set(M[C41].values()))
    F = [[c, f1(C43, c, slice(0, 3)), f1(C41, c, slice(0, 3)), f1(C43, c, slice(3, 6)), f1(C41, c, slice(3, 6))] for c in nomes]
    return resumo, F, partes_ac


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
    z = cm.cenarios(regs, y, ps)[0][cm.DEPOIS]
    fica = [i for i, c in enumerate(z) if c is not None]
    regs, y, grupos, z = [regs[i] for i in fica], [y[i] for i in fica], [grupos[i] for i in fica], z[fica]
    M, eram = mapas(ps), np.isin(z.astype(str), [ps.CAMERA, ps.VENTILADOR])
    print("ERAM " + json.dumps(Counter(z[eram]).most_common(), ensure_ascii=False))
    resumo, F, partes = medir(regs, y, z, grupos, M, eram)
    for nome, linhas in (("RESUMO", [CAB_RESUMO] + resumo), ("PARTES", partes), ("F1", [CAB_F1] + F)):
        for r in linhas:
            print(f"{nome} " + json.dumps(r, ensure_ascii=False))
    if not args.aplicar:
        print("modo=dry-run (nada gravado).")
        return 0
    final = trocar(z, M[C41])
    lista = sorted(([regs[i]["id"], regs[i]["abertura"].year, str(regs[i]["titulo"])[:150], y[i], z[i], final[i], "Pendente"] for i in np.flatnonzero(eram)), key=lambda r: (r[4], -r[1]))
    destino = planilha.abrir_planilha(os.environ["ASSISTENTE_SPREADSHEET_ID"], args.credenciais)
    ac.gravar(destino, "Cenário 41, resumo", CAB_RESUMO, resumo, [4, 5, 6, 7, 8])
    ac.gravar(destino, "Cenário 41, categorias", CAB_F1, F, [2, 3, 4, 5])
    ac.gravar(destino, "Cenário 41, chamados", CAB_LISTA, lista, [])
    print("abas gravadas.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""O que ajuda o motor sem API externa? Mesmos chamados e mesmos sorteios para todos.

Sentido: um codificador de frases aberto (multilingual-e5-small) roda no proprio
GitHub e entra ao lado das palavras. Limpeza: chamados do treino em que o motor, sem
te-los visto, discorda do rotulo com muita confianca ficam fora do treino. O teste
nunca e limpo. Texto como na abertura, sem a solucao. So leitura, so agregados.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
from joblib import Parallel, delayed
from scipy.sparse import csr_matrix, hstack
from sklearn.metrics import f1_score

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cenario_materiais as cm  # noqa: E402
import comparar_atraso_assistente as ca  # noqa: E402
import planilha  # noqa: E402
from cenario_projeto import JANELAS  # noqa: E402
from hierarquia_categorias import Hierarquia  # noqa: E402
from modelo_proprio import hash_estavel  # noqa: E402
from visao_chamado import Vetores, so_pedido, visao  # noqa: E402

CODIFICADOR, LIMITE = "intfloat/multilingual-e5-small", 0.8
ATUAL, SENTIDO, SO_SENTIDO, LIMPO, TUDO = "Motor atual", "Com leitor de sentido", "Só o leitor de sentido", "Sem rótulos suspeitos no treino", "Com as duas ajudas"


def codificar(textos: list[str], lote: int = 64) -> np.ndarray:
    import torch
    from transformers import AutoModel, AutoTokenizer
    tok, rede = AutoTokenizer.from_pretrained(CODIFICADOR), AutoModel.from_pretrained(CODIFICADOR).eval()
    unicos = sorted(set(textos), key=len)
    saida = {}
    with torch.inference_mode():
        for i in range(0, len(unicos), lote):
            parte = unicos[i: i + lote]
            e = tok(["query: " + t for t in parte], padding=True, truncation=True, max_length=160, return_tensors="pt")
            h, m = rede(**e).last_hidden_state, e["attention_mask"].unsqueeze(-1)
            v = ((h * m).sum(1) / m.sum(1)).numpy()
            saida.update(zip(parte, v))
    return np.array([saida[t] for t in textos], dtype=np.float32)


def centrar(E: np.ndarray, media: np.ndarray) -> csr_matrix:
    D = E - media
    return csr_matrix(D / np.maximum(np.linalg.norm(D, axis=1, keepdims=True), 1e-9))


def suspeitos(X, z, grupos, k: int = 3, limite: float = LIMITE) -> np.ndarray:
    parte, ruim = (np.array([hash_estavel(g, 11) for g in grupos]) * k).astype(int), np.zeros(len(z), dtype=bool)
    for i in range(k):
        a, b = np.flatnonzero(parte != i), np.flatnonzero(parte == i)
        if len(b):
            m = Hierarquia(peso="balanced").treinar(X[a], z[a])
            P = m.pesos(X[b], False)
            ruim[b] = (P.max(axis=1) >= limite) & (m.classes_[P.argmax(axis=1)] != z[b])
    return ruim


def rodada(vis, E, z, grupos, a, b) -> dict:
    V = Vetores(ca.BASE)
    X, T = V.fit_transform([vis[i] for i in a]).tocsr(), V.transform([vis[i] for i in b]).tocsr()
    media = E[a].mean(axis=0)
    S, U = centrar(E[a], media), centrar(E[b], media)
    XS, TU = hstack([X, S]).tocsr(), hstack([T, U]).tocsr()
    fica = ~suspeitos(X, z[a], [grupos[i] for i in a])
    treino = lambda M, y: Hierarquia(peso="balanced").treinar(M, y)  # noqa: E731
    r = {ATUAL: treino(X, z[a]).prever(T, True), SENTIDO: treino(XS, z[a]).prever(TU, True), SO_SENTIDO: treino(S, z[a]).prever(U, True),
         LIMPO: treino(X[fica], z[a][fica]).prever(T, True), TUDO: treino(XS[fica], z[a][fica]).prever(TU, True)}
    return {"r": r, "tirados": float(np.mean(~fica))}


def medir(regs, z, grupos, E, jobs: int = 4) -> list[list]:
    o, n = np.argsort([r["abertura"].timestamp() for r in regs], kind="stable"), len(z)
    partes = [ca.sortear(z, grupos, s, True) for s in (1, 2, 3)] + [(o[: int(n * i)], o[int(n * i): int(n * f)]) for i, f in JANELAS]
    partes = [(np.asarray(a), np.asarray(b)) for a, b in partes]
    vis = [visao(r, 0) for r in regs]
    S = Parallel(n_jobs=jobs)(delayed(rodada)(vis, E, z, grupos, a, b) for a, b in partes)
    print("tirados do treino " + json.dumps([round(s["tirados"], 4) for s in S]))
    linhas = []
    for m in (ATUAL, SENTIDO, SO_SENTIDO, LIMPO, TUDO):
        ac_ = [float(np.mean(s["r"][m] == z[b])) for (_, b), s in zip(partes, S)]
        f1 = [f1_score(z[b].astype(str), s["r"][m].astype(str), average="macro", zero_division=0) for (_, b), s in zip(partes, S)]
        so = [[int(np.sum((s["r"][m] == z[b]) & (s["r"][ATUAL] != z[b]))), int(np.sum((s["r"][m] != z[b]) & (s["r"][ATUAL] == z[b])))] for (_, b), s in zip(partes, S)]
        linhas.append([m, *(round(float(np.mean(v)), 4) for v in (ac_[:3], f1[:3], ac_[3:], f1[3:])), [round(v, 4) for v in ac_], so])
    return linhas


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--credenciais", default=None)
    args = ap.parse_args()
    import proposta_segunda as ps
    config = json.loads((planilha.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    sh = planilha.abrir_planilha(planilha.id_planilha(config), args.credenciais)
    hist = planilha.abrir_planilha(os.environ["HISTORICO_SPREADSHEET_ID"], args.credenciais)
    regs, y, grupos = ca.montar(sh, hist, config)
    z = cm.cenarios(regs, y, ps)[0][cm.DEPOIS]
    fica = [i for i, c in enumerate(z) if c is not None]
    regs, grupos, z = [regs[i] for i in fica], [grupos[i] for i in fica], z[fica].astype(str).astype(object)
    t0 = time.time()
    E = codificar([f"{r['titulo']}. {so_pedido(r['descricao'])}"[:900] for r in regs])
    print(f"chamados={len(z)} codificados em {time.time() - t0:.0f}s")
    print("AJUDA " + json.dumps(["Motor", "Acerto sorteio", "F1 macro sorteio", "Acerto novos", "F1 macro novos", "cada parte", "so este acerta x so o atual"], ensure_ascii=False))
    for r in medir(regs, z, grupos, E):
        print("AJUDA " + json.dumps(r, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Da para chegar a 90%? Tres medidas nos mesmos chamados do sorteio 70/30.

1. Teto dos rotulos: chamados de texto igual ou quase igual recebem a mesma categoria?
2. Modelos: o atual contra a combinacao de varios, e o ganho com mais chamados no treino.
3. Cobertura: em que parte dos chamados o acerto chega a 90% e a 95%. O limiar sai de uma
   parte do treino, nunca do teste. So leitura; imprime apenas agregados.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from joblib import Parallel, delayed
from sklearn.linear_model import LogisticRegression
from sklearn.naive_bayes import ComplementNB

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assistente_chamados as ac  # noqa: E402
import comparar_atraso_assistente as ca  # noqa: E402
import planilha  # noqa: E402
from hierarquia_categorias import Hierarquia, No  # noqa: E402
from proposta_taxonomia import pelo_objeto  # noqa: E402
from tipo_manutencao import familia  # noqa: E402
from visao_chamado import Vetores, visao  # noqa: E402

PREVENTIVA = "Manutenção Preventiva"


def concordancia(chaves, y) -> tuple[float, int]:
    """Acerto de quem responde a categoria mais comum entre os OUTROS chamados de mesma chave."""
    grupos = defaultdict(list)
    for k, c in zip(chaves, y):
        if k:
            grupos[k].append(c)
    certo = total = 0.0
    for g in grupos.values():
        cont = Counter(g)
        for c in g if len(g) > 1 else ():
            resto = cont.copy()
            resto[c] -= 1
            maior = max(resto.values())
            empate = [k for k, v in resto.items() if v == maior]
            certo += (c in empate) / len(empate)
            total += 1
    return (certo / total if total else float("nan")), int(total)


def vizinho(X, y, limiar: float) -> tuple[float, int]:
    """Concordancia com o chamado mais parecido, quando a semelhanca passa do limiar."""
    certo = total = 0
    for i in range(0, X.shape[0], 1000):
        S = (X[i:i + 1000] @ X.T).toarray()
        S[np.arange(S.shape[0]), np.arange(i, i + S.shape[0])] = -1
        j = S.argmax(axis=1)
        ok = S[np.arange(S.shape[0]), j] >= limiar
        certo += int(np.sum(y[i:i + 1000][ok] == y[j][ok]))
        total += int(ok.sum())
    return (certo / total if total else float("nan")), total


def limiar_para(conf, certo, alvo: float) -> float:
    """Menor confianca a partir da qual o acerto acumulado fica no alvo."""
    o = np.argsort(-conf, kind="stable")
    acum = np.cumsum(certo[o]) / np.arange(1, len(o) + 1)
    bons = np.flatnonzero(acum >= alvo)
    return float(conf[o][bons[-1]]) if len(bons) else np.inf


def _knn(X, y, classes, T, k: int = 15) -> np.ndarray:
    onde = {c: i for i, c in enumerate(classes)}
    cod = np.array([onde[c] for c in y])
    P = np.zeros((T.shape[0], len(classes)))
    for i in range(0, T.shape[0], 1000):
        S = (T[i:i + 1000] @ X.T).toarray()
        viz = np.argpartition(-S, k, axis=1)[:, :k]
        for r in range(S.shape[0]):
            np.add.at(P[i + r], cod[viz[r]], np.maximum(S[r, viz[r]], 0) ** 2 + 1e-9)
    return P / P.sum(axis=1, keepdims=True)


def distribuicoes(vis, y, a, b) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    V = Vetores(ca.BASE)
    X, T, ya = V.fit_transform([vis[k] for k in a]), V.transform([vis[k] for k in b]), y[a].astype(str)
    classes = np.unique(ya)
    h = Hierarquia(peso="balanced").treinar(X, ya)
    ordem = np.argsort(h.classes_)
    P = {"mae depois filha": h.pesos(T)[:, ordem], "geral": No(peso="balanced").treinar(X, ya).pesos(T),
         "regressao logistica": LogisticRegression(C=10, max_iter=120, class_weight="balanced").fit(X, ya).predict_proba(T),
         "naive bayes": ComplementNB(alpha=0.3).fit(X, ya).predict_proba(T), "vizinhos": _knn(X, ya, classes, T)}
    # Rigida soma 1 a mae escolhida; para combinar, usa mae x filha.
    solta = h.pesos(T, False)[:, ordem]
    P["combinacao de 3"] = (solta + P["geral"] + P["regressao logistica"]) / 3
    P["combinacao de 5"] = (solta + P["geral"] + P["regressao logistica"] + P["naive bayes"] + P["vizinhos"]) / 5
    return classes, P


def cobertura(vis, y, a, b, fim_do_treino: bool, rng) -> dict:
    """Limiar escolhido em 15% do treino; resposta e acerto medidos no teste."""
    a = np.asarray(a) if fim_do_treino else rng.permutation(a)
    corte = int(len(a) * 0.85)
    classes, V = distribuicoes(vis, y, a[:corte], a[corte:])
    classes_b, P = distribuicoes(vis, y, a, b)
    saida = {}
    for m in P:
        pv, pt = V[m], P[m]
        conf_v, certo_v = pv.max(axis=1), classes[pv.argmax(axis=1)] == y[a[corte:]]
        conf, certo = pt.max(axis=1), classes_b[pt.argmax(axis=1)] == y[b]
        topo = classes_b[np.argsort(-pt, axis=1)[:, :3]]
        r = {"acerto": certo.mean(), "entre 2": np.mean((topo[:, :2] == y[b][:, None]).any(axis=1)),
             "entre 3": np.mean((topo == y[b][:, None]).any(axis=1)), "previsto": classes_b[pt.argmax(axis=1)], "conf": conf}
        for alvo in (0.90, 0.95):
            k = conf >= limiar_para(conf_v, certo_v, alvo)
            r[f"cobre@{alvo:.0%}"], r[f"acerto@{alvo:.0%}"] = k.mean(), (certo[k].mean() if k.any() else np.nan)
        saida[m] = r
    return saida


def curva(vis, y, a, b, fracao: float, rng) -> float:
    a = rng.permutation(a)[: int(len(a) * fracao)]
    V = Vetores(ca.BASE)
    X = V.fit_transform([vis[k] for k in a])
    return float(np.mean(Hierarquia(peso="balanced").treinar(X, y[a]).prever(V.transform([vis[k] for k in b])) == y[b]))


def medir(regs, y, grupos, sementes=(1, 2, 3), jobs: int = 4) -> None:
    y = np.array(y, dtype=object)
    titulos = [ac.norm(r["titulo"]) for r in regs]
    novo = np.array([pelo_objeto(c, r["titulo"]) for c, r in zip(y, regs)], dtype=object)
    prev = np.array([familia(c) == PREVENTIVA for c in y])
    quando = np.array([r["abertura"].timestamp() for r in regs])
    vis = np.array([visao(r, 0) for r in regs], dtype=object)
    completo = [t + " | " + ac.norm(r["descricao"]) if ac.norm(r["descricao"]) else "" for t, r in zip(titulos, regs)]

    print(f"chamados={len(y)} preventivas={prev.mean():.1%}")
    print("\n#### 1. a mesma escrita recebe a mesma categoria? (concordancia | chamados comparados)")
    X = Vetores(ca.BASE).fit_transform(list(vis))
    X = X.multiply(1 / np.maximum(np.sqrt(X.multiply(X).sum(axis=1)), 1e-12)).tocsr()
    for parte, k in (("todos", np.ones(len(y), bool)), ("sem preventiva", ~prev)):
        i = np.flatnonzero(k)
        for nome, z in (("nomes atuais", y), ("proposta", novo)):
            linhas = [("titulo igual", concordancia([titulos[j] for j in i], z[i])),
                      ("titulo e descricao iguais", concordancia([completo[j] for j in i], z[i])),
                      *[(f"mais parecido, semelhanca >= {t}", vizinho(X[i], z[i], t)) for t in (0.8, 0.6)]]
            print(f"  {parte}, {nome}: " + " ; ".join(f"{n} {v:.1%} | {q}" for n, (v, q) in linhas))

    partes = [ca.sortear(y, grupos, s, True) for s in sementes]
    o = np.argsort(quando, kind="stable")
    tempo = (o[: int(len(o) * 0.8)], o[int(len(o) * 0.8):])
    tarefas = [(n, i) for n in ("nomes atuais", "proposta") for i in range(len(partes) + 1)]
    alvos = {"nomes atuais": y, "proposta": novo}
    R = dict(zip(tarefas, Parallel(n_jobs=jobs)(
        delayed(cobertura)(vis, alvos[n], *(partes[i] if i < len(partes) else tempo), i == len(partes), np.random.default_rng(i)) for n, i in tarefas)))
    campos = ("acerto", "entre 2", "entre 3", "cobre@90%", "acerto@90%", "cobre@95%", "acerto@95%")
    print("\n#### 2 e 3. modelos e cobertura, lendo titulo e descricao")
    for n in alvos:
        for nome, quais in (("sorteio 70/30", range(len(partes))), ("so com o passado, 20% mais recentes", [len(partes)])):
            print(f"\n== {n}, {nome}")
            for m in R[n, 0]:
                print(f"  {m:<20} " + " ".join(f"{c}={np.nanmean([R[n, i][m][c] for i in quais]):.3f}" for c in campos))

    print("\n#### corretivas e preventivas em separado, combinacao de 3, sorteio 70/30 (acerto)")
    for n, z in alvos.items():
        for nome, k in (("preventiva", prev), ("demais", ~prev)):
            print(f"  {n:<13} {nome:<11} {np.mean([np.mean(R[n, i]['combinacao de 3']['previsto'][k[b]] == z[b][k[b]]) for i, (_, b) in enumerate(partes)]):.3f}")

    print("\n#### onde esta o erro, nomes atuais, combinacao de 3 (parte dos erros | certo e previsto)")
    pares, erros, fortes, n = Counter(), 0, 0, 0
    for i, (_, b) in enumerate(partes):
        r = R["nomes atuais", i]["combinacao de 3"]
        e = r["previsto"] != y[b]
        erros, n = erros + int(e.sum()), n + len(b)
        fortes += int(np.sum(e & (r["conf"] >= 0.8)))
        pares.update(tuple(sorted((p, q))) for p, q in zip(y[b][e], r["previsto"][e]))
    print(f"  erros={erros / n:.1%} do teste; com confianca de 80% ou mais={fortes / max(erros, 1):.1%} dos erros")
    for (p, q), v in pares.most_common(15):
        print(f"  {v / erros:.1%} | {p[:62]} <-> {q[:62]}")

    print("\n#### mais chamados ajudam? (parte do treino usada, acerto, nomes atuais)")
    fr = [(f, i) for f in (0.25, 0.5, 0.75, 1.0) for i in range(len(partes))]
    c = Parallel(n_jobs=jobs)(delayed(curva)(vis, y, *partes[i], f, np.random.default_rng(i)) for f, i in fr)
    for f in (0.25, 0.5, 0.75, 1.0):
        print(f"  {f:.0%}: {np.mean([v for v, (g, _) in zip(c, fr) if g == f]):.3f}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--credenciais", default=None)
    args = ap.parse_args()
    config = json.loads((planilha.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    sh = planilha.abrir_planilha(planilha.id_planilha(config), args.credenciais)
    hist = planilha.abrir_planilha(os.environ["HISTORICO_SPREADSHEET_ID"], args.credenciais)
    medir(*ca.montar(sh, hist, config))
    return 0


if __name__ == "__main__":
    sys.exit(main())

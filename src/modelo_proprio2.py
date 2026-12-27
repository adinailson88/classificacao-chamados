#!/usr/bin/env python3
"""Segunda versao do modelo proprio, decidida antes de rodar, pelo que a primeira mostrou.

- o modelo atual (mae depois filha) vira um dos leitores, no lugar do leitor de titulo;
- entra uma regressao logistica, a mais bem calibrada das medidas anteriores;
- o ano sai dos sinais: ajudava no sorteio e atrapalhava nos chamados novos;
- duas redes, com mais peso para as categorias raras;
- o limiar de confianca sai de chamados que nem os leitores nem o juiz viram.
O teste no tempo usa tres janelas seguidas, cada uma so com o passado dela.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
from joblib import Parallel, delayed
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score

sys.path.insert(0, str(Path(__file__).resolve().parent))
import comparar_atraso_assistente as ca  # noqa: E402
import planilha  # noqa: E402
from hierarquia_categorias import Hierarquia  # noqa: E402
from modelo_proprio import Juiz, Rede, _normal, _vizinhos, escolher, hash_estavel, ler, sinais  # noqa: E402
from teto_categorias import limiar_para  # noqa: E402
from tipo_manutencao import familia  # noqa: E402
from visao_chamado import Vetores  # noqa: E402

LEITORES = ("objeto", "atual", "logistica", "vizinhos", "rede")
JANELAS = ((0.7, 0.8), (0.8, 0.9), (0.9, 1.0))


def sem_ano(c: dict, ultimo_ano: int) -> str:
    return " ".join(s for s in sinais(c, ultimo_ano).split() if not s.startswith("a_") and "|a_" not in s)


def leituras(treino, y, classes, novos) -> tuple[dict[str, np.ndarray], np.ndarray]:
    """Chance de cada categoria por leitor e a resposta do modelo atual, como ele e hoje."""
    y = y.astype(str)
    onde = np.searchsorted(classes, np.unique(y))

    def completa(P):
        saida = np.zeros((len(novos), len(classes)))
        saida[:, onde] = P
        return saida

    v = TfidfVectorizer(token_pattern=r"\S+", min_df=2, binary=True)
    X, T = v.fit_transform([sem_ano(c, 0) for c in treino]), v.transform([sem_ano(c, 0) for c in novos])
    P = {"objeto": completa(LogisticRegression(C=5, max_iter=80).fit(X, y).predict_proba(T))}
    v = Vetores(ca.BASE)
    X, T = v.fit_transform([c["visao"] for c in treino]), v.transform([c["visao"] for c in novos])
    h = Hierarquia(peso="balanced").treinar(X, y)
    P["atual"] = completa(h.pesos(T, False)[:, np.argsort(h.classes_)])
    P["logistica"] = completa(LogisticRegression(C=10, max_iter=100, class_weight="balanced").fit(X, y).predict_proba(T))
    P["vizinhos"] = _vizinhos(_normal(X), y, classes, _normal(T), np.array([c["quando"] for c in treino]), np.array([c["quando"] for c in novos]))
    P["rede"] = np.mean([Rede(epocas=8, semente=s, raras=0.5, ler_sinais=sem_ano).treinar(treino, y, classes).pesos(novos) for s in (0, 1)], axis=0)
    return P, h.prever(T, True).astype(str)


def rodada(lidos, y, grupos, a, b, no_tempo: bool, semente: int) -> dict:
    lidos, y = np.asarray(lidos, dtype=object), y.astype(str)
    a, classes = np.asarray(a), np.unique(y[a])
    if no_tempo:
        corte = int(len(a) * 0.85)
        base, juri = a[:corte], a[corte:]
    else:
        g = np.array([hash_estavel(grupos[k], semente) for k in a])
        base, juri = a[g >= 0.2], a[g < 0.2]
    V, _ = leituras(list(lidos[base]), y[base], classes, list(lidos[juri]))
    P, atual = leituras(list(lidos[a]), y[a], classes, list(lidos[b]))
    # Cada metade do juri e julgada por quem aprendeu na outra.
    lado = np.array([hash_estavel(grupos[k], semente + 100) < 0.5 for k in juri])
    cv, certo = np.zeros(len(juri)), np.zeros(len(juri), dtype=bool)
    for m in (True, False):
        j = Juiz(LEITORES).treinar({k: p[lado == m] for k, p in V.items()}, y[juri][lado == m], classes)
        q = j.pesos({k: p[lado != m] for k, p in V.items()})
        cv[lado != m], certo[lado != m] = q.max(axis=1), escolher(q, classes) == y[juri][lado != m]
    j = Juiz(LEITORES).treinar(V, y[juri], classes)
    q = j.pesos(P)
    r = {"previsto": escolher(q, classes), "pesos": {k: round(float(w), 2) for k, w in zip(LEITORES, j.w)}}
    r["entre 3"] = float((classes[np.argsort(-q, axis=1)[:, :3]] == y[b][:, None]).any(axis=1).mean())
    for alvo in (0.90, 0.95):
        k = q.max(axis=1) >= limiar_para(cv, certo, alvo)
        r[f"cobre@{alvo:.0%}"] = float(k.mean())
        r[f"acerto@{alvo:.0%}"] = float((r["previsto"][k] == y[b][k]).mean()) if k.any() else np.nan
    saida = {"modelo atual": {"previsto": atual}, "PROPRIO 2": r}
    for m in LEITORES:
        if m != "atual":
            saida[f"so {m}"] = {"previsto": classes[P[m].argmax(axis=1)]}
    return saida


def comparar(regs, y, grupos, teste: str, cortes: dict | None = None, sementes=(1, 2, 3), jobs: int = 3) -> None:
    y, lidos = np.array(y, dtype=object), [ler(r) for r in regs]
    if teste == "tempo":
        o = np.argsort([c["quando"] for c in lidos], kind="stable")
        partes = [(o[: int(len(o) * i)], o[int(len(o) * i): int(len(o) * f)], True, 0) for i, f in JANELAS]
    else:
        partes = [(*ca.sortear(y, grupos, s, True), False, s) for s in sementes]
    print(f"teste={teste} chamados={len(y)} categorias={len(set(y))} treino={[len(p[0]) for p in partes]} teste={[len(p[1]) for p in partes]}")
    R = Parallel(n_jobs=jobs)(delayed(rodada)(lidos, y, grupos, *p) for p in partes)
    for m in R[0]:
        v = [(y[p[1]].astype(str), r[m]["previsto"].astype(str)) for p, r in zip(partes, R)]
        ac_ = [accuracy_score(p, q) for p, q in v]
        print(f"  {m:<13} acerto={np.mean(ac_):.3f} {[round(x, 3) for x in ac_]} f1_ponderado={np.mean([f1_score(p, q, average='weighted', zero_division=0) for p, q in v]):.3f} "
              f"f1_macro={np.mean([f1_score(p, q, average='macro', zero_division=0) for p, q in v]):.3f} mae={np.mean([np.mean([familia(s) == familia(t) for s, t in zip(p, q)]) for p, q in v]):.3f}"
              + "".join(f" {k}={np.nanmean([r[m][k] for r in R]):.3f}" for k in R[0][m] if k not in ("previsto", "pesos")))
    print("  confianca do juiz:", " / ".join(json.dumps(r["PROPRIO 2"]["pesos"]) for r in R))
    # Chamado a chamado: quem acerta onde o outro erra (os sorteios repetem chamados).
    pares = [((r["PROPRIO 2"]["previsto"] == y[p[1]]), (r["modelo atual"]["previsto"] == y[p[1]])) for p, r in zip(partes, R)]
    print("  so o proprio acerta / so o atual acerta:", [(int(np.sum(n & ~v)), int(np.sum(v & ~n))) for n, v in pares])
    for nome, k in (cortes or {}).items():
        print(f"  {nome:<26}" + " ".join(f"{m}={np.mean([np.mean(r[m]['previsto'][k[p[1]]] == y[p[1]][k[p[1]]]) for p, r in zip(partes, R)]):.3f}" for m in ("modelo atual", "PROPRIO 2")))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--credenciais", default=None)
    ap.add_argument("--nomes", choices=("atuais", "segunda"), default="atuais")
    ap.add_argument("--teste", choices=("sorteio", "tempo"), default="sorteio")
    args = ap.parse_args()
    config = json.loads((planilha.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    sh = planilha.abrir_planilha(planilha.id_planilha(config), args.credenciais)
    hist = planilha.abrir_planilha(os.environ["HISTORICO_SPREADSHEET_ID"], args.credenciais)
    regs, y, grupos = ca.montar(sh, hist, config)
    prev = np.array([familia(c) == "Manutenção Preventiva" for c in y])
    cortes = {"preventiva": prev, "demais": ~prev}
    if args.nomes == "segunda":
        import proposta_segunda as ps
        titulos, antes = [r["titulo"] for r in regs], y
        y = [ps.nova(c, t) for c, t in zip(antes, titulos)]
        cortes["metade nao olhada"] = np.array([not ps.metade_olhada(t) for t in titulos])
        cortes["regra nao trocou"] = np.array([ps.ler_nova(ps.propor(c)) == n for c, n in zip(antes, y)])
    print("nomes", args.nomes)
    comparar(regs, y, grupos, args.teste, cortes)
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Faz sentido separar tomada de Instalações elétricas? So leitura, so agregados.

Olha o volume por periodo, o que sobra sem tomada, se o modelo distingue as duas,
quanto custa separar no acerto geral e se os servicos usam material diferente.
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
from visao_chamado import Vetores, visao  # noqa: E402

ELETRICA, LUZ, TOMADA = "Elétrica > Instalações elétricas", "Elétrica > Iluminação", "Elétrica > Tomada"
GRUPOS = [(k, re.compile(rf"\b({v})\b")) for k, v in (
    ("tomada", r"tomadas?|plugues?"),
    ("ponto eletrico", r"pontos? (de )?(energia|eletric\w+|forca)"),
    ("circuito, disjuntor, quadro ou fiacao", r"disjuntor\w*|circuitos?|quadros? (de |da )?(energia|eletric\w+|distribuicao|forca|comando|luz)|fiacao|fios?|curto\w*|cabeamento eletrico|aterramento"),
    ("falta ou queda de energia", r"energia"),
    ("ventilador", r"ventilador\w*|exaust\w+"),
    ("lampada ou interruptor", r"lampadas?|luminarias?|refletor\w*|iluminacao|luz(es)?|interruptor\w*"),
    ("outra palavra eletrica", r"eletric\w+|voltagem|tensao|220|110|127"))]
PERIODOS = (("ate 2018", 0, 2018), ("2019-21", 2019, 2021), ("2022-24", 2022, 2024), ("2025-26", 2025, 2026))


def grupo(texto: str) -> str:
    return next((k for k, r in GRUPOS if r.search(texto)), "nenhuma")


def separar(categoria: str, texto: str) -> str:
    return TOMADA if categoria == ELETRICA and GRUPOS[0][1].search(texto) else categoria


def juntar(z) -> np.ndarray:
    return np.array([ELETRICA if c == TOMADA else c for c in z], dtype=object)


def semelhanca(a: Counter, b: Counter) -> float:
    na, nb = (np.sqrt(sum(v * v for v in c.values())) for c in (a, b))
    return sum(v * b[k] for k, v in a.items()) / (na * nb) if na and nb else float("nan")


def materiais(regs, itens: dict, linhas: dict[str, np.ndarray]) -> None:
    print("\n#### 4. material usado nas ordens (parte dos chamados com item que usou cada um)")
    conta = {}
    for nome, k in linhas.items():
        com = [itens[regs[i]["id"]] for i in k if regs[i]["id"] in itens]
        conta[nome] = Counter(d for x in com for d in x)
        print(f"  {nome}: chamados={len(k)} com item em ordem={len(com)} ({len(com) / max(1, len(k)):.1%})")
        for d, q in conta[nome].most_common(8):
            print(f"    {q / len(com):.1%} | {d[:110]}")
    t = linhas["tomada"]
    metades = [Counter(d for i in t[s::2] for d in itens.get(regs[i]["id"], {})) for s in (0, 1)]
    print(f"  semelhanca de material, 1 = igual: tomada com ela mesma, em duas metades={semelhanca(*metades):.2f} "
          f"tomada x restante={semelhanca(conta['tomada'], conta['restante']):.2f} tomada x iluminacao={semelhanca(conta['tomada'], conta['iluminacao']):.2f} "
          f"restante x iluminacao={semelhanca(conta['restante'], conta['iluminacao']):.2f}")


def medir(regs, y, grupos, itens: dict, jobs: int = 4) -> None:
    y = np.array(y, dtype=object)
    titulo = [ac.norm(r["titulo"]) for r in regs]
    tudo = [f"{t} {ac.norm(r['descricao'])}" for t, r in zip(titulo, regs)]
    ano = np.array([r["abertura"].year for r in regs])
    dentro = np.flatnonzero(y == ELETRICA)
    print(f"chamados={len(y)} instalacoes eletricas={len(dentro)} ({len(dentro) / len(y):.1%}) iluminacao={np.sum(y == LUZ)}")
    print("\n#### 1. o que ha dentro de Instalacoes eletricas (n, parte, por periodo)")
    for onde, textos in (("titulo", titulo), ("titulo ou descricao", tudo)):
        g = np.array([grupo(textos[i]) for i in dentro])
        print(f"  == pelo {onde}")
        for k, q in Counter(g).most_common():
            print(f"    {k:<40} {q:>4} {q / len(dentro):.1%} | " + " ".join(f"{n}:{np.sum((g == k) & (ano[dentro] >= a) & (ano[dentro] <= b))}" for n, a, b in PERIODOS))
    print("  total por periodo: " + " ".join(f"{n}:{np.sum((ano[dentro] >= a) & (ano[dentro] <= b))}" for n, a, b in PERIODOS))
    t = [i for i in range(len(y)) if GRUPOS[0][1].search(titulo[i])]
    print(f"\n#### 2. para onde vai quem escreve tomada no titulo (n={len(t)})")
    for c, q in Counter(y[t]).most_common(7):
        print(f"    {q / len(t):.1%} | {c[:90]}")

    alvos = {"juntas (hoje)": y, "separadas pelo titulo": np.array([separar(c, x) for c, x in zip(y, titulo)], dtype=object),
             "separadas pelo titulo ou descricao": np.array([separar(c, x) for c, x in zip(y, tudo)], dtype=object)}
    o = np.argsort([r["abertura"].timestamp() for r in regs], kind="stable")
    n = len(o)
    partes = [ca.sortear(y, grupos, s, True) for s in (1, 2, 3)] + [(o[: int(n * i)], o[int(n * i): int(n * f)]) for i, f in ((0.7, 0.8), (0.8, 0.9), (0.9, 1.0))]
    vis = [visao(r, 0) for r in regs]

    def rodada(a, b):
        V = Vetores(ca.BASE)
        X, T = V.fit_transform([vis[k] for k in a]), V.transform([vis[k] for k in b])
        return {m: Hierarquia(peso="balanced").treinar(X, z[a]).prever(T, True) for m, z in alvos.items()}

    S = Parallel(n_jobs=jobs)(delayed(rodada)(a, b) for a, b in partes)
    print("\n#### 3. o modelo separa as duas? (acerto geral | geral lido com as duas juntas | f1 tomada | f1 do restante | f1 das duas juntas | f1 iluminacao)")
    for nome, quais in (("sorteio 70/30", range(3)), ("so com o passado, 3 periodos", range(3, 6))):
        print(f"  == {nome}")
        for m, z in alvos.items():
            v = [(z[partes[i][1]], S[i][m]) for i in quais]
            f = lambda c, j=False: np.mean([f1_score((juntar(p) if j else p) == c, (juntar(q) if j else q) == c, zero_division=0) for p, q in v])  # noqa: E731
            print(f"    {m:<35} {np.mean([np.mean(p == q) for p, q in v]):.4f} | {np.mean([np.mean(juntar(p) == juntar(q)) for p, q in v]):.4f} | "
                  f"{f(TOMADA):.3f} | {f(ELETRICA):.3f} | {f(ELETRICA, True):.3f} | {f(LUZ):.3f} | n tomada={np.mean([np.sum(p == TOMADA) for p, _ in v]):.0f} n restante={np.mean([np.sum(p == ELETRICA) for p, _ in v]):.0f}")
    z, v = alvos["separadas pelo titulo"], []
    for i in range(3):
        p, q = z[partes[i][1]], S[i]["separadas pelo titulo"]
        v += list(zip(p, q))
    for c in (TOMADA, ELETRICA):
        d = Counter(q for p, q in v if p == c)
        print(f"  destino de {c}: " + " ; ".join(f"{q / sum(d.values()):.1%} {k[:60]}" for k, q in d.most_common(6)))
    # Recall do modelo de hoje por grupo de palavras: onde a categoria erra.
    print("  acerto do modelo de hoje por grupo do titulo: " + " ; ".join(
        f"{k} {np.mean([S[i]['juntas (hoje)'][j] == ELETRICA for i in range(3) for j, x in enumerate(partes[i][1]) if y[x] == ELETRICA and grupo(titulo[x]) == k] or [np.nan]):.1%}"
        for k in [g for g, _ in GRUPOS] + ["nenhuma"]))
    if itens:
        so_t = np.array([i for i in dentro if GRUPOS[0][1].search(titulo[i])])
        materiais(regs, itens, {"tomada": so_t, "restante": np.setdiff1d(dentro, so_t), "iluminacao": np.flatnonzero(y == LUZ)})


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--credenciais", default=None)
    args = ap.parse_args()
    config = json.loads((planilha.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    sh = planilha.abrir_planilha(planilha.id_planilha(config), args.credenciais)
    hist = planilha.abrir_planilha(os.environ["HISTORICO_SPREADSHEET_ID"], args.credenciais)
    itens = ac.montar_itens(ac.ler_colunas(hist, "Itens", ["Categoria Licitação", "Descrição", "Qtd", "Unidade", "ID Chamado"]))
    medir(*ca.montar(sh, hist, config), itens)
    return 0


if __name__ == "__main__":
    sys.exit(main())

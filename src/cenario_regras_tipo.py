#!/usr/bin/env python3
"""As 41 categorias com as regras de preventiva e corretiva do autor.

As regras trocam o rotulo de antes e o corrigido do mesmo jeito. Compara com e sem regras nos
mesmos chamados e divisoes de cenario_41_antes, com o texto da abertura. Como a regra usa
palavras que o modelo le, mede tambem so os chamados que ela nao mexeu e o modelo treinado
sem as regras. So le as planilhas e imprime agregados, nada e gravado.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from sklearn.metrics import f1_score

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cenario_41_antes as c  # noqa: E402
import comparar_atraso_assistente as ca  # noqa: E402
import planilha  # noqa: E402
import proposta_taxonomia as ps  # noqa: E402
import regras_tipo as rt  # noqa: E402

COM = ", com as regras"
SITUACOES = (c.HOJE, c.S41, c.HOJE + COM, c.S41 + COM)


def rotular(regs, y) -> tuple[dict, list[str]]:
    novo = [rt.aplicar(k, r["titulo"], r["descricao"]) for k, r in zip(y, regs)]
    a, b = c.situacoes(regs, y), c.situacoes(regs, [n for n, _ in novo])
    return {c.HOJE: a[c.HOJE], c.S41: a[c.S41], c.HOJE + COM: b[c.HOJE], c.S41 + COM: b[c.S41]}, [g for _, g in novo]


def preventiva(z) -> np.ndarray:
    return np.array([str(x).startswith(ps.MP) for x in z])


def medir(rotulos: dict, partes: list, S: list) -> dict:
    def nota(q, treino, gabarito, mexido=None):
        z, L = rotulos[q][gabarito], []
        for (_, b), s in zip(partes, S):
            v, p = z[b], s[q, treino]
            ok, tz, tp = v == p, preventiva(v), preventiva(p)
            m = mexido[b] if mexido is not None else np.zeros(len(b), bool)
            L.append((ok.mean(), f1_score(v.astype(str), p.astype(str), average="macro", zero_division=0), (tz != tp).mean(),
                      ok[~m].mean(), ok[m].mean() if m.any() else np.nan, m.sum()))
        L, nomes = np.array(L, float), ("acerto", "macro", "tipo trocado", "acerto fora dos mexidos", "acerto nos mexidos", "mexidos no teste")
        return {f: {n: round(float(v), 4) for n, v in zip(nomes, np.nanmean(L[k], axis=0))} for f, k in (("sorteio", slice(0, 3)), ("novos", slice(3, 6)))} | {
            "partes": [round(float(v), 4) for v in L[:, 0]]}

    resumo, nomes = [], []
    for q, v in rotulos.items():
        mexido = v[c.S41] != v[c.S41 + COM]
        resumo += [{"rotulo": q, "treino": m, "gabarito": m, "categorias": len(set(v[m])), **nota(q, m, m, mexido)} for m in SITUACOES]
        resumo.append({"rotulo": q, "treino": c.S41, "gabarito": c.S41 + COM, **nota(q, c.S41, c.S41 + COM, mexido)})
        for k in sorted(set(v[c.S41 + COM])):
            linha = {"rotulo": q, "nome": k}
            for m in (c.S41, c.S41 + COM):
                z = v[m]
                f = [f1_score(z[b] == k, s[q, m] == k, zero_division=0) if (z[b] == k).any() else np.nan for (_, b), s in zip(partes, S)]
                linha[m] = [int((z == k).sum()), *(round(float(np.nanmean(x)), 4) if np.isfinite(x).any() else None for x in (np.array(f[:3]), np.array(f[3:])))]
            if linha[c.S41][0] != linha[c.S41 + COM][0]:
                nomes.append(linha)
    return {"RESUMO": resumo, "NOME": nomes}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--credenciais", default=None)
    args = ap.parse_args()
    config = json.loads((planilha.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    sh = planilha.abrir_planilha(planilha.id_planilha(config), args.credenciais)
    hist = planilha.abrir_planilha(os.environ["HISTORICO_SPREADSHEET_ID"], args.credenciais)
    original = ps.ler_originais(sh, config)
    regs = c.iguais_minimo(ca.montar(sh, hist, config, 0)[0], original)
    R = {c.ANTES: rotular(regs, [original[r["id"]] for r in regs]), c.CORRIGIDA: rotular(regs, [r["ref"] for r in regs])}
    # Mesma base da medida sem regras: sai so quem ja nao tinha destino nela.
    fica = np.array([all(R[q][0][c.S41][i] is not None for q in R) for i in range(len(regs))])
    perde = np.array([any(R[q][0][c.S41 + COM][i] is None for q in R) for i in range(len(regs))])
    print("BASE " + json.dumps({"n": len(regs), "na conta": int((fica & ~perde).sum()), "a regra deixou sem destino": int((fica & perde).sum())}))
    fica &= ~perde
    regs = [r for r, f in zip(regs, fica) if f]
    rotulos = {q: {m: z[fica] for m, z in v.items()} for q, (v, _) in R.items()}
    for q, (_, g) in R.items():
        antes, depois = preventiva(rotulos[q][c.S41]), preventiva(rotulos[q][c.S41 + COM])
        conta = Counter((x, "para corretiva" if a and not d else "para preventiva" if d and not a else "mesmo tipo")
                        for x, a, d in zip((g[i] for i in np.flatnonzero(fica)), antes, depois) if x)
        print("MEXE " + json.dumps({"rotulo": q, "regras": [[*k, n] for k, n in conta.most_common()], "preventivas": [int(antes.sum()), int(depois.sum())]}, ensure_ascii=False))
    a, b = rotulos[c.ANTES], rotulos[c.CORRIGIDA]
    print("CORRECOES " + json.dumps({m: {"diferem": int((a[m] != b[m]).sum()), "entre preventiva e corretiva": int((preventiva(a[m]) != preventiva(b[m])).sum())} for m in SITUACOES}, ensure_ascii=False))
    for nome, linhas in medir(rotulos, *c.prever(regs, [r["grupo"] for r in regs], rotulos)).items():
        for r in linhas:
            print(f"{nome} " + json.dumps(r, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""E se a preventiva de Rede de agua e esgoto entrasse em Vistoria em Instalacoes?

Parte das 41 categorias com as regras de preventiva e corretiva, nos mesmos chamados e
divisoes. "Lido" pega as respostas do modelo sem juncao e junta os nomes depois, para separar
o que e so ter menos nomes do que o modelo aprende. A juncao com Reservatorio entra para
comparar. So le as planilhas e imprime agregados, nada e gravado.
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
import cenario_regras_tipo as cr  # noqa: E402
import comparar_atraso_assistente as ca  # noqa: E402
import planilha  # noqa: E402
import proposta_taxonomia as ps  # noqa: E402
import regras_tipo as rt  # noqa: E402

AGUA, RESERVATORIO = ps.MP + "Rede de água e esgoto", ps.MP + "Reservatório"
SEPARADA, VIST, LIDO, RES = "separada", "com Vistoria", "separada, lida como com Vistoria", "com Reservatório"
DESTINO = {VIST: rt.VISTORIA, RES: RESERVATORIO}


def situacoes(z, hoje) -> dict:
    """`hoje` so entra para os sorteios sairem iguais aos das outras medidas."""
    junta = lambda d: np.array([d if k == AGUA else k for k in z], dtype=object)  # noqa: E731
    return {c.HOJE: hoje, SEPARADA: z, **{m: junta(d) for m, d in DESTINO.items()}}


def medir(rotulos: dict, partes: list, S: list) -> list[dict]:
    saida = []
    for q, v in rotulos.items():
        era = v[SEPARADA] == AGUA
        for m in (SEPARADA, LIDO, VIST, RES):
            z = v[VIST if m == LIDO else m]
            P = [np.array([rt.VISTORIA if k == AGUA else k for k in s[q, SEPARADA]], dtype=object) if m == LIDO else s[q, m] for s in S]
            linha = {"rotulo": q, "situacao": m, "categorias": len(set(z))}
            for f, t in (("sorteio", slice(0, 3)), ("novos", slice(3, 6))):
                L = list(zip(partes, P))[t]
                f1 = lambda k: round(float(np.mean([f1_score(z[b] == k, p == k, zero_division=0) for (_, b), p in L if (z[b] == k).any()] or [np.nan])), 4)  # noqa: E731
                linha[f] = {"acerto": round(float(np.mean([(z[b] == p).mean() for (_, b), p in L])), 4),
                            "macro": round(float(np.mean([f1_score(z[b].astype(str), p.astype(str), average="macro", zero_division=0) for (_, b), p in L])), 4),
                            "f1 vistoria": f1(rt.VISTORIA), "f1 reservatorio": f1(RESERVATORIO),
                            "agua, certos": int(sum((z[b] == p)[era[b]].sum() for (_, b), p in L)), "agua, no teste": int(sum(era[b].sum() for (_, b), _ in L)),
                            "agua, foram para": Counter(k for (_, b), p in L for k in p[era[b]]).most_common(5)}
            linha["partes"] = [round(float((z[b] == p).mean()), 4) for (_, b), p in zip(partes, P)]
            saida.append(linha)
    return saida


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--credenciais", default=None)
    args = ap.parse_args()
    config = json.loads((planilha.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    sh = planilha.abrir_planilha(planilha.id_planilha(config), args.credenciais)
    hist = planilha.abrir_planilha(os.environ["HISTORICO_SPREADSHEET_ID"], args.credenciais)
    original = ps.ler_originais(sh, config)
    regs = c.iguais_minimo(ca.montar(sh, hist, config, 0)[0], original)
    R = {c.ANTES: cr.rotular(regs, [original[r["id"]] for r in regs])[0], c.CORRIGIDA: cr.rotular(regs, [r["ref"] for r in regs])[0]}
    fica = np.array([all(v[m][i] is not None for v in R.values() for m in (c.S41, c.S41 + cr.COM)) for i in range(len(regs))])
    regs = [r for r, f in zip(regs, fica) if f]
    rotulos = {q: situacoes(v[c.S41 + cr.COM][fica], v[c.HOJE][fica]) for q, v in R.items()}
    print("BASE " + json.dumps({"na conta": len(regs), "tamanho": {q: {k: int((v[SEPARADA] == k).sum()) for k in (AGUA, rt.VISTORIA, RESERVATORIO)} for q, v in rotulos.items()}}, ensure_ascii=False))
    for r in medir(rotulos, *c.prever(regs, [r["grupo"] for r in regs], rotulos)):
        print("RESUMO " + json.dumps(r, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Sorteia chamados para um leitor de fora responder sem ver o rotulo.

Metade sai dos acertos do motor e metade dos erros, embaralhados; o peso devolve a
proporcao real na conta final. O motor responde sem ter visto o chamado (5 partes).
Tudo vai para a planilha restrita; o log so tem contagens.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assistente_chamados as ac  # noqa: E402
import cenario_materiais as cm  # noqa: E402
import comparar_atraso_assistente as ca  # noqa: E402
import planilha  # noqa: E402
from piores_casos import responder  # noqa: E402
from visao_chamado import Vetores, visao  # noqa: E402

CAB_PERGUNTAS = ["Nº", "Título", "Descrição", "Chamados parecidos e a categoria deles"]
CAB_GABARITO = ["Nº", "ID Chamado", "Categoria conferida", "Resposta do motor", "Motor acertou", "Peso"]
_CONTATO = re.compile(r"\S+@\S+|https?://\S+|\(?\d{2}\)?\s?9?\d{4}[-\s]?\d{4}|\d{3}\.?\d{3}\.?\d{3}-?\d{2}")


def limpo(texto: str, n: int) -> str:
    return re.sub(r"\s+", " ", _CONTATO.sub("[contato]", str(texto or ""))).strip()[:n]


def sortear(certo, grupos, por_lado: int, semente: int = 27) -> tuple[np.ndarray, dict]:
    rng, escolhidos, peso, vistos = np.random.default_rng(semente), [], {}, set()
    for lado in (True, False):
        onde, pegos = np.flatnonzero(certo == lado), []
        for i in rng.permutation(onde):
            if len(pegos) < por_lado and grupos[i] not in vistos:
                pegos.append(i)
                vistos.add(grupos[i])
        escolhidos += pegos
        peso[lado] = len(onde) / len(certo) / max(1, len(pegos))
    return rng.permutation(np.array(escolhidos)), peso


def parecidos(regs, z, grupos, alvos, k: int = 6) -> list[str]:
    vis = [visao(r, 0) for r in regs]
    X = Vetores(ca.BASE).fit_transform(vis).tocsr()
    S, saida = (X[alvos] @ X.T).toarray(), []
    for linha, i in zip(S, alvos):
        linha[[g == grupos[i] for g in grupos]] = -1
        usados, partes = set(), []
        for j in np.argsort(-linha):
            if grupos[j] not in usados:
                usados.add(grupos[j])
                partes.append(f"{limpo(regs[j]['titulo'], 90)} => {z[j]}")
            if len(partes) == k:
                break
        saida.append(" || ".join(partes))
    return saida


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--credenciais", default=None)
    ap.add_argument("--aplicar", action="store_true")
    ap.add_argument("--por-lado", type=int, default=60)
    args = ap.parse_args()
    import proposta_segunda as ps
    config = json.loads((planilha.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    sh = planilha.abrir_planilha(planilha.id_planilha(config), args.credenciais)
    hist = planilha.abrir_planilha(os.environ["HISTORICO_SPREADSHEET_ID"], args.credenciais)
    regs, y, grupos = ca.montar(sh, hist, config)
    z = cm.cenarios(regs, y, ps)[0][cm.DEPOIS]
    fica = [i for i, c in enumerate(z) if c is not None]
    regs, grupos, z = [regs[i] for i in fica], [grupos[i] for i in fica], z[fica]
    motor = responder(regs, z, grupos)
    certo = motor == z
    alvos, peso = sortear(certo, grupos, args.por_lado)
    print(f"chamados={len(z)} categorias={len(set(z))} acerto do motor={certo.mean():.4f} sorteados={len(alvos)} erros do motor no sorteio={int((~certo[alvos]).sum())}")
    if not args.aplicar:
        print("modo=dry-run (nada gravado).")
        return 0
    vizinhos = parecidos(regs, z, grupos, alvos)
    destino = planilha.abrir_planilha(os.environ["ASSISTENTE_SPREADSHEET_ID"], args.credenciais)
    ac.gravar(destino, "Prova cega, perguntas", CAB_PERGUNTAS, [[n, limpo(regs[i]["titulo"], 200), limpo(regs[i]["descricao"], 900), v] for n, (i, v) in enumerate(zip(alvos, vizinhos), 1)], [])
    ac.gravar(destino, "Prova cega, categorias", ["Categoria"], [[c] for c in sorted(set(z))], [])
    ac.gravar(destino, "Prova cega, gabarito", CAB_GABARITO,
              [[n, regs[i]["id"], z[i], motor[i], "Sim" if certo[i] else "Não", round(peso[bool(certo[i])], 6)] for n, i in enumerate(alvos, 1)], [])
    print("abas gravadas.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

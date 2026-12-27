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
from visao_chamado import SOLUCAO, Vetores, so_pedido, visao  # noqa: E402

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
            if linha[j] >= 0 and grupos[j] not in usados:
                usados.add(grupos[j])
                partes.append(f"{limpo(regs[j]['titulo'], 90)} => {z[j]}")
            if len(partes) == k:
                break
        saida.append(" || ".join(partes))
    return saida


CAB_REPETE = ["Nº", "ID Chamado", "Título", "Descrição sem a solução", "Chamados parecidos e a categoria deles", "Categoria conferida",
              "Motor com a solução", "Motor sem a solução", "Peso"]


def repetir(regs, z, grupos, gabarito: list[dict], motor) -> list[list]:
    """Os mesmos chamados da prova, agora so com o que existe na abertura.

    Nenhum chamado da prova aparece entre os parecidos de outro.
    """
    onde = {r["id"]: i for i, r in enumerate(regs)}
    alvos = [onde[ac.chave(g["ID Chamado"])] for g in gabarito]
    fora = {grupos[i] for i in alvos}
    base = [i for i in range(len(regs)) if grupos[i] not in fora] + alvos
    viz = parecidos([regs[i] for i in base], [z[i] for i in base], [grupos[i] if grupos[i] not in fora else "prova" for i in base], list(range(len(base) - len(alvos), len(base))))
    return [[g["Nº"], regs[i]["id"], limpo(regs[i]["titulo"], 200), limpo(so_pedido(regs[i]["descricao"]), 900), v, z[i], g["Resposta do motor"], motor[i], g["Peso"]]
            for g, i, v in zip(gabarito, alvos, viz)]


def medir_sem_solucao(regs, y, z, z0, grupos) -> None:
    """Nomes de hoje e cenario novo, com a descricao cortada antes da solucao."""
    import cenario_projeto as cp
    com = np.array([bool(SOLUCAO.search(str(r["descricao"] or ""))) for r in regs])
    vazio = np.array([not ac.norm(so_pedido(r["descricao"]).replace("Descrição", "")) for r in regs])
    print(f"descricoes com a solucao={com.mean():.4f} sem mais nada depois do corte={vazio.mean():.4f}")
    resumo, _, _ = cp.medir(regs, y, grupos, {"Nomes de hoje": np.array(y, dtype=object), "Segunda proposta": z0, "Cenário com Projeto, Limpeza e Materiais": z},
                            np.zeros(len(y), dtype=bool), base="Nomes de hoje", final="Cenário com Projeto, Limpeza e Materiais")
    for r in [cm.CAB_RESUMO[:7]] + [r[:7] for r in resumo]:
        print("SEM_SOLUCAO " + json.dumps(r, ensure_ascii=False))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--credenciais", default=None)
    ap.add_argument("--aplicar", action="store_true")
    ap.add_argument("--por-lado", type=int, default=60)
    ap.add_argument("--repetir", action="store_true", help="mesma prova, sem o texto da solucao")
    ap.add_argument("--medir", action="store_true", help="refaz o acerto geral sem o texto da solucao")
    args = ap.parse_args()
    import proposta_segunda as ps
    config = json.loads((planilha.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    sh = planilha.abrir_planilha(planilha.id_planilha(config), args.credenciais)
    hist = planilha.abrir_planilha(os.environ["HISTORICO_SPREADSHEET_ID"], args.credenciais)
    regs, y, grupos = ca.montar(sh, hist, config)
    alvos, _, _, z0 = cm.cenarios(regs, y, ps)
    z = alvos[cm.DEPOIS]
    if args.medir:
        medir_sem_solucao(regs, y, z, z0, grupos)
        return 0
    fica = [i for i, c in enumerate(z) if c is not None]
    regs, grupos, z = [regs[i] for i in fica], [grupos[i] for i in fica], z[fica]
    motor = responder(regs, z, grupos)
    certo = motor == z
    if args.repetir:
        destino = planilha.abrir_planilha(os.environ["ASSISTENTE_SPREADSHEET_ID"], args.credenciais)
        linhas = repetir(regs, z, grupos, ac.ler_colunas(destino, "Prova cega, gabarito", CAB_GABARITO), motor)
        print(f"chamados={len(z)} acerto do motor sem a solucao={certo.mean():.4f} na prova={sum(r[5] == r[7] for r in linhas)} de {len(linhas)}")
        if args.aplicar:
            ac.gravar(destino, "Prova cega, sem solução", CAB_REPETE, linhas, [])
            print("abas gravadas.")
        return 0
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

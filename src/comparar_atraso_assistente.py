#!/usr/bin/env python3
"""Quanto a categoria melhora se o assistente esperar um dia e ler mais do chamado.

Compara o que entra no treino e o que existe na hora de responder, com o modelo
geral e com a hierarquia mae -> filha. Referencia humana, corte no tempo e
dobras sorteadas por grupo textual. So leitura; imprime apenas agregados.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path

import numpy as np
from joblib import Parallel, delayed
from sklearn.model_selection import StratifiedGroupKFold

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assistente_chamados as ac  # noqa: E402
import construir_grupos_textuais as cgt  # noqa: E402
import planilha  # noqa: E402
from comparar_protocolos_assistente import linha  # noqa: E402
from hierarquia_categorias import Hierarquia, No  # noqa: E402
from tipo_manutencao import familia  # noqa: E402
from visao_chamado import Vetores, mensagens, visao  # noqa: E402

BASE, TUDO = ("texto",), ("texto", "historico", "ordem", "lugar")
# nome: (campos, visoes do treino em dias, visao da resposta em dias)
CENARIOS = {
    "abertura, so titulo e descricao": (BASE, (0,), 0),
    "abertura, com o local": (("texto", "lugar"), (0,), 0),
    "1 dia, treino com 1 dia": (TUDO, (1,), 1),
    "1 dia, treino com tudo": (TUDO, (None,), 1),
    "1 dia, treino com 1 dia e com tudo": (TUDO, (1, None), 1),
    "chamado encerrado, tudo escrito (teto)": (TUDO, (None,), None),
}

# As dobras sorteadas custam cinco treinos; ficam nos cenarios que respondem a pergunta.
SORTEADOS = ("abertura, so titulo e descricao", "1 dia, treino com 1 dia e com tudo", "chamado encerrado, tudo escrito (teto)")


MEIA_VIDA_ANOS = 1.5


def recencia(aberturas: np.ndarray) -> np.ndarray:
    """Chamado de 1,5 ano antes do mais novo do treino vale metade; media 1."""
    idade = (aberturas.max() - aberturas) / (365 * 86400)
    w = 0.5 ** (idade / MEIA_VIDA_ANOS)
    return w / w.mean()


def rodar(vis: dict, cenario: str, y, quando, a, b) -> dict:
    campos, treinos, resposta = CENARIOS[cenario]
    V = Vetores(campos)
    X = V.fit_transform([vis[d][k] for d in treinos for k in a])
    T, ya = V.transform([vis[resposta][k] for k in b]), np.concatenate([y[a]] * len(treinos))
    saida = {}
    for sufixo, w in (("", None), (" + recentes", np.concatenate([recencia(quando[a])] * len(treinos)))):
        geral, h = No(peso="balanced").treinar(X, ya, w), Hierarquia(peso="balanced").treinar(X, ya, w)
        saida |= {"geral" + sufixo: geral.classes_[geral.pesos(T).argmax(axis=1)], "mae depois filha" + sufixo: h.prever(T, True),
                  "mae x filha" + sufixo: h.prever(T, False), "mae" + sufixo: h.prever_mae(T)}
    return saida


def comparar(regs: list[dict], y: list[str], grupos: list[str], jobs: int = 4) -> None:
    n, y = len(regs), np.array(y, dtype=object)
    o = np.array(sorted(range(n), key=lambda i: regs[i]["abertura"]))
    quando = np.array([r["abertura"].timestamp() for r in regs])
    a, b = int(n * 0.7), int(n * 0.8)
    dobras = list(StratifiedGroupKFold(5, shuffle=True, random_state=42).split(np.zeros(n), y, grupos))
    partes = [*dobras, (o[:a], o[a:b]), (o[:b], o[b:])]
    vis = {d: [visao(r, d) for r in regs] for d in (0, 1, None)}
    for d, nome in ((1, "1 dia"), (None, "no fim")):
        print(f"{nome}: com historico={np.mean([bool(v['historico']) for v in vis[d]]):.1%} com ordem={np.mean([bool(v['ordem']) for v in vis[d]]):.1%} "
              f"| recentes: historico={np.mean([bool(vis[d][k]['historico']) for k in o[b:]]):.1%} ordem={np.mean([bool(vis[d][k]['ordem']) for k in o[b:]]):.1%}")
    tarefas = [(c, p) for c in CENARIOS for p in range(7) if p >= 5 or c in SORTEADOS]
    saidas = dict(zip(tarefas, Parallel(n_jobs=jobs)(delayed(rodar)(vis, c, y, quando, *partes[p]) for c, p in tarefas)))
    maes = np.array([familia(c) for c in y], dtype=object)
    for c in CENARIOS:
        print(f"\n== {c}")
        for m in saidas[c, 6]:
            alvo, v = (maes if m.split(" + ")[0] == "mae" else y), np.empty(n, dtype=object)
            if c in SORTEADOS:
                for p in range(5):
                    v[partes[p][1]] = saidas[c, p][m]
                print(linha(f"{m}, sorteado", alvo, v))
            print(linha(f"{m}, no tempo, validacao", alvo[partes[5][1]], saidas[c, 5][m]))
            print(linha(f"{m}, no tempo, recentes", alvo[partes[6][1]], saidas[c, 6][m]))


RETREINO = ("abertura, so titulo e descricao", "abertura, com o local", "1 dia, treino com 1 dia e com tudo")


def comparar_retreino(regs: list[dict], y: list[str], blocos: int = 10, jobs: int = 4) -> None:
    """Como no uso real: a cada bloco dos recentes, treina de novo com TODOS os anteriores."""
    n, y = len(regs), np.array(y, dtype=object)
    o = np.array(sorted(range(n), key=lambda i: regs[i]["abertura"]))
    quando = np.array([r["abertura"].timestamp() for r in regs])
    cortes = np.linspace(int(n * 0.8), n, blocos + 1).astype(int)
    partes = [(o[:i], o[i:j]) for i, j in zip(cortes[:-1], cortes[1:])]
    vis = {d: [visao(r, d) for r in regs] for d in (0, 1, None)}
    print(f"retreino: {blocos} blocos de ~{len(partes[0][1])} chamados, treino de {len(partes[0][0])} a {len(partes[-1][0])}")
    tarefas = [(c, p) for c in RETREINO for p in range(blocos)]
    saidas = dict(zip(tarefas, Parallel(n_jobs=jobs)(delayed(rodar)(vis, c, y, quando, *partes[p]) for c, p in tarefas)))
    alvo = y[o[cortes[0]:]]
    maes = np.array([familia(c) for c in alvo], dtype=object)
    for c in RETREINO:
        print(f"\n== {c}, treinando com todos os anteriores")
        for m in saidas[c, 0]:
            print(linha(m, maes if m.split(" + ")[0] == "mae" else alvo, np.concatenate([saidas[c, p][m] for p in range(blocos)])))


def montar(sh, hist, config) -> tuple[list[dict], list[str], list[str]]:
    glpi = {}
    for r in ac.ler_colunas(hist, "Chamados GLPI", ["ID Chamado", "DATA E HORA ABERTURA", "LOCALIZAÇÃO COMPLETA"]):
        glpi.setdefault(ac.chave(r["ID Chamado"]), r)
    ordens: dict = defaultdict(list)
    for r in ac.ler_colunas(hist, "Ordens de Serviços", ["Chamado vinculado", "Data"]):
        ordens[ac.chave(r["Chamado vinculado"])].append(ac.data(r["Data"]))
    historico = {ac.chave(r["ID Chamado"]): r["HISTÓRICO GLPI"]
                 for r in ac.ler_colunas(sh, config["aba_principal"], ["ID Chamado", "HISTÓRICO GLPI"])}
    regs = []
    for r in cgt.ler_registros(sh, config):
        i, ref = ac.chave(r["id"]), cgt.referencia_humana(r)
        abertura = ac.data(glpi.get(i, {}).get("DATA E HORA ABERTURA"))
        if not ref or abertura is None:
            continue
        datas = ordens.get(i, [])
        regs.append({"titulo": r["titulo"], "descricao": r["descricao_glpi"], "titulo_osm": r["titulo_osm"], "descricao_osm": r["descricao_osm"],
                     "historico": historico.get(i, ""), "local": glpi[i]["LOCALIZAÇÃO COMPLETA"], "abertura": abertura, "ref": ref,
                     "ordem": max(datas) if datas and all(datas) else None,
                     "grupo": cgt.hash_grupo([cgt.normalizar_texto(r[c]) for c in cgt.CAMPOS_TEXTUAIS])})
    cont = Counter(r["ref"] for r in regs)
    regs = [r for r in regs if cont[r["ref"]] >= 5]
    return regs, [r["ref"] for r in regs], [r["grupo"] for r in regs]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--credenciais", default=None)
    ap.add_argument("--retreino", action="store_true", help="treinar de novo a cada bloco, com todos os chamados anteriores")
    args = ap.parse_args()
    config = json.loads((planilha.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    sh = planilha.abrir_planilha(planilha.id_planilha(config), args.credenciais)
    hist = planilha.abrir_planilha(os.environ["HISTORICO_SPREADSHEET_ID"], args.credenciais)
    regs, y, grupos = montar(sh, hist, config)
    # Fuso: se a primeira mensagem vem antes da abertura, os relogios nao sao os mesmos.
    dif = np.array([(m[0][0] - r["abertura"]) / timedelta(hours=1) for r in regs if (m := mensagens(r["historico"]))])
    print(f"chamados={len(regs)} categorias={len(set(y))} horas ate a 1a mensagem: p5={np.percentile(dif, 5):.1f} mediana={np.median(dif):.1f} "
          f"antes_da_abertura={np.mean(dif < 0):.1%}")
    if args.retreino:
        comparar_retreino(regs, y)
    else:
        comparar(regs, y, grupos)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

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
from sklearn.metrics import accuracy_score, f1_score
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


def rodar(vis: dict, cenario: str, y, quando, a, b, sorteio: bool = False) -> dict:
    campos, treinos, resposta = CENARIOS[cenario]
    V = Vetores(campos)
    X = V.fit_transform([vis[d][k] for d in treinos for k in a])
    T, ya = V.transform([vis[resposta][k] for k in b]), np.concatenate([y[a]] * len(treinos))
    saida = {}
    pesos = [("", None)] if sorteio else [("", None), (" + recentes", np.concatenate([recencia(quando[a])] * len(treinos)))]
    for sufixo, w in pesos:
        geral, h = No(peso="balanced").treinar(X, ya, w), Hierarquia(peso="balanced").treinar(X, ya, w)
        saida |= {"geral" + sufixo: geral.classes_[geral.pesos(T).argmax(axis=1)], "mae depois filha" + sufixo: h.prever(T, True),
                  "mae x filha" + sufixo: h.prever(T, False), "mae" + sufixo: h.prever_mae(T)}
        if sorteio:
            saida["filha"] = h.prever_filha(T, [familia(c) for c in y[b]])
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


SORTEIO = ("abertura, so titulo e descricao", "1 dia, treino com 1 dia e com tudo", "chamado encerrado, tudo escrito (teto)")


def sortear(y, grupos, semente: int, juntos: bool, fracao: float = 0.3, quando=None, antigos: float = 0.0):
    """Teste sorteado com cada categoria nos dois lados; devolve (treino, teste).

    `antigos`: parte mais antiga, que vai inteira para o treino; o sorteio acontece
    no restante e `fracao` continua contada sobre o total.
    `juntos`: chamados de texto identico ficam todos do mesmo lado, para o teste
    nao ter copia do que o modelo ja viu.
    """
    rng = np.random.default_rng(semente)
    n = len(y)
    chave = np.asarray(grupos if juntos else np.arange(n).astype(str), dtype=object)
    livre = np.ones(n, dtype=bool)
    if antigos:
        livre[np.argsort(quando, kind="stable")[: int(n * antigos)]] = False
        fracao = fracao / (1 - antigos)
        if juntos:
            presos = set(chave[~livre])
            livre &= np.array([g not in presos for g in chave])
    teste = np.zeros(n, dtype=bool)
    for c in sorted(set(y[livre])):
        linhas = np.flatnonzero((y == c) & livre)
        unicos, onde = np.unique(chave[linhas].astype(str), return_inverse=True)
        ordem = rng.permutation(len(unicos))
        tamanho = np.bincount(onde)[ordem]
        antes = np.cumsum(tamanho) - tamanho
        # O meio do grupo decide o lado.
        vai = np.zeros(len(unicos), dtype=bool)
        vai[ordem[antes + tamanho / 2 <= fracao * len(linhas)]] = True
        teste[linhas[vai[onde]]] = True
    if juntos:  # grupo igual em categorias diferentes: fica no treino
        no_treino = set(chave[~teste])
        teste &= np.array([g not in no_treino for g in chave])
    return np.flatnonzero(~teste), np.flatnonzero(teste)


def comparar_sorteio(regs: list[dict], y: list[str], grupos: list[str], sementes=(1, 2, 3), jobs: int = 4,
                     antigos: float = 0.0) -> None:
    y = np.array(y, dtype=object)
    maes = np.array([familia(c) for c in y], dtype=object)
    quando = np.array([r["abertura"].timestamp() for r in regs])
    vis = {d: [visao(r, d) for r in regs] for d in (0, 1, None)}
    partes = {(s, j): sortear(y, grupos, s, j, quando=quando, antigos=antigos) for s in sementes for j in (True, False)}
    tarefas = [(c, k) for c in SORTEIO for k in partes]
    saidas = dict(zip(tarefas, Parallel(n_jobs=jobs)(delayed(rodar)(vis, c, y, quando, *partes[k], True) for c, k in tarefas)))
    for juntos, nome in ((True, "textos iguais do mesmo lado"), (False, "sorteio simples")):
        a, b = partes[sementes[0], juntos]
        print(f"\n#### antigos no treino={antigos:.0%}, {nome}: treino={len(a)} teste={len(b)} categorias no teste={len(set(y[b]))}, media de {len(sementes)} sorteios")
        for c in SORTEIO:
            print(f"== {c}")
            for m in saidas[c, (sementes[0], juntos)]:
                if m == "filha":
                    continue
                alvo = maes if m == "mae" else y
                v = [(alvo[partes[s, juntos][1]], saidas[c, (s, juntos)][m]) for s in sementes]
                ac_, po, ma = (np.mean([f(p, q) for p, q in v]) for f in (accuracy_score, _ponderado, _macro))
                print(f"  {m:<20} acerto={ac_:.3f} f1_ponderado={po:.3f} f1_macro={ma:.3f}")
    for c in SORTEIO:
        k = (sementes[0], True)
        b = partes[k][1]
        print(f"\n== por mae, {c} (f1 da mae | acerto da filha com a mae certa | f1 macro das filhas | n teste)")
        for m in sorted(set(maes[b])):
            s = maes[b] == m
            q = saidas[c, k]["filha"][s]
            print(f"  {m[:40]:<40} {f1_score(s, saidas[c, k]['mae'] == m):.3f} | {np.mean(q == y[b][s]):.3f} | {_macro(y[b][s], q):.3f} | {s.sum()}")
        print(f"  por filha (f1 no caminho mae -> filha | n teste)")
        for f in sorted(set(y[b])):
            print(f"    {f[:75]:<75} {f1_score(y[b] == f, saidas[c, k]['mae depois filha'] == f, zero_division=0):.3f} | {np.sum(y[b] == f)}")


def _ponderado(p, q) -> float:
    return f1_score(p, q, average="weighted", zero_division=0)


def _macro(p, q) -> float:
    return f1_score(p, q, average="macro", zero_division=0)


def montar(sh, hist, config, minimo: int = 5) -> tuple[list[dict], list[str], list[str]]:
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
        regs.append({"id": i, "titulo": r["titulo"], "descricao": r["descricao_glpi"], "titulo_osm": r["titulo_osm"], "descricao_osm": r["descricao_osm"],
                     "historico": historico.get(i, ""), "local": glpi[i]["LOCALIZAÇÃO COMPLETA"], "abertura": abertura, "ref": ref,
                     "ordem": max(datas) if datas and all(datas) else None,
                     "grupo": cgt.hash_grupo([cgt.normalizar_texto(r[c]) for c in cgt.CAMPOS_TEXTUAIS])})
    cont = Counter(r["ref"] for r in regs)
    regs = [r for r in regs if cont[r["ref"]] >= minimo]
    return regs, [r["ref"] for r in regs], [r["grupo"] for r in regs]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--credenciais", default=None)
    ap.add_argument("--retreino", action="store_true", help="treinar de novo a cada bloco, com todos os chamados anteriores")
    ap.add_argument("--sorteio", action="store_true", help="70%% sorteados para treinar e 30%% para testar")
    ap.add_argument("--misto", action="store_true", help="30%% mais antigos e 40%% sorteados para treinar, 30%% para testar")
    args = ap.parse_args()
    config = json.loads((planilha.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    sh = planilha.abrir_planilha(planilha.id_planilha(config), args.credenciais)
    hist = planilha.abrir_planilha(os.environ["HISTORICO_SPREADSHEET_ID"], args.credenciais)
    regs, y, grupos = montar(sh, hist, config)
    # Fuso: se a primeira mensagem vem antes da abertura, os relogios nao sao os mesmos.
    dif = np.array([(m[0][0] - r["abertura"]) / timedelta(hours=1) for r in regs if (m := mensagens(r["historico"]))])
    print(f"chamados={len(regs)} categorias={len(set(y))} horas ate a 1a mensagem: p5={np.percentile(dif, 5):.1f} mediana={np.median(dif):.1f} "
          f"antes_da_abertura={np.mean(dif < 0):.1%}")
    if args.sorteio or args.misto:
        comparar_sorteio(regs, y, grupos, antigos=0.3 if args.misto else 0.0)
    elif args.retreino:
        comparar_retreino(regs, y)
    else:
        comparar(regs, y, grupos)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

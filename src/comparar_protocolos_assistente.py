#!/usr/bin/env python3
"""Por que o assistente mede menos que os modelos do experimento.

Mede o linear_svc do experimento e o assistente nos mesmos chamados, com dobras
sorteadas por grupo textual e com corte no tempo. O assistente e treinado para
cada categoria, so nas preventivas, so nas corretivas e no geral, livre e com a
restricao de que preventiva e o resto nunca se misturam. O rotulo e sempre a
referencia humana. So leitura; imprime apenas agregados.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from joblib import Parallel, delayed
from sklearn.metrics import accuracy_score, f1_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.svm import LinearSVC

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assistente_chamados as ac  # noqa: E402
import construir_grupos_textuais as cgt  # noqa: E402
import modelos_zoo as zoo  # noqa: E402
import planilha  # noqa: E402
from hierarquia_categorias import Hierarquia  # noqa: E402
from tipo_manutencao import CORRETIVA, PREVENTIVA, familia, tipo_manutencao  # noqa: E402


CORTE_TREINO, CORTE_VALIDA = 0.7, 0.8


def texto(r: dict, osm: bool) -> str:
    campos = cgt.CAMPOS_TEXTUAIS if osm else cgt.CAMPOS_TEXTUAIS[:2]
    return "\n".join(r[c] for c in campos if r[c])


def texto_assistente(r: dict) -> str:
    titulo = ac.norm(r["titulo"])
    return f"{titulo} {titulo} {ac.norm(r['descricao_glpi'])[:1500]}"


def e_preventiva(categorias) -> np.ndarray:
    return np.array([tipo_manutencao(c) == PREVENTIVA for c in categorias], dtype=bool)


def _svm(X, y, peso):
    return LinearSVC(C=0.5, class_weight=peso).fit(X, y)


def com_restricao(porta, prev, resto, X) -> np.ndarray:
    """A porta decide se e preventiva; cada especialista so conhece as suas categorias."""
    sim = porta.predict(X).astype(bool)
    return np.where(sim, prev.predict(X), resto.predict(X))


def rodar_experimento(treino, y, teste) -> dict:
    m = zoo.criar_modelo("linear_svc").fit(treino, y)
    return {"geral": np.asarray(m.predict_score(teste)[0], dtype=object)}


def rodar_assistente(treino, y, teste, peso, y_teste) -> dict:
    """Quatro treinos do pedido: cada categoria, so preventiva, so corretiva e geral."""
    y = np.asarray(y, dtype=object)
    vet = ac.vetorizador()
    X, T = vet.fit_transform(treino), vet.transform(teste)
    tipos = np.array([tipo_manutencao(c) for c in y])
    prev = tipos == PREVENTIVA
    geral = _svm(X, y, peso)
    so_prev, resto = _svm(X[prev], y[prev], peso), _svm(X[~prev], y[~prev], peso)
    so_corr = _svm(X[tipos == CORRETIVA], y[tipos == CORRETIVA], peso)
    porta = _svm(X, prev.astype(int), None)
    h = Hierarquia(peso=peso).treinar(X, y)
    maes = [familia(c) for c in y_teste]
    # LinearSVC treina um detector sim/nao por categoria; D > 0 e a resposta de cada um.
    return {"geral": geral.predict(T), "restrito": com_restricao(porta, so_prev, resto, T), "prev": so_prev.predict(T),
            "corr": so_corr.predict(T), "porta": porta.predict(T).astype(bool),
            "hier": h.prever(T, True), "hier_solta": h.prever(T, False), "mae": h.prever_mae(T), "filha": h.prever_filha(T, maes),
            "detector": (geral.classes_, geral.decision_function(T) > 0)}


def linha(nome: str, y, p) -> str:
    return (f"  {nome:<44} n={len(y):<6} acerto={accuracy_score(y, p):.3f} f1_ponderado={f1_score(y, p, average='weighted', zero_division=0):.3f} "
            f"f1_macro={f1_score(y, p, average='macro', zero_division=0):.3f}")


def comparar(regs: list[dict], y: list[str], grupos: list[str], ordem: list[int], jobs: int = 4) -> None:
    n, y = len(regs), np.array(y, dtype=object)
    a, b = int(n * CORTE_TREINO), int(n * CORTE_VALIDA)
    o = np.array(ordem)
    recentes = o[b:]
    dobras = list(StratifiedGroupKFold(5, shuffle=True, random_state=42).split(np.zeros(n), y, grupos))
    partes = [*dobras, (o[:a], o[a:b]), (o[:b], recentes)]
    osm = np.array([bool(r["titulo_osm"] or r["descricao_osm"]) for r in regs])
    tipos = np.array([tipo_manutencao(c) for c in y])
    print(f"chamados={n} categorias={len(set(y))} recentes={len(recentes)} com_osm={osm.mean():.1%} "
          f"preventivas={np.mean(tipos == PREVENTIVA):.1%} preventivas_recentes={np.mean(tipos[recentes] == PREVENTIVA):.1%}")
    textos = {"com": [texto(r, True) for r in regs], "sem": [texto(r, False) for r in regs], "ass": [texto_assistente(r) for r in regs]}
    rodadas = [("experimento com O.S.M.", rodar_experimento, "com", ()), ("experimento sem O.S.M.", rodar_experimento, "sem", ()),
               ("assistente", rodar_assistente, "ass", (None,)), ("assistente equilibrado", rodar_assistente, "ass", ("balanced",))]
    tarefas = [(r, p) for r in rodadas for p in range(len(partes))]
    saidas = Parallel(n_jobs=jobs)(
        delayed(f)([textos[c][k] for k in partes[p][0]], y[partes[p][0]], [textos[c][k] for k in partes[p][1]], *extra, *([y[partes[p][1]]] if extra else []))
        for (_, f, c, extra), p in tarefas)
    por = {(r[0], p): s for (r, p), s in zip(tarefas, saidas)}

    def juntar(nome, chave):
        v = np.empty(n, dtype=object)
        for p in range(5):
            v[partes[p][1]] = por[nome, p][chave]
        return v

    prev, corr = tipos == PREVENTIVA, tipos == CORRETIVA
    for nome, *_ in rodadas:
        print(f"\n== {nome}")
        for chave, rotulo in (("geral", "geral livre"), ("restrito", "geral com restricao"),
                              ("hier", "mae depois filha"), ("hier_solta", "mae x filha")):
            if chave not in por[nome, 0]:
                continue
            v = juntar(nome, chave)
            print(linha(f"{rotulo}, sorteado", y, v))
            print(linha(f"{rotulo}, sorteado, so recentes", y[recentes], v[recentes]))
            print(linha(f"{rotulo}, no tempo, validacao", y[o[a:b]], por[nome, 5][chave]))
            print(linha(f"{rotulo}, no tempo, recentes", y[recentes], por[nome, 6][chave]))
            q = por[nome, 6][chave]
            print(f"    troca entre preventiva e o resto nos recentes: {np.mean(e_preventiva(q) != prev[recentes]):.2%}")
        if "mae" in por[nome, 0]:
            maes = np.array([familia(c) for c in y], dtype=object)
            vm, vf = juntar(nome, "mae"), juntar(nome, "filha")
            print(linha("so a mae, sorteado", maes, vm))
            print(linha("so a mae, no tempo, recentes", maes[recentes], por[nome, 6]["mae"]))
            print("  filha com a mae certa (acerto e f1 sorteado | acerto no tempo | recentes)")
            for m in sorted(set(maes)):
                s, k = maes == m, maes[recentes] == m
                certo = np.mean(por[nome, 6]["filha"][k] == y[recentes][k]) if k.any() else float("nan")
                print(f"    {m[:48]:<48} n={s.sum():<5} filhas={len(set(y[s])):<3} mae_f1={f1_score(maes == m, vm == m, zero_division=0):.3f} "
                      f"filha={np.mean(vf[s] == y[s]):.3f} f1_macro={f1_score(y[s], vf[s], average='macro', zero_division=0):.3f} | {certo:.3f} | {k.sum()}")
        for chave, rotulo, m in (("prev", "so preventiva", prev), ("corr", "so corretiva", corr)):
            if chave in por[nome, 0]:
                v = juntar(nome, chave)
                print(linha(f"{rotulo}, sorteado", y[m], v[m]))
                print(linha(f"{rotulo}, no tempo, recentes", y[recentes][m[recentes]], por[nome, 6][chave][m[recentes]]))

    for nome in ("assistente", "assistente equilibrado"):
        print(f"\n== {nome}, cada categoria sozinha (f1 sorteado | f1 no tempo | recentes)")
        soma = []
        for c in sorted(set(y)):
            v = np.zeros(n, dtype=bool)
            for p in range(5):
                cl, d = por[nome, p]["detector"]
                if c in cl:
                    v[partes[p][1]] = d[:, list(cl).index(c)]
            cl, d = por[nome, 6]["detector"]
            q = d[:, list(cl).index(c)] if c in cl else np.zeros(len(recentes), dtype=bool)
            f, g = f1_score(y == c, v, zero_division=0), f1_score(y[recentes] == c, q, zero_division=0)
            k = int(np.sum(y[recentes] == c))
            soma.append((int(np.sum(y == c)), f))
            print(f"  {c[:70]:<70} n={np.sum(y == c):<5} {f:.3f} | {g if k else float('nan'):.3f} | {k}")
        print(f"  media simples={np.mean([f for _, f in soma]):.3f} media pelo volume={np.average([f for _, f in soma], weights=[k for k, _ in soma]):.3f}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--credenciais", default=None)
    args = ap.parse_args()
    config = json.loads((planilha.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    sh = planilha.abrir_planilha(planilha.id_planilha(config), args.credenciais)
    hist = planilha.abrir_planilha(os.environ["HISTORICO_SPREADSHEET_ID"], args.credenciais)
    datas = {ac.chave(r["ID Chamado"]): ac.data(r["DATA E HORA ABERTURA"])
             for r in ac.ler_colunas(hist, "Chamados GLPI", ["ID Chamado", "DATA E HORA ABERTURA"])}
    todos = cgt.ler_registros(sh, config)
    regs = [r for r in todos if cgt.referencia_humana(r) and datas.get(ac.chave(r["id"]))]
    cont = Counter(cgt.referencia_humana(r) for r in regs)
    regs = [r for r in regs if cont[cgt.referencia_humana(r)] >= 5]
    y = [cgt.referencia_humana(r) for r in regs]
    usado = [str(r["categoria_manual"] or r["categoria_historica"]) for r in regs]
    print(f"lidos={len(todos)} com_referencia_e_data={len(regs)} rotulo_do_assistente_igual_a_referencia={np.mean([a == b for a, b in zip(usado, y)]):.1%}")
    grupos = [cgt.hash_grupo([cgt.normalizar_texto(r[c]) for c in cgt.CAMPOS_TEXTUAIS]) for r in regs]
    ordem = sorted(range(len(regs)), key=lambda i: datas[ac.chave(regs[i]["id"])])
    comparar(regs, y, grupos, ordem)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Treina o motor com as categorias finais do autor e mede contra o motor de hoje.

Os dois respondem aos mesmos chamados e sao conferidos contra as mesmas categorias finais.
O motor de hoje aprende com as categorias gravadas e so tem os nomes trocados na resposta.
Duas leituras: na abertura (titulo e descricao, sem a solucao) e depois de fechado (tudo).
As decisoes dos chamados do teste nunca entram no treino, e textos iguais ficam do mesmo lado.
A regra so vale quando acertou no treino. O corte de confianca sai de uma parte do treino.
So leitura da origem; o registro mostra apenas agregados e nomes de categorias.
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
from sklearn.metrics import f1_score

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assistente_chamados as ac  # noqa: E402
import comparar_atraso_assistente as ca  # noqa: E402
import planilha  # noqa: E402
import regras_chamado as rc  # noqa: E402
from hierarquia_categorias import Hierarquia  # noqa: E402
from modelo_proprio import hash_estavel  # noqa: E402
from teto_categorias import limiar_para  # noqa: E402
from tipo_manutencao import familia  # noqa: E402
from visao_chamado import SOLUCAO, Vetores, mensagens, visao  # noqa: E402

JANELAS = ((0.7, 0.8), (0.8, 0.9), (0.9, 1.0))
MOMENTOS = {"abertura": (ca.BASE, 0), "fechado": (ca.TUDO, None)}
HOJE, NOVO, REGRAS = "motor de hoje", "treinado com as decisões", "com as decisões e as regras"
ALVOS, MINIMO, PRECISAO = (0.95, 0.90), 5, 0.90
CAB_RESUMO = ["Leitura", "Motor", "Teste", "Acerto", "F1 macro", "Acerto sem as preventivas", "Acerto nos rótulos revisados", "Acerto nos que mudam de categoria", "Acerto nos que não mudam"]
CAB_DUVIDA = ["Leitura", "Teste", "Acerto buscado nos aceitos", "Parte aceita sem conferir", "Acerto nos aceitos", "Vão para você, a cada 100"]
CAB_F1 = ["Categoria", "Chamados", "Hoje, abertura", "Decisões e regras, abertura", "Decisões e regras, fechado"]
CAB_LISTA = ["ID Chamado", "Ano", "Título", "Categoria final", "O motor indica", "Confiança", "Leitura", "Já avaliado por você", "Concorda com a final"]


def resposta_da_equipe(r: dict) -> str:
    """Ultimas palavras da equipe: solucao da descricao e mensagens do historico."""
    m = SOLUCAO.search(str(r["descricao"] or ""))
    return " ".join([m.group(0) if m else "", *(x for _, x in mensagens(r["historico"]))])


def ler_regras(regs) -> list[dict]:
    return [{"grupo": rc.grupo(r["titulo"]), "item": rc.item(r["titulo"]), "encerrado": rc.encerrado(resposta_da_equipe(r))} for r in regs]


def precisao(R, z, a, momento: str) -> dict:
    """{regra: acerto no treino}, so das que dispararam o bastante e acertaram o bastante."""
    v = defaultdict(list)
    for i in a:
        g, it, e = R[i]["grupo"], R[i]["item"], R[i]["encerrado"]
        if g:
            v["grupo", g[0]].append((familia(z[i]) == rc.PREVENTIVA) == g[1])
        if it:
            v["item", it[0]].append(z[i].startswith(it[1]))
        if e and momento == "fechado":
            v["encerrado", e[0]].append(z[i].startswith(e[1]))
    return {k: float(np.mean(c)) for k, c in v.items() if len(c) >= MINIMO and np.mean(c) >= PRECISAO}


def responder(m: Hierarquia, T, R, b, valem: dict | None) -> tuple[np.ndarray, np.ndarray]:
    """Categoria e confianca; `valem` None deixa as regras de fora."""
    solto, classes = m.pesos(T, False), m.classes_
    prev = np.array([familia(c) == rc.PREVENTIVA for c in classes])
    livre = np.ones(solto.shape, dtype=bool)
    fixa: dict[int, tuple[int, float]] = {}
    for k, i in enumerate(b if valem else ()):
        g, it, e = R[i]["grupo"], R[i]["item"], R[i]["encerrado"]
        if g and ("grupo", g[0]) in valem and (prev == g[1]).any():
            livre[k] = prev == g[1]
        for tipo, x in (("encerrado", e), ("item", it)):
            if x and (tipo, x[0]) in valem:
                onde = np.flatnonzero([c.startswith(x[1]) for c in classes])
                if len(onde):
                    fixa[k] = (onde[solto[k, onde].argmax()], valem[tipo, x[0]])
                    break
    M = m.mae.pesos(T)
    P = np.where(livre, solto, 0.0) + 1e-12 * livre
    P = P / P.sum(axis=1, keepdims=True)
    # A filha sai da mae escolhida entre as que a regra deixa.
    maes_ok = np.array([[livre[k][m.mae_da_classe == c].any() for c in m.mae.classes_] for k in range(len(livre))])
    mae = m.mae.classes_[np.where(maes_ok, M, -1.0).argmax(axis=1)]
    quem = np.where(livre & (m.mae_da_classe[None, :] == mae[:, None]), P, -1.0).argmax(axis=1)
    conf = P[np.arange(len(P)), quem]
    for k, (j, c) in fixa.items():
        conf[k] = c if quem[k] != j else max(c, conf[k])
        quem[k] = j
    return classes[quem].astype(object), conf


def rodada(vis, R, hoje, z, nomes: dict, grupos, a, b, no_tempo: bool) -> dict:
    a, b = np.asarray(a), np.asarray(b)
    if no_tempo:  # a parte mais nova do treino marca o corte de confianca
        corte = int(len(a) * 0.85)
        base, juri = a[:corte], a[corte:]
    else:
        g = np.array([hash_estavel(grupos[k], 11) for k in a])
        base, juri = a[g >= 0.2], a[g < 0.2]
    saida = {}
    for momento, (campos, dias) in MOMENTOS.items():
        v, V = vis[dias], Vetores(campos)
        X, T = V.fit_transform([v[k] for k in a]), V.transform([v[k] for k in b])
        p = Hierarquia(peso="balanced").treinar(X, hoje[a]).prever(T, True)
        saida[momento, HOJE] = np.array([nomes.get(c, c) for c in p], dtype=object), None, None
        m, valem = Hierarquia(peso="balanced").treinar(X, z[a]), precisao(R, z, a, momento)
        saida[momento, NOVO] = *responder(m, T, R, b, None), None
        V = Vetores(campos)
        X, J = V.fit_transform([v[k] for k in base]), V.transform([v[k] for k in juri])
        q, c = responder(Hierarquia(peso="balanced").treinar(X, z[base]), J, R, juri, precisao(R, z, base, momento))
        cortes = {alvo: limiar_para(c, q == z[juri], alvo) for alvo in ALVOS}
        saida[momento, REGRAS] = *responder(m, T, R, b, valem), cortes
        saida[momento, "regras"] = valem
    return saida


def medir(regs, hoje, z, nomes, grupos, revisado, jobs: int = 4) -> dict:
    hoje, z = np.array(hoje, dtype=object), np.array(z, dtype=object)
    o = np.argsort([r["abertura"].timestamp() for r in regs], kind="stable")
    partes = [("sorteio", *ca.sortear(z, grupos, s, True), False) for s in (1, 2, 3)]
    partes += [("chamados novos", o[: int(len(z) * i)], o[int(len(z) * i): int(len(z) * f)], True) for i, f in JANELAS]
    vis, R = {d: [visao(r, d) for r in regs] for d in (0, None)}, ler_regras(regs)
    S = Parallel(n_jobs=jobs)(delayed(rodada)(vis, R, hoje, z, nomes, grupos, a, b, t) for _, a, b, t in partes)
    prev = np.array([familia(c) == rc.PREVENTIVA for c in z])
    muda = np.array([nomes.get(c, c) != f for c, f in zip(hoje, z)])
    resumo, duvida, por_parte = [], [], []
    for momento in MOMENTOS:
        for motor in (HOJE, NOVO, REGRAS):
            for teste in ("sorteio", "chamados novos"):
                L = []
                for (t, _, b, _), s in zip(partes, S):
                    if t != teste:
                        continue
                    ok = s[momento, motor][0] == z[b]
                    f1 = f1_score(z[b].astype(str), s[momento, motor][0].astype(str), average="macro", zero_division=0)
                    L.append([ok.mean(), f1, *(ok[k].mean() if k.any() else np.nan for k in (~prev[b], revisado[b], muda[b], ~muda[b]))])
                resumo.append([momento, motor, teste, *(round(float(x), 4) for x in np.nanmean(L, axis=0))])
                por_parte.append([momento, motor, teste, *(round(float(x[0]), 4) for x in L)])
        for teste in ("sorteio", "chamados novos"):
            for alvo in ALVOS:
                L = []
                for (t, _, b, _), s in zip(partes, S):
                    if t == teste:
                        q, c, cortes = s[momento, REGRAS]
                        k = c >= cortes[alvo]
                        L.append([k.mean(), (q == z[b])[k].mean() if k.any() else np.nan])
                p, acerto = np.nanmean(L, axis=0)
                duvida.append([momento, teste, alvo, round(float(p), 4), round(float(acerto), 4), round(100 * (1 - float(p)), 1)])
    novos = [(b, s) for (t, _, b, _), s in zip(partes, S) if t == "chamados novos"]
    alvo = np.concatenate([z[b] for b, _ in novos])
    junto = lambda m, k: np.concatenate([s[m, k][0] for _, s in novos])  # noqa: E731
    P = [junto("abertura", HOJE), junto("abertura", REGRAS), junto("fechado", REGRAS)]
    F = [[c, int((alvo == c).sum()), *(round(float(f1_score(alvo == c, p == c, zero_division=0)), 4) for p in P)] for c in sorted(set(alvo))]
    lista = []
    for b, s in novos:
        for momento in MOMENTOS:
            q, c, cortes = s[momento, REGRAS]
            lista += [[regs[i]["id"], regs[i]["abertura"].year, str(regs[i]["titulo"])[:150], z[i], q[k], round(float(c[k]), 4), momento, "Sim" if revisado[i] else "Não", "Sim" if q[k] == z[i] else "Não"] for k, i in enumerate(b) if c[k] < cortes[ALVOS[0]]]
    conta = Counter(k for s in S for m in MOMENTOS for k in s[m, "regras"])
    return {"resumo": resumo, "duvida": duvida, "partes": por_parte, "f1": F, "lista": sorted(lista, key=lambda r: (r[6], r[5])),
            "regras": sorted((" ".join(k), v) for k, v in conta.items()), "tamanhos": [(t, len(a), len(b)) for t, a, b, _ in partes]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--credenciais", default=None)
    ap.add_argument("--aplicar", action="store_true", help="gravar as abas Treino na planilha restrita")
    args = ap.parse_args()
    config = json.loads((planilha.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    sh = planilha.abrir_planilha(planilha.id_planilha(config), args.credenciais)
    hist = planilha.abrir_planilha(os.environ["HISTORICO_SPREADSHEET_ID"], args.credenciais)
    destino = planilha.abrir_planilha(os.environ["ASSISTENTE_SPREADSHEET_ID"], args.credenciais)
    final = {ac.chave(r["ID Chamado"]): str(r["Categoria nova"]).strip() for r in ac.ler_colunas(destino, "Mudança, chamados de hoje", ["ID Chamado", "Categoria nova"])}
    A, B = "Categoria no GLPI ou nome usado no teste", "Nome novo"
    nomes = {str(r[A]).strip(): str(r[B]).strip() for r in ac.ler_colunas(destino, "Mudança, nomes", [A, B]) if r[A] and r[B] != "Falta decidir"}
    suspeitos = {ac.chave(r["ID Chamado"]) for r in ac.ler_colunas(destino, "Rótulos suspeitos", ["ID Chamado"])}
    regs, hoje, grupos = ca.montar(sh, hist, config)
    fica = [i for i, r in enumerate(regs) if final.get(r["id"], "") not in ("", "Falta decidir")]
    regs, hoje, grupos = [regs[i] for i in fica], [hoje[i] for i in fica], [grupos[i] for i in fica]
    z, revisado = [final[r["id"]] for r in regs], np.array([r["id"] in suspeitos for r in regs])
    muda = sum(nomes.get(c, c) != f for c, f in zip(hoje, z))
    print("BASE " + json.dumps({"chamados": len(z), "categorias": len(set(z)), "revisados": int(revisado.sum()), "mudam": muda}, ensure_ascii=False))
    r = medir(regs, hoje, z, nomes, grupos, revisado)
    print("TAMANHOS " + json.dumps(r["tamanhos"], ensure_ascii=False))
    for nome, linhas in (("RESUMO", [CAB_RESUMO] + r["resumo"]), ("DUVIDA", [CAB_DUVIDA] + r["duvida"]), ("PARTES", r["partes"]), ("REGRAS", r["regras"]), ("F1", [CAB_F1] + r["f1"])):
        for x in linhas:
            print(f"{nome} " + json.dumps(x, ensure_ascii=False))
    print("LISTA " + json.dumps(Counter(" | ".join((x[6], "avaliado " + x[7], "concorda " + x[8])) for x in r["lista"]), ensure_ascii=False))
    if not args.aplicar:
        print("modo=dry-run (nada gravado).")
        return 0
    ac.gravar(destino, "Treino, resumo", CAB_RESUMO, r["resumo"], [4, 5, 6, 7, 8, 9])
    ac.gravar(destino, "Treino, dúvidas a cada 100", CAB_DUVIDA, r["duvida"], [3, 4, 5])
    ac.gravar(destino, "Treino, categorias", CAB_F1, r["f1"], [3, 4, 5])
    ac.gravar(destino, "Treino, chamados em dúvida", CAB_LISTA, r["lista"], [6])
    print("abas gravadas.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

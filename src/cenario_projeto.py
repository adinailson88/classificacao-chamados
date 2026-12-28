#!/usr/bin/env python3
"""E se Projeto ou reforma e Limpeza deixassem de existir? Simulacao, so leitura da origem.

Cada chamado das duas vai para a categoria do objeto citado no titulo. Quem nao cita
objeto sai do treino do cenario e do teste de todos. A segunda proposta e `com elaboracao`
respondem pelos mesmos chamados; `sem` responde por menos, porque projeto sem objeto fica sem destino.
`com elaboracao` guarda uma categoria so para elaborar ou analisar projeto.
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
from agora_e_depois import JANELAS  # noqa: E402
from hierarquia_categorias import Hierarquia  # noqa: E402
from visao_chamado import Vetores, visao  # noqa: E402

LIMPEZA = "Suprimentos / Apoio Técnico > Limpeza de equipamentos, ambiente e mobiliário"
ELABORAR = "Projetos e Reformas > Elaboração e análise de projeto"
AGORA, SEM, COM = "Segunda proposta", "Sem Projeto e sem Limpeza", "Sem Limpeza, e Projeto só para elaborar ou analisar"
_E = re.compile(r"\b(ante ?projetos?|projetos? (de|para|eletric\w+|hidr\w+|arquitet\w+|basico|executivo)|elaborac\w+|elaborar|layout)\b")
CAB_RESUMO = ["Situação", "Categorias", "Chamados na conta", "Acerto, 70% sorteado", "F1 macro, 70% sorteado", "Acerto, chamados novos", "F1 macro, chamados novos",
              "Acerto nas demais categorias, sorteado", "Acerto nas demais categorias, novos", "Acerto nos chamados das duas, sorteado"]
CAB_LISTA = ["ID Chamado", "Ano", "Título", "Categoria corrigida hoje", SEM, COM, "Motivo", "Sua avaliação"]
CAB_CATEGORIAS = ["Categoria", "Chamados que recebe", "F1 na segunda proposta", f"F1, {COM[0].lower() + COM[1:]}", "Chamados no teste, por sorteio"]


def regras(ps) -> list:
    extras = (("ar condicionado", ps.SPLIT, r"(quadros? de )?ar condicionado|climatizac\w+"), ("câmera", ps.CAMERA, r"cameras?"),
              ("pintura", ps.EP + "Pintura", r"pinturas?|pintar"), ("rede", ps.propor(ps.REDE), r"(novos )?pontos? de (rede|logic\w+)|rede (cabeada|wireless|wi ?fi)|infraestrutura de rede|ap ruckus|wi ?fi"),
              ("bomba", ps.HI + "Bomba", r"bombas?"), ("subestação", ps.EL + "Subestação", r"subestac\w+"), ("luminária", ps.propor(ps.LUZ), r"globos?"),
              ("telhado", ps.GOTEIRA, r"telhados?|calhas?"), ("suporte", ps.ASSENTO, r"tvs?|suportes?|mura(l|is)|artefatos"),
              ("entulho", "Área Externa e Ambiental > Poda, roçagem, drenagem e área externa", r"entulhos?|bota ?fora"),
              ("outro setor", ps.FORA, r"e ?mail|sigaa"))
    return [(k, d, re.compile(rf"\b({v})\b")) for k, d, v in extras] + list(ps.OBJETOS)


def objeto(titulo: str, R) -> tuple[str, str | None]:
    t = ac.norm(titulo)
    achados = [(m.start(), i) for i, (_, _, r) in enumerate(R) if (m := r.search(t))]
    return R[min(achados)[1]][:2] if achados else ("sem objeto no título", None)


def cenarios(regs, y, ps) -> tuple[dict, np.ndarray, list]:
    """Rotulos de cada cenario; None marca quem precisa de leitura humana."""
    R, z = regras(ps), np.array([ps.nova(c, r["titulo"]) for c, r in zip(y, regs)], dtype=object)
    das_duas, sem, com, motivo = np.isin(z.astype(str), [ps.PROJETO, LIMPEZA]), z.copy(), z.copy(), [""] * len(z)
    for i in np.flatnonzero(das_duas):
        k, d = objeto(regs[i]["titulo"], R)
        elabora = z[i] == ps.PROJETO and (y[i].startswith("Projeto >") or bool(_E.search(ac.norm(regs[i]["titulo"]))))
        sem[i], com[i] = d, ELABORAR if elabora else d
        motivo[i] = "elabora ou analisa projeto" if elabora else k
    return {AGORA: z, SEM: sem, COM: com}, das_duas, motivo


def medir(regs, y, grupos, alvos, das_duas, jobs: int = 4, base: str = AGORA, final: str = COM) -> tuple[list, list, list]:
    y, o, n = np.array(y, dtype=object), np.argsort([r["abertura"].timestamp() for r in regs], kind="stable"), len(y)
    tem = {m: np.array([v is not None for v in z]) for m, z in alvos.items()}
    conta = {m: v & tem[final] for m, v in tem.items()}
    partes = [ca.sortear(y, grupos, s, True) for s in (1, 2, 3)] + [(o[: int(n * i)], o[int(n * i): int(n * f)]) for i, f in JANELAS]
    partes = [(np.asarray(a), np.asarray(b)) for a, b in partes]
    vis = [visao(r, 0) for r in regs]

    def rodada(a, b):
        V = Vetores(ca.BASE)
        X, T = V.fit_transform([vis[k] for k in a]), V.transform([vis[k] for k in b])
        return {m: Hierarquia(peso="balanced").treinar(X[tem[m][a]], z[a][tem[m][a]].astype(str)).prever(T, True) for m, z in alvos.items()}

    S = Parallel(n_jobs=jobs)(delayed(rodada)(a, b) for a, b in partes)
    resumo, pares = [], []
    for m, z in alvos.items():
        L = []
        for (_, b), s in zip(partes, S):
            k = conta[m][b]
            b, q = b[k], s[m][k]
            ok, d = z[b] == q, das_duas[b]
            L.append((ok.mean(), f1_score(z[b].astype(str), q.astype(str), average="macro", zero_division=0), ok[~d].mean(), ok[d].mean() if d.any() else np.nan))
        L = np.array(L)
        resumo.append([m, len({v for v in z if v is not None}), int(conta[m].sum()),
                       *(round(float(v), 4) for v in (L[:3, 0].mean(), L[:3, 1].mean(), L[3:, 0].mean(), L[3:, 1].mean(), L[:3, 2].mean(), L[3:, 2].mean(), L[:3, 3].mean()))])
        pares.append([m, *(round(float(v), 4) for v in L[:, 2])])
    recebe = Counter(c for c, d, s in zip(alvos[final], das_duas, tem[final]) if d and s)

    def f1(m, c):
        v = [f1_score((alvos[m][b] == c)[conta[m][b]], (s[m] == c)[conta[m][b]], zero_division=0) for (_, b), s in zip(partes[:3], S)]
        return round(float(np.mean(v)), 4) if (alvos[m] == c).any() else ""

    categorias = [[c, q, f1(base, c), f1(final, c), round(float(np.mean([np.sum(alvos[final][b] == c) for _, b in partes[:3]])), 1)] for c, q in recebe.most_common()]
    return resumo, categorias, pares


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--credenciais", default=None)
    ap.add_argument("--aplicar", action="store_true")
    args = ap.parse_args()
    import proposta_segunda as ps
    config = json.loads((planilha.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    sh = planilha.abrir_planilha(planilha.id_planilha(config), args.credenciais)
    hist = planilha.abrir_planilha(os.environ["HISTORICO_SPREADSHEET_ID"], args.credenciais)
    regs, y, grupos = ca.montar(sh, hist, config)
    alvos, das_duas, motivo = cenarios(regs, y, ps)
    for m in (SEM, COM):
        for origem in (ps.PROJETO, LIMPEZA):
            print("DESTINO " + json.dumps([m, origem, Counter(str(alvos[m][i]) for i in np.flatnonzero(alvos[AGORA] == origem)).most_common()], ensure_ascii=False))
    resumo, categorias, pares = medir(regs, y, grupos, alvos, das_duas)
    for r in [CAB_RESUMO] + resumo:
        print("RESUMO " + json.dumps(r, ensure_ascii=False))
    for r in pares:
        print("PARES " + json.dumps(r, ensure_ascii=False))
    for r in categorias:
        print("CATEGORIA " + json.dumps(r, ensure_ascii=False))
    if not args.aplicar:
        print("modo=dry-run (nada gravado).")
        return 0
    lista = [[regs[i]["id"], regs[i]["abertura"].year, str(regs[i]["titulo"])[:150], y[i], alvos[SEM][i] or "Precisa de leitura", alvos[COM][i] or "Precisa de leitura", motivo[i], "Pendente"]
             for i in np.flatnonzero(das_duas)]
    lista.sort(key=lambda r: (r[5] != "Precisa de leitura", r[5], r[1]))
    destino = planilha.abrir_planilha(os.environ["ASSISTENTE_SPREADSHEET_ID"], args.credenciais)
    ac.gravar(destino, "Cenário Projeto, resumo", CAB_RESUMO, resumo, [4, 5, 6, 7, 8, 9, 10])
    ac.gravar(destino, "Cenário Projeto, categorias", CAB_CATEGORIAS, categorias, [3, 4])
    ac.gravar(destino, "Cenário Projeto, chamados", CAB_LISTA, lista, [])
    print("abas gravadas.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

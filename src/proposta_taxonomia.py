#!/usr/bin/env python3
"""Proposta de nomes e estrutura para as categorias, e a medida dela contra a atual.

Juntar categorias sobe o acerto sozinho, por isso a comparacao tem tres defesas:
o modelo atual tambem e lido na estrutura nova (o que sobe so por juntar), o Kappa
desconta o acaso e o teste `coerencia` corrige so o treino e mantem o gabarito
humano dos chamados recentes sem nenhuma mudanca.
So le a planilha e imprime agregados.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

import numpy as np
from joblib import Parallel, delayed
from sklearn.metrics import accuracy_score, cohen_kappa_score, f1_score

import assistente_chamados as ac
import comparar_atraso_assistente as ca
import planilha
from hierarquia_categorias import Hierarquia, No
from visao_chamado import Vetores, visao

EP, EL, HI, MP = "Estrutura Predial > ", "Elétrica > ", "Hidrossanitária > ", "Manutenção Preventiva > "
ALVENARIA = EP + "Alvenaria / Pisos / Estrutura"
INSTALACAO = ("Instalação de Acessórios e Mobiliário > Instalação/reparo de equipamentos "
              "(Suportes de TV, acessórios de banheiro e quadro branco)")
REDE = "TI / Dados / Rede > Ponto de rede / fibra ótica / Wi-fi"
ERRO = "Outros > Erro de chamado"
TOMADAS = EL + "Instalações elétricas"
FIXAR = "Fixação e Sinalização > Quadro, suporte, dispenser e prateleira"
PLACA = "Fixação e Sinalização > Placa e sinalização tátil"
GOTEIRA = EP + "Goteira, infiltração, telhado e calha"
CAMERA = "TI / Dados / Rede > Câmera"
PROJETO = "Projetos e Reformas > Projeto ou reforma"
FORA = "Outros > Chamado de outro setor"

# Nome atual -> nome proposto. O que nao aparece aqui mantem o nome.
DE_PARA = {
    EL + "Iluminação": EL + "Lâmpada, luminária e refletor",
    TOMADAS: EL + "Tomada, circuito e falta de energia",
    ALVENARIA: EP + "Piso, parede, tampa e bancada",
    EP + "Esquadrias, porta, portão e janelas": EP + "Porta, janela, fechadura e vidro",
    EP + "Telhados, calhas, rufos, etc.": GOTEIRA,
    EP + "Infiltração": GOTEIRA,
    EP + "Instalações Especiais (gás, ar comprimido, etc.)": EP + "Gás e ar comprimido",
    HI + "Hidráulica": HI + "Torneira, vaso, bebedouro, vazamento e entupimento",
    HI + "ETA / ETE": HI + "Estação de água ou de esgoto",
    INSTALACAO: FIXAR,
    "Instalação de Acessórios e Mobiliário > Placas de identificação": PLACA,
    REDE: "TI / Dados / Rede > Ponto de rede, cabo, fibra e Wi-Fi",
    ERRO: FORA,
    "Outros > Outros": FORA,
    "Projetos e Reformas > Projeto": PROJETO,
    "Projetos e Reformas > Reforma": PROJETO,
    "Área Externa e Ambiental > Drenagem": "Área Externa e Ambiental > Poda, roçagem, drenagem e área externa",
    "Área Externa e Ambiental > Manutenção área externa / meio ambiente / Poda de árvore / Roçagem":
        "Área Externa e Ambiental > Poda, roçagem, drenagem e área externa",
    MP + "Hidráulica": MP + "Rede de água e esgoto",
    MP + "Esgoto": MP + "Rede de água e esgoto",
}

_P = {
    "fixar": r"quadros? (branco|de aviso|negro|de vidro|mural)|lousa|suportes?|tvs?|televis\w+|dispenser\w*|papeleira\w*|"
             r"saboneteira\w*|sabonete|papel toalha|porta papel|cabide\w*|espelhos?|tela de projecao|prateleiras?|mura(l|is)",
    "tatil": r"tat(il|eis)",
    "camera": r"cameras?",
    "pintura": r"pinturas?",
    "goteira": r"goteiras?|infiltrac\w+|telhados?|calhas?|rufos?",
    "rede": r"pontos? (de )?(rede|logic\w+)|cabeamento|cabo de rede|fibra",
    "outro_setor": r"sigaa|e?mail|senha|gfe|login|computador\w*|impressora\w*",
    "reservatorio": r"reservatorios?|caixa d ?agua",
}
P = {k: re.compile(rf"\b({v})\b") for k, v in _P.items()}


def propor(categoria: str) -> str:
    if categoria.startswith("Projeto >"):
        return PROJETO
    return DE_PARA.get(categoria, categoria)


def pelo_objeto(categoria: str, titulo: str) -> str:
    """Regra do objeto citado no titulo. Preventiva nunca sai de preventiva."""
    t = ac.norm(titulo)
    if categoria.startswith(MP):
        return MP + "Reservatório" if categoria == MP + "Hidráulica" and P["reservatorio"].search(t) else propor(categoria)
    if P["camera"].search(t) and categoria in (REDE, ALVENARIA, TOMADAS, INSTALACAO, "Projetos e Reformas > Reforma"):
        return CAMERA
    if categoria == ALVENARIA:
        for k, destino in (("tatil", PLACA), ("goteira", GOTEIRA), ("pintura", EP + "Pintura"), ("rede", propor(REDE)), ("fixar", FIXAR)):
            if P[k].search(t):
                return destino
    if categoria == TOMADAS and P["rede"].search(t) and "tomada" not in t:
        return propor(REDE)
    if categoria == REDE and P["outro_setor"].search(t):
        return FORA
    return propor(categoria)


def coerente(categoria: str, titulo: str) -> str:
    """Mesma ideia com os nomes atuais, para corrigir so o treino."""
    novo = pelo_objeto(categoria, titulo)
    volta = {FIXAR: INSTALACAO, propor(REDE): REDE, FORA: ERRO, EP + "Pintura": EP + "Pintura"}
    return volta.get(novo, categoria) if novo != propor(categoria) else categoria


def medidas(p, q) -> str:
    return (f"acerto={accuracy_score(p, q):.3f} kappa={cohen_kappa_score(p, q):.3f} "
            f"f1_ponderado={f1_score(p, q, average='weighted', zero_division=0):.3f} "
            f"f1_macro={f1_score(p, q, average='macro', zero_division=0):.3f} categorias={len(set(p))}")


def prever(X, T, ya) -> dict:
    g = No(peso="balanced").treinar(X, ya)
    return {"geral": g.classes_[g.pesos(T).argmax(axis=1)], "mae depois filha": Hierarquia(peso="balanced").treinar(X, ya).prever(T, True)}


def comparar(regs, y, grupos, sementes=(1, 2, 3), jobs: int = 4) -> None:
    y, titulos = np.array(y, dtype=object), [r["titulo"] for r in regs]
    novos = np.array([propor(c) for c in y], dtype=object)
    objeto = np.array([pelo_objeto(c, t) for c, t in zip(y, titulos)], dtype=object)
    quando = np.array([r["abertura"].timestamp() for r in regs])
    campos = ca.CENARIOS["abertura, so titulo e descricao"][0]
    vis = [visao(r, 0) for r in regs]
    print(f"chamados={len(y)} mudam de categoria pela regra do objeto={np.sum(objeto != novos)}")

    def rodada(a, b, alvos):
        V = Vetores(campos)
        X = V.fit_transform([vis[k] for k in a])
        T = V.transform([vis[k] for k in b])
        return {n: prever(X, T, np.asarray(z)[a]) for n, z in alvos.items()}

    alvos = {"atual": y, "nomes novos": novos, "nomes novos e regra do objeto": objeto}
    partes = [ca.sortear(y, grupos, s, True) for s in sementes]
    saidas = Parallel(n_jobs=jobs)(delayed(rodada)(a, b, alvos) for a, b in partes)
    print("\n#### 70/30 sorteado, um sorteio por linha")
    for m in ("geral", "mae depois filha"):
        for (_, b), s in zip(partes, saidas):
            print(f"== {m}")
            print("  atual                          ", medidas(y[b], s["atual"][m]))
            print("  atual lido nos nomes novos     ", medidas(novos[b], [propor(c) for c in s["atual"][m]]))
            print("  nomes novos                    ", medidas(novos[b], s["nomes novos"][m]))
            print("  atual com a regra depois       ", medidas(objeto[b], [pelo_objeto(c, titulos[k]) for c, k in zip(s["atual"][m], b)]))
            print("  nomes novos e regra do objeto  ", medidas(objeto[b], s["nomes novos e regra do objeto"][m]))
    b, s = partes[0][1], saidas[0]["nomes novos e regra do objeto"]["mae depois filha"]
    print("\n== f1 por categoria proposta (nomes novos e regra do objeto, mae depois filha | n teste)")
    for c in sorted(set(objeto[b])):
        print(f"  {c[:75]:<75} {f1_score(objeto[b] == c, s == c, zero_division=0):.3f} | {np.sum(objeto[b] == c)}")

    o = np.argsort(quando, kind="stable")
    n = len(o)
    trocado = np.array([coerente(c, t) for c, t in zip(y, titulos)], dtype=object)
    print(f"\n#### coerencia: corrige so o treino ({np.sum(trocado != y)} chamados no total), gabarito recente intacto")
    for nome, i, j in (("validacao", 0.7, 0.8), ("recentes", 0.8, 1.0)):
        a, b = o[: int(n * i)], o[int(n * i): int(n * j)]
        s = rodada(a, b, {"treino como esta": y, "treino coerente": trocado})
        for k, v in s.items():
            for m in v:
                f = [f1_score(y[b] == c, v[m] == c, zero_division=0) for c in (ALVENARIA, INSTALACAO)]
                print(f"  {nome:<10} {k:<17} {m:<17} {medidas(y[b], v[m])} f1_alvenaria={f[0]:.3f} f1_instalacao={f[1]:.3f}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--credenciais", default=None)
    args = ap.parse_args()
    config = json.loads((planilha.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    sh = planilha.abrir_planilha(planilha.id_planilha(config), args.credenciais)
    hist = planilha.abrir_planilha(os.environ["HISTORICO_SPREADSHEET_ID"], args.credenciais)
    comparar(*ca.montar(sh, hist, config))
    return 0


if __name__ == "__main__":
    sys.exit(main())

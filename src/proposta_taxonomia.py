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
import hashlib
import json
import os
import re
import sys
from collections import Counter

import numpy as np
from joblib import Parallel, delayed
from sklearn.metrics import accuracy_score, cohen_kappa_score, f1_score

import assistente_chamados as ac
import comparar_atraso_assistente as ca
import planilha
from hierarquia_categorias import Hierarquia, No, familia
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


# Segunda proposta (27/12/2026): abre "Piso, parede, tampa e bancada".
HIDRAULICA, LUZ, SPLIT = HI + "Hidráulica", EL + "Iluminação", "Climatização > Ar condicionado split"
PISO = EP + "Piso, parede, bancada e tampa de caixa"
VENTILADOR = "Climatização > Ventilador e exaustor"
ASSENTO = FIXAR.replace(" e prateleira", ", prateleira e assento de vaso")
RENOMEIA = {propor(ALVENARIA): PISO, FIXAR: ASSENTO}
_ELETRICO = r"(?! (de )?(energia|distribuicao|eletric|forca|comando|luz|disjuntor))"
# Vale o objeto citado primeiro no titulo. Os tres primeiros grupos ficam na categoria.
OBJETOS = [(k, d, re.compile(rf"\b({v})\b")) for k, d, v in (
    ("piso", PISO, r"pisos?|ceramic\w+|azulejos?|rodape|granilite|rampas?|escadas?|degraus?|pavimen\w+|calcad\w+|concreto|cimentad\w+"),
    ("parede", PISO, r"paredes?|reboco|alvenaria|divisorias?|rachadur\w+|trinc\w+|fissur\w+|muros?|furos?|pilar\w*|bancadas?|granitos?|marmore|barras?|corrimao\w*|guarda corpo"),
    ("tampa", PISO, r"caixas? de passagem|(tampas?|grelhas?) (de |da |do |das |dos )*(caixas?|ferro|concreto|bueiros?|esgoto|passagem|inspecao)|grelhas?|bueiros?|canaletas?"),
    ("assento", ASSENTO, r"(tampas?|assentos?) (de |da |do |das |dos |para )*(vasos?|sanitari\w+|privada)|assentos?"),
    ("ventilador", VENTILADOR, r"ventilador\w*|exaust\w+|coifas?|capelas?"),
    ("porta", propor(EP + "Esquadrias, porta, portão e janelas"),
     r"portas?|portao|portoes|janelas?|fechaduras?|macanetas?|vidros?|mola|cabines?|box|persianas?|cortinas?|cadeados?|cancela|grades?|cercas?|alambrado"),
    ("vaso", propor(HIDRAULICA), r"vasos?|sanitarios? (quebrad|solt|entup)\w*|privada|pias?|torneiras?|vazamentos?|sifao|ralos?|descarga|chuveiros?|bebedouros?|entup\w+"),
    ("placa", PLACA, r"placas?(?! (de )?(forro|gesso|solar|rede|video))|banners?|identificac\w+|adesiv\w+|sinaliz\w+"),
    ("quadro", ASSENTO, rf"quadros?{_ELETRICO}|fixac\w+|fixar|pendurar|parafusar|ganchos?"),
    ("forro", EP + "Forro", r"forros?|teto|gesso"),
    ("mofo", GOTEIRA, r"mofo|umidade"),
    ("lampada", propor(LUZ), r"lampadas?|luminarias?|refletor\w*|iluminacao"),
    ("tomada", propor(TOMADAS), r"tomadas?|energia|eletric\w+|disjuntor\w*"),
    ("externa", "Área Externa e Ambiental > Poda, roçagem, drenagem e área externa", r"arvores?|grama|jardim|poda|rocagem|estradas?|estacionamento|meliponario"),
    ("outro setor", FORA, r"impressora\w*|computador\w*|telefon\w+|dedetiz\w+"))]


def objeto_citado(titulo: str) -> tuple[str, str | None]:
    t = ac.norm(titulo)
    achados = [(m.start(), i) for i, (_, _, r) in enumerate(OBJETOS) if (m := r.search(t))]
    return OBJETOS[min(achados)[1]][:2] if achados else ("sem objeto", None)


def ler_nova(categoria_proposta: str) -> str:
    return RENOMEIA.get(categoria_proposta, categoria_proposta)


def nova(categoria: str, titulo: str) -> str:
    """Proposta de hoje mais a abertura da categoria civil. Preventiva nunca sai de preventiva."""
    hoje = pelo_objeto(categoria, titulo)
    if categoria.startswith(MP):
        return hoje
    k, destino = objeto_citado(titulo)
    if k == "ventilador" and categoria in (ALVENARIA, TOMADAS, INSTALACAO, SPLIT):
        return VENTILADOR
    if k == "assento" and categoria == HIDRAULICA:
        return ASSENTO
    if hoje == propor(ALVENARIA) and destino:
        return destino
    return ler_nova(hoje)


def aberta(categoria: str, titulo: str) -> str:
    """Diagnostico: a mesma proposta com a categoria civil dividida em grupos."""
    n = nova(categoria, titulo)
    grupo = {"piso": "Piso, rampa, escada e calçada", "parede": "Parede, divisória e bancada", "tampa": "Tampa de caixa e grelha"}
    return EP + grupo.get(objeto_citado(titulo)[0], "Civil sem objeto no título") if n == PISO else n


def metade_olhada(titulo: str) -> bool:
    """A segunda proposta foi escolhida vendo so esta metade; a outra serve de conferencia."""
    return int(hashlib.sha256(("piso2027" + ac.norm(titulo)).encode()).hexdigest(), 16) % 2 == 0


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


def descrever_civil(regs, y, titulos, objeto, segunda) -> None:
    dentro = [i for i in range(len(y)) if objeto[i] == propor(ALVENARIA)]
    print(f"piso e parede na proposta de hoje={len(dentro)} na nova={np.sum(segunda == PISO)} ventilador={np.sum(segunda == VENTILADOR)} "
          f"mudam entre as duas={sum(ler_nova(a) != b for a, b in zip(objeto, segunda))}")
    for nome, texto in (("titulo", lambda i: titulos[i]), ("descricao, quando o titulo nao cita objeto", lambda i: regs[i]["descricao"])):
        k = dentro if nome == "titulo" else [i for i in dentro if objeto_citado(titulos[i])[0] == "sem objeto"]
        print(f"  primeiro objeto no {nome} (n={len(k)}):", ", ".join(f"{a} {b}" for a, b in Counter(objeto_citado(texto(i))[0] for i in k).most_common()))


def comparar_nova(partes, saidas, ler, novos, objeto, segunda, titulos, y, media) -> None:
    """Tudo contra a proposta nova. A metade nao olhada e a que vale como conferencia."""
    olhada = np.array([metade_olhada(t) for t in titulos])
    so_nova = np.array([ler_nova(a) != b for a, b in zip(objeto, segunda)])
    so_hoje = (objeto != novos) & ~so_nova
    civil = np.array([objeto_citado(t)[0] in ("piso", "parede", "tampa") for t in titulos])
    cortes = {"todos": np.ones(len(y), dtype=bool), "nenhuma regra trocou": ~so_nova & ~so_hoje, "a regra de hoje trocou": so_hoje, "so a regra nova trocou": so_nova,
              "ficou em piso e cita objeto civil": (segunda == PISO) & civil, "ficou em piso sem objeto": (segunda == PISO) & ~civil}
    print("  lido na proposta nova: modelo atual | modelo da proposta de hoje | modelo da nova | modelo atual com a regra depois | n medio")
    for grupo, base in (("todos os chamados", olhada | True), ("metade olhada", olhada), ("metade nao olhada", ~olhada)):
        for nome, corte in cortes.items():
            v = []
            for (_, b), s in zip(partes, saidas):
                k = (base & corte)[b]
                if k.any():
                    alvo = segunda[b][k]
                    v.append([accuracy_score(alvo, [ler[m](x) for x in s[m][0][k]]) for m in ler]
                             + [accuracy_score(alvo, [nova(x, titulos[i]) for x, i in zip(s["nomes atuais"][0][k], b[k])]), k.sum()])
            if v:
                print(f"    {grupo:<18} {nome:<34} " + " | ".join(f"{media([x[i] for x in v]):.3f}" for i in range(4)) + f" | {media([x[4] for x in v]):.0f}")


def detalhar(regs, y, grupos, sementes=(1, 2, 3), jobs: int = 3) -> None:
    """70% sorteados para treinar e 30% para testar, atual contra proposta, por mae e por filha."""
    y, titulos = np.array(y, dtype=object), [r["titulo"] for r in regs]
    novos = np.array([propor(c) for c in y], dtype=object)
    objeto = np.array([pelo_objeto(c, t) for c, t in zip(y, titulos)], dtype=object)
    segunda = np.array([nova(c, t) for c, t in zip(y, titulos)], dtype=object)
    alvos = {"nomes atuais": y, "proposta": objeto, "nova": segunda,
             "nova aberta": np.array([aberta(c, t) for c, t in zip(y, titulos)], dtype=object)}
    ler = {"nomes atuais": lambda c: ler_nova(propor(c)), "proposta": ler_nova, "nova": lambda c: c}
    descrever_civil(regs, y, titulos, objeto, segunda)
    partes = [ca.sortear(y, grupos, s, True) for s in sementes]
    cenarios = ("abertura, so titulo e descricao", "chamado encerrado, tudo escrito (teto)")

    def rodada(cenario, a, b):
        campos, treinos, resposta = ca.CENARIOS[cenario]
        V = Vetores(campos)
        X = V.fit_transform([visao(regs[k], d) for d in treinos for k in a])
        T = V.transform([visao(regs[k], resposta) for k in b])
        saida = {}
        for nome, z in alvos.items():
            h = Hierarquia(peso="balanced").treinar(X, np.concatenate([z[a]] * len(treinos)))
            saida[nome] = (h.prever(T, True), h.prever_mae(T), h.prever_filha(T, [familia(c) for c in z[b]]))
        return saida

    tarefas = [(c, i) for c in cenarios for i in range(len(partes))]
    saidas = dict(zip(tarefas, Parallel(n_jobs=jobs)(delayed(rodada)(c, *partes[i]) for c, i in tarefas)))
    a, b = partes[0]
    print(f"chamados={len(y)} treino={len(a)} teste={len(b)} media de {len(sementes)} sorteios, mae depois filha")

    def media(valores):
        return float(np.mean([v for v in valores if v == v] or [np.nan]))

    for c in cenarios:
        print(f"\n#### {c}")
        for nome, z in alvos.items():
            r = [(z[b], *saidas[c, i][nome]) for i, (_, b) in enumerate(partes)]
            maes = [np.array([familia(v) for v in p], dtype=object) for p, *_ in r]
            print(f"  {nome:<13} acerto={media([accuracy_score(p, q) for p, q, _, _ in r]):.3f} kappa={media([cohen_kappa_score(p, q) for p, q, _, _ in r]):.3f} "
                  f"f1_ponderado={media([f1_score(p, q, average='weighted', zero_division=0) for p, q, _, _ in r]):.3f} "
                  f"f1_macro={media([f1_score(p, q, average='macro', zero_division=0) for p, q, _, _ in r]):.3f} "
                  f"mae={media([accuracy_score(m, q) for m, (_, _, q, _) in zip(maes, r)]):.3f} "
                  f"filha_com_mae_certa={media([accuracy_score(p, q) for p, _, _, q in r]):.3f}")
        # Sem os chamados que a regra trocou, ela nao pode favorecer a si mesma.
        for i in (0, 1):
            corte = [(objeto[b] == novos[b]) == (i == 0) for _, b in partes]
            v = [(accuracy_score(objeto[b][k], saidas[c, j]["proposta"][0][k]),
                  accuracy_score(objeto[b][k], [propor(x) for x in saidas[c, j]["nomes atuais"][0][k]]), k.sum())
                 for j, ((_, b), k) in enumerate(zip(partes, corte)) if k.any()]
            if v:
                print(f"  chamados que a regra {'nao trocou' if i == 0 else 'trocou':<10} proposta={media([x[0] for x in v]):.3f} "
                      f"atual lido nos nomes novos={media([x[1] for x in v]):.3f} n~{media([x[2] for x in v]):.0f}")
        comparar_nova(partes, [saidas[c, i] for i in range(len(partes))], ler, novos, objeto, segunda, titulos, y, media)
        for nome, z in alvos.items():
            print(f"\n  == {nome}, por mae (f1 | n medio no teste)")
            for m in sorted({familia(v) for v in z}):
                s = [np.array([familia(v) == m for v in z[b]]) for _, b in partes]
                print(f"    {m[:60]:<60} {media([f1_score(k, saidas[c, i][nome][1] == m, zero_division=0) for i, k in enumerate(s)]):.3f} | {media([k.sum() for k in s]):.0f}")
            print(f"  == {nome}, por filha (f1 | n medio no teste)")
            for f in sorted(set(z)):
                s = [z[b] == f for _, b in partes]
                print(f"    {f[:90]:<90} {media([f1_score(k, saidas[c, i][nome][0] == f, zero_division=0) for i, k in enumerate(s)]):.3f} | {media([k.sum() for k in s]):.0f}")


def avaliar_nomes(regs, y, grupos, sementes=(1, 2, 3), jobs: int = 3) -> None:
    """Cada nome em porcentagem, nos mesmos sorteios de `detalhar`.

    O F1 de antes, para comparar com a proposta, e o do modelo atual lido nos nomes
    novos, com as categorias ja juntas. O de depois usa o gabarito trocado pela regra.
    """
    y, titulos = np.array(y, dtype=object), [r["titulo"] for r in regs]
    juntas = np.array([ler_nova(propor(c)) for c in y], dtype=object)
    segunda = np.array([nova(c, t) for c, t in zip(y, titulos)], dtype=object)
    partes = [ca.sortear(y, grupos, s, True) for s in sementes]
    vis, campos = [visao(r, 0) for r in regs], ca.CENARIOS["abertura, so titulo e descricao"][0]

    def rodada(a, b):
        V = Vetores(campos)
        X = V.fit_transform([vis[k] for k in a])
        T = V.transform([vis[k] for k in b])
        return [Hierarquia(peso="balanced").treinar(X, z[a]).prever(T, True) for z in (y, segunda)]

    saidas = Parallel(n_jobs=jobs)(delayed(rodada)(a, b) for a, b in partes)
    real = np.concatenate([y[b] for _, b in partes])
    lido = np.concatenate([s[0] for s in saidas])

    def f1(alvo, prev, c):
        return float(np.mean([f1_score(a == c, p == c, zero_division=0) for a, p in zip(alvo, prev)]))

    antes = [np.array([ler_nova(propor(c)) for c in s[0]], dtype=object) for s in saidas]
    print(f"NOMES chamados={len(y)} sorteios={len(sementes)} acerto_atual={np.mean(real == lido):.4f}")
    for c in sorted(set(y)):
        k = real == c
        erros = Counter(lido[k & (lido != c)]).most_common(3)
        print("ATUAL " + json.dumps({"nome": c, "n": round(k.sum() / len(partes), 1), "acerto": round(float(np.mean(lido[k] == c)), 4),
                                    "f1": round(f1([y[b] for _, b in partes], [s[0] for s in saidas], c), 4),
                                    "erros": [[d, round(q / k.sum(), 4)] for d, q in erros]}, ensure_ascii=False))
    for c in sorted(set(segunda)):
        print("NOVO " + json.dumps({"nome": c, "n": round(np.mean([np.sum(segunda[b] == c) for _, b in partes]), 1),
                                   "n_juntas": round(np.mean([np.sum(juntas[b] == c) for _, b in partes]), 1),
                                   "f1_juntas": round(f1([juntas[b] for _, b in partes], antes, c), 4) if c in set(juntas) else None,
                                   "f1": round(f1([segunda[b] for _, b in partes], [s[1] for s in saidas], c), 4)}, ensure_ascii=False))


def palavras_citadas(titulo: str) -> set[str]:
    """Grupos de palavras das duas regras presentes no titulo, em qualquer posicao."""
    t = ac.norm(titulo)
    return {k for k, r in P.items() if r.search(t)} | {"obj " + k for k, _, r in OBJETOS if r.search(t)}


def rodadas(regs, y, grupos, sementes=(1, 2, 3), jobs: int = 3) -> None:
    """Registro do ciclo: palavras dentro de cada nome e medida de cada candidata, por rodada."""
    y, titulos = np.array(y, dtype=object), [r["titulo"] for r in regs]
    regras = {"primeira": pelo_objeto, "segunda": nova, "aberta": aberta}
    alvos = {"atual": y, **{n: np.array([f(c, t) for c, t in zip(y, titulos)], dtype=object) for n, f in regras.items()}}
    citadas = [palavras_citadas(t) for t in titulos]
    total = Counter(g for s in citadas for g in s)
    for c in sorted(set(y)):
        k = [i for i in range(len(y)) if y[i] == c]
        g = Counter(x for i in k for x in citadas[i])
        print("PALAVRAS " + json.dumps({"nome": c, "n": len(k), "nenhuma": sum(not citadas[i] for i in k),
                                       "grupos": [[a, q, total[a]] for a, q in g.most_common(9)]}, ensure_ascii=False))
    partes = [ca.sortear(y, grupos, s, True) for s in sementes]
    vis, campos = [visao(r, 0) for r in regs], ca.CENARIOS["abertura, so titulo e descricao"][0]

    def rodada(a, b):
        V = Vetores(campos)
        X = V.fit_transform([vis[k] for k in a])
        T = V.transform([vis[k] for k in b])
        return {n: Hierarquia(peso="balanced").treinar(X, z[a]).prever(T, True) for n, z in alvos.items()}

    saidas = Parallel(n_jobs=jobs)(delayed(rodada)(a, b) for a, b in partes)
    certo_hoje = [s["atual"] == y[b] for (_, b), s in zip(partes, saidas)]
    for n, z in alvos.items():
        print("RODADA " + json.dumps({"rodada": n, "categorias": len(set(z)), "acerto": round(float(np.mean(
            [np.mean(s[n] == z[b]) for (_, b), s in zip(partes, saidas)])), 4)}, ensure_ascii=False))
        for c in sorted(set(z)):
            k = [z[b] == c for _, b in partes]
            soma = sum(int(x.sum()) for x in k)
            if soma:
                print("CANDIDATA " + json.dumps({
                    "rodada": n, "nome": c, "n": round(soma / len(partes), 1),
                    "acerto": round(sum(int((s[n][x] == c).sum()) for x, s in zip(k, saidas)) / soma, 4),
                    "f1": round(float(np.mean([f1_score(x, s[n] == c, zero_division=0) for x, s in zip(k, saidas)])), 4),
                    "acerto_hoje_nos_mesmos": round(sum(int(h[x].sum()) for x, h in zip(k, certo_hoje)) / soma, 4),
                    "vem_de": Counter(y[z == c]).most_common(4)}, ensure_ascii=False))


def categoria_original(atual: dict, snapshot: dict, corte: dict, alterados: set) -> tuple[dict, Counter]:
    """Categoria de antes da correcao. A coluna C ja vem corrigida nos chamados alterados no GLPI."""
    saida, fonte = {}, Counter()
    for i, c in atual.items():
        if snapshot.get(i):
            saida[i], f = snapshot[i], "copia de 04/09/2026"
        elif i in alterados and corte.get(i):
            saida[i], f = corte[i], "corte de 30/10/2026"
        elif i in alterados:
            f = "alterado sem copia anterior, fora"
        else:
            saida[i], f = c, "coluna C, nunca alterado"
        fonte[f] += 1
    return saida, fonte


def ler_originais(sh, config) -> dict:
    def col(aba, chave, valor):
        return {ac.chave(r[chave]): planilha.normalizar_categoria(str(r[valor] or "").strip()) for r in ac.ler_colunas(sh, aba, [chave, valor]) if r[chave]}

    atual = col(config["aba_principal"], "ID Chamado", "CATEGORIA COMPLETA")
    snapshot, corte = col("SNAPSHOT_ETAPA_1", "id_chamado", "categoria_original"), col("CORTE_B_20261030", "id_chamado", "categoria_historica")
    alterados = {ac.chave(r["ID Chamado"]) for r in ac.ler_colunas(sh, "REGISTRO_ALTERACOES_GLPI", ["ID Chamado"]) if r["ID Chamado"]}
    saida, fonte = categoria_original(atual, snapshot, corte, alterados)
    muda = [i for i in atual if snapshot.get(i) and snapshot[i] != atual[i]]
    print("FONTES " + json.dumps({"atual": len(atual), "snapshot": len(snapshot), "alterados": len(alterados), "fonte": fonte,
                                 "C diferente da copia": len(muda), "destes, no registro de alteracoes": sum(i in alterados for i in muda)}, ensure_ascii=False))
    return saida


def medir_correcao(regs, y) -> None:
    """O quanto cada nome foi confirmado por quem corrigiu, e para onde foi o que mudou."""
    y, ref = np.array(y, dtype=object), np.array([r["ref"] for r in regs], dtype=object)
    ano = np.array([r["abertura"].year for r in regs])
    print("CORRECAO " + json.dumps({"n": len(y), "corrigidos": int(np.sum(y != ref)), "por_ano": {
        int(a): [int(np.sum(ano == a)), int(np.sum((ano == a) & (y != ref)))] for a in sorted(set(ano))}}, ensure_ascii=False))
    for c in sorted(set(y) | set(ref)):
        k, v = y == c, ref == c
        print("ORIGINAL " + json.dumps({"nome": c, "original": int(k.sum()), "corrigido": int(v.sum()), "mantidos": int((k & v).sum()),
                                       "foi_para": Counter(ref[k & ~v]).most_common(4), "veio_de": Counter(y[v & ~k]).most_common(4)}, ensure_ascii=False))
    citadas = [palavras_citadas(r["titulo"]) for r in regs]
    faixa = ["ate 2018" if a <= 2018 else "2019 a 2021" if a <= 2021 else "2022 a 2024" if a <= 2024 else "2025 e 2026" for a in ano]
    for g in ("obj ventilador", "camera", "fixar", "obj assento", "obj tomada", "obj lampada", "goteira"):
        for f in sorted(set(faixa)):
            k = [i for i in range(len(y)) if g in citadas[i] and faixa[i] == f and not y[i].startswith(MP)]
            if k:
                print("USO " + json.dumps({"grupo": g, "periodo": f, "n": len(k), "chamados": faixa.count(f), "original": Counter(y[k]).most_common(6),
                                          "corrigido": Counter(ref[k]).most_common(6)}, ensure_ascii=False))


def cruzar_rotulos(regs, y, grupos, sementes=(1, 2, 3), jobs: int = 3) -> None:
    """Treina com a categoria original ou com a corrigida e confere contra as duas."""
    y, ref = np.array(y, dtype=object), np.array([r["ref"] for r in regs], dtype=object)
    partes = [ca.sortear(y, grupos, s, True) for s in sementes]
    vis, campos = [visao(r, 0) for r in regs], ca.CENARIOS["abertura, so titulo e descricao"][0]

    def rodada(a, b):
        V = Vetores(campos)
        X = V.fit_transform([vis[k] for k in a])
        T = V.transform([vis[k] for k in b])
        return {n: Hierarquia(peso="balanced").treinar(X, z[a]).prever(T, True) for n, z in (("original", y), ("corrigida", ref))}

    saidas = Parallel(n_jobs=jobs)(delayed(rodada)(a, b) for a, b in partes)
    for t in ("original", "corrigida"):
        for g, z in (("original", y), ("corrigida", ref)):
            print("CRUZADO " + json.dumps({"treino": t, "gabarito": g, "acerto": round(float(np.mean([np.mean(s[t] == z[b]) for (_, b), s in zip(partes, saidas)])), 4),
                                          "f1_macro": round(float(np.mean([f1_score(z[b], s[t], average="macro", zero_division=0) for (_, b), s in zip(partes, saidas)])), 4)}))
    k = [(y != ref)[b] for _, b in partes]
    print("CORRIGIDOS_NO_TESTE " + json.dumps({"n": round(np.mean([x.sum() for x in k]), 1), **{
        t: {g: round(float(np.mean([np.mean(s[t][x] == z[b][x]) for x, (_, b), s in zip(k, partes, saidas)])), 4) for g, z in (("original", y), ("corrigida", ref))}
        for t in ("original", "corrigida")}}))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--credenciais", default=None)
    ap.add_argument("--detalhe", action="store_true", help="70/30 sorteado, por mae e por filha")
    ap.add_argument("--nomes", action="store_true", help="acerto, destino dos erros e F1 de cada nome")
    ap.add_argument("--rodadas", action="store_true", help="palavras por nome e medida das candidatas de cada rodada")
    ap.add_argument("--original", action="store_true", help="usa a categoria de antes da correcao; sozinho, mede a correcao")
    args = ap.parse_args()
    config = json.loads((planilha.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    sh = planilha.abrir_planilha(planilha.id_planilha(config), args.credenciais)
    hist = planilha.abrir_planilha(os.environ["HISTORICO_SPREADSHEET_ID"], args.credenciais)
    medida = rodadas if args.rodadas else avaliar_nomes if args.nomes else detalhar if args.detalhe else comparar
    if not args.original:
        medida(*ca.montar(sh, hist, config))
        return 0
    original = ler_originais(sh, config)
    regs = [r for r in ca.montar(sh, hist, config, 0)[0] if original.get(r["id"])]
    cont = Counter(original[r["id"]] for r in regs)
    regs = [r for r in regs if cont[original[r["id"]]] >= 5]
    y, grupos = [original[r["id"]] for r in regs], [r["grupo"] for r in regs]
    if args.rodadas or args.nomes or args.detalhe:
        medida(regs, y, grupos)
    else:
        medir_correcao(regs, y)
        cruzar_rotulos(regs, y, grupos)
    return 0


if __name__ == "__main__":
    sys.exit(main())

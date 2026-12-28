#!/usr/bin/env python3
"""Regras de preventiva e corretiva fechadas pelo autor em 27/12/2026 (aba Regras).

Leitura por palavras do titulo e do pedido, sem a solucao. Troca so o tipo, preventiva ou
corretiva, e devolve a categoria nos nomes de hoje. Sem sinal claro o rotulo fica como esta.
E uma aproximacao, nao substitui a leitura de uma pessoa.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import proposta_taxonomia as ps  # noqa: E402
from assistente_chamados import norm  # noqa: E402
from visao_chamado import so_pedido  # noqa: E402

MP = ps.MP
AR_CENTRAL, INFILTRACAO, TELHADO = "Climatização > Ar condicionado central", ps.EP + "Infiltração", ps.EP + "Telhados, calhas, rufos, etc."
INCENDIO = "Sistemas de combate a incêndio (extintores, hidrantes)"
# Corretiva do item de cada preventiva. Vistoria em Instalacoes nao tem item, vale o objeto citado.
ITEM = {"Ar condicionado split": ps.SPLIT, "Ar condicionado central": AR_CENTRAL, "Gerador": ps.EL + "Gerador", "Quadros Elétricos": ps.TOMADAS,
        "Reservatório": ps.HIDRAULICA, "Iluminação": ps.LUZ, "Elevador": "Equipamentos de Transporte > Elevador", INCENDIO: "Segurança contra Incêndio > " + INCENDIO,
        "Telhados, calhas, rufos, etc.": TELHADO, "Esgoto": ps.HIDRAULICA, "Hidráulica": ps.HIDRAULICA, "Nobreak": ps.EL + "Nobreak", "Poços artesianos": ps.HI + "Bomba"}
PREVENTIVA = {c: MP + k for k, c in ITEM.items() if k not in ("Quadros Elétricos", "Reservatório", "Esgoto", "Poços artesianos")}
PREVENTIVA[INFILTRACAO] = MP + "Telhados, calhas, rufos, etc."
VISTORIA = MP + "Vistoria em Instalações"
# Familias fora da regra: nao sao servico de manutencao.
FORA = ("Posto", "Projeto", "Suprimentos", "Outros")

_PER = r"(diari[ao]|seman(al|ais)|quinzena(l|is)|mensa(l|is)|bi ?mestra(l|is)|trimestra(l|is)|quadrimestra(l|is)|semestra(l|is)|anua(l|is)|periodic[ao]s?)"
_ACAO = r"(manut\w*|limpeza|higieniza\w+|inspec\w+|vistoria|tratamento|verificac\w+|teste)"
_R = {
    "viagem": r"relatorio (de |da )?viage\w+",
    "programado": rf"{_PER}\b.{{0,40}}\b{_ACAO}|{_ACAO}\b.{{0,40}}\b{_PER}|manutenc\w+ preventiv\w+|preventiv[ao]s?|inspecao (de )?luminaria\w*|inspecao manutencao",
    "corretiva": r"corretiv[ao]s?|compra|contratacao|aquisicao",
    "sempre": r"(limpeza|lavagem|higienizacao).{0,40}\b(reservatorios?|caixas? d ?agua|cisternas?)|recargas?.{0,25}extintor\w*|extintor\w*.{0,25}recargas?",
    "defeito": r"vaza\w*|entup\w*|desentup\w*|desobstru\w*|quebrad\w*|queimad\w*|nao (esta |estao )?(liga|funciona|acend|ascend|aciona|gela|refriger)\w*|sem (acend\w+|funcionar)|parou|defeit\w*|goteir\w*|infiltra\w*"
               r"|repar(o|os|ar)|danific\w*|sem energia|trocas?|trocar|substitui\w*|desarm\w*|ruidos?|solt[ao]s?|alagament\w*|problemas?|consert\w*|transbord\w*|retorno de esgoto|avari\w*"
               r"|ajust\w*|instalac(ao|oes) de|instalar|aquisicao|compra|retirad\w*|corretiv[ao]s?",
    "limpeza": r"limpeza|limpar|higieniza\w*|lavagem|esgotamento d[ae] fossa",
    "alvo": r"calhas?|telhados?|coberturas?|lajes?|ar(es)? condicionad\w+|splits?|gordura|fossas?|quadros?|bombas?|bebedouros?|filtros?|clarab\w+|aparelhos?|evaporador\w*",
    "olhar": r"vistorias?|inspec\w+|revis(ao|oes|ar)|verificac(ao|oes)|testes?",
    "conjunto": r"tod[ao]s (os|as)|geral|banheiros|mictorios|bebedouros|telhados|coberturas|quadros|luminarias|aparelhos|ar(es)? condicionados|extint\w+|bombas|sanitarios|nobreaks|reservatorios|instalacoes",
    "todos": r"tod[ao]s (os|as)",
    # Defeito contado como fato, e nao lista do que olhar ou "caso seja necessario".
    "relatado": r"identific\w+|constat\w+|perceb\w+|percem\w+|apresent\w+|ocorr\w+|problemas?|nao esta(o)?|esta(o)? (com|sem|vaza\w+|quebrad\w+|entup\w+|solt\w+)",
    "predio": r"cuni\w*|campus|predios?|predial|edificac\w+|instalac(ao|oes)|esquadrias|nucleo|pavilh\w+|bloco",
    "parte": r"salas?|copa|redes?|portas?|materia(l|is)|coleta",
}
R = {k: re.compile(rf"\b(?:{v})(?!\w)") for k, v in _R.items()}
_OBJETO = {"piso": ps.ALVENARIA, "parede": ps.ALVENARIA, "tampa": ps.ALVENARIA, "assento": ps.HIDRAULICA, "ventilador": ps.SPLIT, "porta": ps.EP + "Esquadrias, porta, portão e janelas",
           "vaso": ps.HIDRAULICA, "placa": "Instalação de Acessórios e Mobiliário > Placas de identificação", "quadro": ps.INSTALACAO, "forro": ps.EP + "Forro", "mofo": INFILTRACAO,
           "lampada": ps.LUZ, "tomada": ps.TOMADAS, "externa": "Área Externa e Ambiental > Manutenção área externa / meio ambiente / Poda de árvore / Roçagem",
           "ar condicionado": ps.SPLIT, "pintura": ps.EP + "Pintura", "rede": ps.REDE, "bomba": ps.HI + "Bomba", "subestação": ps.EL + "Subestação", "luminária": ps.LUZ, "telhado": TELHADO,
           "suporte": ps.INSTALACAO, "infiltração": INFILTRACAO, "gerador": ps.EL + "Gerador", "elevador": "Equipamentos de Transporte > Elevador",
           "incêndio": "Segurança contra Incêndio > " + INCENDIO, "reservatório": ps.HIDRAULICA}
_MAIS = [("infiltração", None, re.compile(r"\b(infiltrac\w+|goteiras?)\b")), ("gerador", None, re.compile(r"\bgerador\w*\b")), ("elevador", None, re.compile(r"\belevador\w*\b")),
         ("incêndio", None, re.compile(r"\b(hidrantes?|incendio|extint\w+)\b")), ("reservatório", None, re.compile(r"\b(reservatorios?|caixas? d ?agua)\b"))]


def _no_texto(texto: str) -> str | None:
    """Categoria corretiva do objeto citado primeiro, nos nomes de hoje."""
    from cenario_projeto import regras
    L = _MAIS + regras(ps)
    achados = [(m.start(), i) for i, (_, _, r) in enumerate(L) if (m := r.search(texto))]
    return _OBJETO.get(L[min(achados)[1]][0]) if achados else None


def tipo(titulo: str, descricao: str) -> tuple[str | None, str]:
    """('preventiva', 'corretiva', 'vistoria' ou None, regra que decidiu). A ordem importa."""
    t, d = norm(titulo), norm(so_pedido(descricao))
    if R["viagem"].search(t):
        return "corretiva", "relatorio de viagem"
    if R["programado"].search(t) and not R["corretiva"].search(t):
        return "preventiva", "programado"
    if R["sempre"].search(t) and not R["defeito"].search(t):
        return "preventiva", "reservatorio ou extintor"
    if R["defeito"].search(t):
        return "corretiva", "defeito"
    if R["programado"].search(d) and not R["corretiva"].search(d):
        return "preventiva", "so no texto"
    olhar = R["olhar"].search(t) and not re.search(r"\bmateria(l|is)\b", t)
    if olhar and R["predio"].search(t) and re.search(r"\bvistorias?\b|\binspec", t) and not R["parte"].search(t) and _no_texto(t) is None:
        return "vistoria", "predio inteiro"
    conjunto = olhar and (R["conjunto"].search(t) or R["todos"].search(d))
    if conjunto and not R["relatado"].search(d):
        return "preventiva", "revisao de conjunto"
    if R["defeito"].search(d):
        return "corretiva", "defeito"
    if R["limpeza"].search(t) and R["alvo"].search(t):
        return "corretiva", "limpeza avulsa"
    if olhar:
        return "corretiva", "revisao de um item"
    return None, "sem sinal"


def aplicar(categoria: str, titulo: str, descricao: str) -> tuple[str, str]:
    """(categoria nos nomes de hoje, regra). A regra vem vazia quando nada muda."""
    qual, regra = tipo(titulo, descricao)
    if categoria == ps.ERRO and regra == "programado":  # o autor leu os tres casos e disse que foi engano
        nova = PREVENTIVA.get(_no_texto(norm(titulo)))
        return (nova, regra) if nova else (categoria, "")
    if categoria.startswith(FORA) or (categoria == VISTORIA and regra == "revisao de um item"):
        return categoria, ""  # vistoria de um tipo de equipamento na unidade toda continua vistoria
    era = categoria.startswith(MP)
    if qual == "corretiva" and era:
        nova = ITEM.get(categoria[len(MP):]) or _no_texto(norm(titulo)) or _no_texto(norm(so_pedido(descricao)))
    elif qual == "preventiva" and not era and regra != "so no texto":
        t = f"{norm(titulo)} {norm(so_pedido(descricao))}"
        if categoria == ps.HIDRAULICA and re.search(r"reservatorio|caixas? d ?agua|cisterna", t):
            nova = MP + "Reservatório"
        elif categoria == ps.TOMADAS:
            nova = MP + "Quadros Elétricos" if re.search(r"\bquadros?\b", t) else None
        else:
            nova = PREVENTIVA.get(categoria)
    elif qual == "vistoria" and not era:
        nova = VISTORIA
    else:
        return categoria, ""
    return (nova, regra) if nova else (categoria, "sem destino")

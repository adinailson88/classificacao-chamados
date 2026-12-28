#!/usr/bin/env python3
"""Regras fechadas pelo autor (aba Regras da planilha restrita) escritas como codigo.

Escritas a partir do texto da aba e ajustadas so com os 70% de chamados mais antigos.
Tres tipos: `grupo` diz se e preventiva ou nao e so limita as opcoes do motor; `item` da a
categoria; `encerrado` le a resposta da equipe e so existe depois que o chamado fecha.
Regra que depende de alcance ou de quem atendeu (vistoria, movel, dois servicos) fica com o motor.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from assistente_chamados import norm  # noqa: E402

PREVENTIVA = "Manutenção Preventiva"
_r = lambda p: re.compile(rf"\b(?:{p})\b")  # noqa: E731

PERIODO = _r(r"diari[ao]s?|seman(?:al|ais)|quinzena(?:l|is)|mensa(?:l|is)|bimestra(?:l|is)|trimestra(?:l|is)|semestra(?:l|is)|anua(?:l|is)|preventivas?")
DEFEITO = _r(r"queimad[ao]s?|quebrad[ao]s?|quebrou|vaza(?:ndo|mentos?)|entupi(?:d[ao]s?|mentos?)|consert(?:o|ar|os)|troca(?:r|s)?|substitui(?:r|cao)|instala(?:r|cao)|defeitos?|"
             r"nao (?:funciona|liga|esta funcionando|gela)|parou|solt[ao]s?|danificad[ao]s?|goteiras?|infiltrac(?:ao|oes)|corretivas?")
RESERVATORIO = re.compile(r"\b(?:limpeza|lavagem|higienizacao)\b.*\b(?:reservatorios?|caixas? d ?agua|caixas? de agua|cisternas?)\b")
RECARGA = re.compile(r"\brecargas?\b.*\bextintor(?:es)?\b")

# Quando a palavra so diz o lugar ou o predio, o servico e outro.
_LUGAR = r"almoxarifado|sala|container|cobertura|reforma|rocagem|portas?|portao|acesso|casa de bombas|suportes?|cadastramento|limpeza e manutencao"

# (nome, padrao que pede, padrao que impede, trecho que identifica a categoria final)
ITENS = [
    ("lâmpada com tomada", re.compile(r"(?=.*\b(?:lampadas?|luminarias?)\b)(?=.*\btomadas?\b)"), None, "Elétrica > Instalações elétricas"),
    ("interruptor", _r(r"interruptor(?:es)?"), _r(r"tomadas?|disjuntor(?:es)?|ventilador(?:es)?|ar condicionado"), "Elétrica > Iluminação"),
    ("fechadura", _r(r"fechaduras?"), _r(r"tomadas?|lampadas?"), "Estrutura Predial > Esquadrias"),
    ("persiana", _r(r"persianas?|cortinas?"), _r(r"cortinas? de ar"), "Estrutura Predial > Esquadrias"),
    ("película", _r(r"peliculas?|insul ?films?"), None, "Estrutura Predial > Esquadrias"),
    ("banner", _r(r"banners?"), None, "Acessórios, Mobiliário e Sinalização > Acessórios"),
    ("cerca", _r(r"cercas?|cercamento"), _r(r"cerca de|acerca"), "Área Externa e Ambiental > Área externa"),
    ("praga", _r(r"cupi(?:m|ns)|cupinicida|marimbondos?|abelhas?|vespas?|formigas?|veneno"), _r(r"dedetizacao|desratizacao"), "Área Externa e Ambiental > Área externa"),
    ("água tratada", _r(r"cloro|reagentes?|potabilidade|dosador(?:es|a)?|eta|ete|estac(?:ao|oes) de tratamento"), _r(_LUGAR), "Hidrossanitária > ETA"),
    ("bomba", _r(r"bombas?|motobombas?"), _r(r"bombas? de combustivel|conexoes|tubulac(?:ao|oes)|" + _LUGAR), "Hidrossanitária > Bomba"),
    ("incêndio", _r(r"extintor(?:es)?|hidrantes?|alarmes? de incendio"), None, "Segurança contra Incêndio > Sistemas"),
    ("ar central", _r(r"ar central|ar condicionado central|fan ?coils?|chillers?|agua gelada"), None, "Climatização > Ar condicionado central"),
    ("subestação", _r(r"subestac(?:ao|oes)|muflas?|chaves? fusive(?:l|is)|media tensao"), _r(_LUGAR), "Elétrica > Subestação"),
    ("gás", _r(r"ar comprimido|redes? de gas|central de gas|gas glp|gas de cozinha|tubulacao de gas"), None, "Estrutura Predial > Instalações especiais"),
    ("cabo de vídeo", _r(r"hdmi"), _r(r"projetor(?:es)?|data ?show|suportes?"), "TI / Dados / Rede > Rede de dados"),
    ("goteira do ar", re.compile(r"(?=.*\b(?:goteiras?|goteja\w*|pinga\w*|vaza\w*)\b)(?=.*\b(?:ar condicionado|ar condicionados|split)\b)"), None, "Climatização > Climatização de ambientes"),
    ("goteira", _r(r"goteiras?|telhados?|telhas?|calhas?"), _r(r"luminarias?|lampadas?|tomadas?|calhas? (?:de luz|de piso|do piso|d[ao] )|contratacao"), "Estrutura Predial > Cobertura"),
]
FORA = "Outros > Chamado de outro setor"
_FORA = re.compile(r"enviado para o setor errado|enviar chamado para a (?:protic|sti)|solicitacoes de equipamento devem ser direcionadas ao setor de patrimonio|"
                   r"nao (?:faz parte|esta) (?:do|no) (?:nosso )?escopo|nao corresponder ao escopo")
_FEITO = re.compile(r"(?:servico|solicitacao) (?:foi )?(?:executad|realizad|concluid)[ao]|serv\w* executado")


def grupo(titulo: str) -> tuple[str, bool] | None:
    """(regra, e preventiva) ou None quando o titulo nao diz."""
    t = norm(titulo)
    if RESERVATORIO.search(t) and not DEFEITO.search(t):
        return "reservatório", True
    if RECARGA.search(t):
        return "recarga de extintor", True
    if PERIODO.search(t):
        return None if DEFEITO.search(t) else ("programado", True)
    return ("defeito, troca ou instalação", False) if DEFEITO.search(t) else None


def item(titulo: str) -> tuple[str, str] | None:
    """(regra, comeco da categoria). Chamado programado fica com a preventiva do equipamento."""
    t, g = norm(titulo), grupo(titulo)
    if g and g[1] or PERIODO.search(t):
        return None
    for nome, pede, impede, destino in ITENS:
        if pede.search(t) and not (impede and impede.search(t)):
            return nome, destino
    return None


def encerrado(resposta: str) -> tuple[str, str] | None:
    """Pedido devolvido a outro setor, sem que a equipe tenha feito o servico."""
    t = norm(resposta)
    return ("mandado a outro setor", FORA) if _FORA.search(t) and not _FEITO.search(t) else None

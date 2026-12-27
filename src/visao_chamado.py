#!/usr/bin/env python3
"""O que ja estava escrito no chamado em um dado momento depois da abertura.

`HISTÓRICO GLPI` traz cada mensagem com data e hora. Cortar por esse carimbo
permite treinar e medir com o texto que existiria se a classificacao esperasse
um dia, sem usar nada escrito depois.
"""

from __future__ import annotations

import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

from scipy.sparse import hstack
from sklearn.feature_extraction.text import TfidfVectorizer

sys.path.insert(0, str(Path(__file__).resolve().parent))
from assistente_chamados import norm, vetorizador  # noqa: E402

MENSAGEM = re.compile(r"^\[(\d{2}/\d{2}/\d{4} \d{2}:\d{2})\] ([^\n(:]+)(?: \([^)\n]*\))?:", re.M)
# A descricao exportada do GLPI termina com a solucao, escrita depois do atendimento.
SOLUCAO = re.compile(r"\s*hist[óo]rico\s*/\s*solu[çc][ãa]o\b.*", re.I | re.S)
BLOCOS = ("texto", "historico", "ordem", "lugar")


def mensagens(historico: str) -> list[tuple[datetime, str]]:
    """[(quando, texto)] sem o nome de usuario de quem escreveu."""
    t = str(historico or "")
    marcas = list(MENSAGEM.finditer(t))
    fins = [m.start() for m in marcas[1:]] + [len(t)]
    return [(datetime.strptime(m.group(1), "%d/%m/%Y %H:%M"), t[m.end():f].strip()) for m, f in zip(marcas, fins)]


def so_pedido(descricao) -> str:
    """Descricao sem o trecho da solucao, que nao existe quando o chamado abre."""
    return SOLUCAO.sub("", str(descricao or ""))


def historico_ate(historico: str, limite: datetime | None) -> str:
    return norm(" ".join(x for q, x in mensagens(historico) if limite is None or q <= limite))


def visao(r: dict, dias: float | None) -> dict[str, str]:
    """Campos do chamado `dias` depois da abertura; None devolve tudo.

    r: titulo, descricao, historico, titulo_osm, descricao_osm, local, abertura e
    ordem (data da ultima ordem ou None, quando nao se sabe).
    """
    limite = None if dias is None else r["abertura"] + timedelta(days=dias)
    # A ordem so tem data, sem hora: vale o fim do dia limite.
    tem_ordem = limite is None or (r["ordem"] is not None and dias > 0 and r["ordem"].date() <= limite.date())
    titulo = norm(r["titulo"])
    descricao = r["descricao"] if limite is None else so_pedido(r["descricao"])
    return {
        "texto": f"{titulo} {titulo} {norm(descricao)}",
        "historico": "" if dias == 0 else historico_ate(r["historico"], limite),
        "ordem": norm(f"{r['titulo_osm']} {r['descricao_osm']}") if tem_ordem else "",
        "lugar": " ".join("l_" + norm(p).replace(" ", "_") for p in str(r["local"] or "").split(">") if norm(p)),
    }


class Vetores:
    """Um vocabulario por campo, para a mesma palavra pesar diferente em cada um."""

    def __init__(self, campos=BLOCOS, peso_extra: float = 0.7):
        self.campos, self.peso = tuple(campos), peso_extra

    def _novo(self, campo):
        if campo == "texto":
            return vetorizador()
        if campo == "lugar":
            return TfidfVectorizer(token_pattern=r"\S+", min_df=3)
        return TfidfVectorizer(ngram_range=(1, 2), min_df=3, sublinear_tf=True, max_features=60_000)

    def fit_transform(self, visoes: list[dict[str, str]]):
        self.vets, partes = {}, []
        for c in self.campos:
            v = self._novo(c)
            try:
                partes.append(v.fit_transform([x[c] for x in visoes]) * (1.0 if c == "texto" else self.peso))
            except ValueError:  # campo vazio em todo o treino
                continue
            self.vets[c] = v
        return hstack(partes).tocsr()

    def transform(self, visoes: list[dict[str, str]]):
        return hstack([v.transform([x[c] for x in visoes]) * (1.0 if c == "texto" else self.peso) for c, v in self.vets.items()]).tocsr()

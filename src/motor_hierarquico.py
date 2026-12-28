#!/usr/bin/env python3
"""Motor hierarquico: escolhe a mae, depois a filha, com as regras fechadas pelo autor.

Le so o que existe quando o chamado abre (titulo e descricao, sem a solucao). A regra so vale
quando acertou no treino. A confianca devolvida e calibrada na parte mais nova do treino, para
que 95% signifique perto de 95% de acerto. Roda local, sem rede neural e sem API externa.
"""

from __future__ import annotations

import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from sklearn.isotonic import IsotonicRegression

sys.path.insert(0, str(Path(__file__).resolve().parent))
import regras_chamado as rc  # noqa: E402
from assistente_chamados import norm  # noqa: E402
from hierarquia_categorias import Hierarquia  # noqa: E402
from tipo_manutencao import familia  # noqa: E402
from visao_chamado import Vetores, so_pedido  # noqa: E402

NOME = "SVC_Hierarquico"
EXECUTOR, EXECUTOR_BAIXA = "HIERARQUICO", "HIERARQUICO_BAIXA_CONF"
CAMPOS = ("texto",)
MIN_EXEMPLOS = 5  # categoria com menos exemplos nao vira resposta
MIN_REGRA, PRECISAO_REGRA = 5, 0.90
PARTE_CALIBRACAO = 0.15
TETO = 0.995


def nome_executor(conf: float, alta: float = 0.95) -> str:
    return EXECUTOR if conf >= alta else EXECUTOR_BAIXA


def ler(reg: dict) -> dict:
    titulo = norm(reg["titulo"])
    return {"texto": f"{titulo} {titulo} {norm(so_pedido(reg['descricao']))}",
            "grupo": rc.grupo(reg["titulo"]), "item": rc.item(reg["titulo"])}


def precisao(R: list[dict], z) -> dict:
    """{regra: acerto no treino}, so das que dispararam o bastante e acertaram o bastante."""
    v = defaultdict(list)
    for r, c in zip(R, z):
        if r["grupo"]:
            v["grupo", r["grupo"][0]].append((familia(c) == rc.PREVENTIVA) == r["grupo"][1])
        if r["item"]:
            v["item", r["item"][0]].append(c.startswith(r["item"][1]))
    return {k: float(np.mean(c)) for k, c in v.items() if len(c) >= MIN_REGRA and np.mean(c) >= PRECISAO_REGRA}


class MotorHierarquico:
    def __init__(self, com_regras: bool = True):
        self.com_regras = com_regras

    def _ajustar(self, R, z) -> None:
        self.vetores = Vetores(CAMPOS)
        self.modelo = Hierarquia(peso="balanced").treinar(self.vetores.fit_transform(R), z)
        self.regras = precisao(R, z) if self.com_regras else {}

    def fit(self, registros: list[dict], categorias) -> "MotorHierarquico":
        """`registros` do mais antigo para o mais novo, com titulo e descricao."""
        cont = Counter(categorias)
        fica = [i for i, c in enumerate(categorias) if cont[c] >= MIN_EXEMPLOS]
        R, z = [ler(registros[i]) for i in fica], np.array([categorias[i] for i in fica], dtype=object)
        corte = int(len(R) * (1 - PARTE_CALIBRACAO))
        self._ajustar(R[:corte], z[:corte])
        p, c = self._responder(R[corte:])
        self.calibrador = IsotonicRegression(y_min=0.0, y_max=TETO, out_of_bounds="clip").fit(c, (p == z[corte:]).astype(float))
        self._ajustar(R, z)
        return self

    def predict_score(self, registros: list[dict]) -> tuple[np.ndarray, np.ndarray]:
        p, c = self._responder([ler(r) for r in registros])
        return p, self.calibrador.predict(c)

    def _responder(self, R) -> tuple[np.ndarray, np.ndarray]:
        m, X = self.modelo, self.vetores.transform(R)
        solto, classes = m.pesos(X, False), m.classes_
        prev = np.array([familia(c) == rc.PREVENTIVA for c in classes])
        livre, fixa = np.ones(solto.shape, dtype=bool), {}
        for k, r in enumerate(R):
            g, it = r["grupo"], r["item"]
            if g and ("grupo", g[0]) in self.regras and (prev == g[1]).any():
                livre[k] = prev == g[1]
            if it and ("item", it[0]) in self.regras:
                onde = np.flatnonzero([c.startswith(it[1]) for c in classes])
                if len(onde):
                    fixa[k] = onde[solto[k, onde].argmax()], self.regras["item", it[0]]
        P = np.where(livre, solto, 0.0) + 1e-12 * livre
        P = P / P.sum(axis=1, keepdims=True)
        # A filha sai da mae escolhida entre as que a regra deixa.
        maes_ok = np.stack([livre[:, m.mae_da_classe == c].any(axis=1) for c in m.mae.classes_], axis=1)
        mae = m.mae.classes_[np.where(maes_ok, m.mae.pesos(X), -1.0).argmax(axis=1)]
        quem = np.where(livre & (m.mae_da_classe[None, :] == mae[:, None]), P, -1.0).argmax(axis=1)
        conf = P[np.arange(len(P)), quem]
        for k, (j, c) in fixa.items():
            conf[k] = c if quem[k] != j else max(c, conf[k])
            quem[k] = j
        return classes[quem].astype(object), conf

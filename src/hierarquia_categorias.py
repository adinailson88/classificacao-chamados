#!/usr/bin/env python3
"""Classificador que segue a taxonomia do GLPI: primeiro a mae, depois a filha.

A mae e o trecho antes do primeiro '>' (`tipo_manutencao.familia`). Um modelo
escolhe a mae; dentro de cada mae, outro modelo, treinado so com os chamados
dela, escolhe a filha. 'Manutenção Preventiva' e uma das maes, entao um chamado
preventivo nunca recebe categoria corretiva, nem o contrario.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from sklearn.svm import LinearSVC

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tipo_manutencao import familia  # noqa: E402

ESCALA = 3.0


class No:
    """LinearSVC com pesos relativos por classe; aceita no com uma classe so."""

    def __init__(self, C: float = 0.5, peso=None):
        self.C, self.peso = C, peso

    def treinar(self, X, y, importancia=None) -> "No":
        self.classes_ = np.unique(np.asarray(y, dtype=object).astype(str))
        self.modelo = None
        if len(self.classes_) > 1:
            self.modelo = LinearSVC(C=self.C, class_weight=self.peso).fit(X, np.asarray(y, dtype=str), sample_weight=importancia)
        return self

    def pesos(self, X) -> np.ndarray:
        if self.modelo is None:
            return np.ones((X.shape[0], 1))
        D = self.modelo.decision_function(X)
        if D.ndim == 1:
            D = np.c_[-D, D]
        E = np.exp(ESCALA * (D - D.max(axis=1, keepdims=True)))
        return E / E.sum(axis=1, keepdims=True)


class Hierarquia:
    """`rigida`: a filha so sai da mae escolhida. Sem ela, vence o maior mae x filha."""

    def __init__(self, C: float = 0.5, peso=None, rigida: bool = True):
        self.C, self.peso, self.rigida = C, peso, rigida

    def treinar(self, X, y, importancia=None) -> "Hierarquia":
        w = np.ones(X.shape[0]) if importancia is None else np.asarray(importancia)
        y = np.asarray(y, dtype=object).astype(str)
        maes = np.array([familia(c) for c in y])
        self.mae = No(self.C, self.peso).treinar(X, maes, w)
        self.filhas = {m: No(self.C, self.peso).treinar(X[maes == m], y[maes == m], w[maes == m]) for m in self.mae.classes_}
        self.classes_ = np.concatenate([self.filhas[m].classes_ for m in self.mae.classes_])
        self.mae_da_classe = np.concatenate([[m] * len(self.filhas[m].classes_) for m in self.mae.classes_])
        return self

    def pesos(self, X, rigida: bool | None = None) -> np.ndarray:
        """Uma coluna por categoria completa; cada linha soma 1."""
        M = self.mae.pesos(X)
        P = np.hstack([M[:, [i]] * self.filhas[m].pesos(X) for i, m in enumerate(self.mae.classes_)])
        if self.rigida if rigida is None else rigida:
            # Soma 1 a toda a mae escolhida: as filhas dela vem sempre na frente.
            P = P + (self.mae_da_classe[None, :] == self.mae.classes_[M.argmax(axis=1)][:, None])
        return P / P.sum(axis=1, keepdims=True)

    def prever(self, X, rigida: bool | None = None) -> np.ndarray:
        return self.classes_[self.pesos(X, rigida).argmax(axis=1)]

    def prever_mae(self, X) -> np.ndarray:
        return self.mae.classes_[self.mae.pesos(X).argmax(axis=1)]

    def prever_filha(self, X, maes) -> np.ndarray:
        """Filha com a mae ja conhecida, para medir cada mae separadamente."""
        saida = np.empty(X.shape[0], dtype=object)
        for m in np.unique(np.asarray(maes, dtype=str)):
            linhas = np.flatnonzero(np.asarray(maes, dtype=str) == m)
            if m in self.filhas:
                no = self.filhas[m]
                saida[linhas] = no.classes_[no.pesos(X[linhas]).argmax(axis=1)]
            else:
                saida[linhas] = ""
        return saida

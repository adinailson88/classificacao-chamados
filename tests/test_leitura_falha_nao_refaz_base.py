#!/usr/bin/env python3
"""Falha de leitura nao pode virar "nada foi classificado".

Entre outubro e dezembro de 2026, erros 429 na leitura da coluna de ids eram
engolidos e a base inteira era refeita e acrescentada a CLASSIF__<modelo>.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

import gspread

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import classificacao_multimodelo as cm  # noqa: E402
import planilha as pl  # noqa: E402
import reclassificacao_multimodelo as rm  # noqa: E402


class _Resposta:
    text = "quota"

    def __init__(self, codigo):
        self._codigo = codigo

    def json(self):
        return {"error": {"code": self._codigo, "message": "Quota exceeded",
                          "status": "RESOURCE_EXHAUSTED"}}


def _erro(codigo=429):
    return gspread.exceptions.APIError(_Resposta(codigo))


class _Ws:
    def __init__(self, efeitos):
        self._efeitos = list(efeitos)

    def get_values(self, *_a, **_k):
        e = self._efeitos.pop(0) if len(self._efeitos) > 1 else self._efeitos[0]
        if isinstance(e, Exception):
            raise e
        return e


class _Sh:
    def __init__(self, ws=None, erro=None):
        self._ws, self._erro = ws, erro

    def worksheet(self, _nome):
        if self._erro:
            raise self._erro
        return self._ws


LEITORES = (cm.ids_ja_classificados, rm.ids_ja_reclass)


@mock.patch.object(pl.time, "sleep", lambda *_a: None)
class TestFalhaDeLeitura(unittest.TestCase):
    def test_429_persistente_na_leitura_sobe(self):
        for ler in LEITORES:
            with self.subTest(ler.__name__), self.assertRaises(gspread.exceptions.APIError):
                ler(_Sh(_Ws([_erro()])), "X")

    def test_429_persistente_ao_abrir_a_aba_sobe(self):
        for ler in LEITORES:
            with self.subTest(ler.__name__), self.assertRaises(gspread.exceptions.APIError):
                ler(_Sh(erro=_erro()), "X")

    def test_erro_de_rede_sobe(self):
        for ler in LEITORES:
            with self.subTest(ler.__name__), self.assertRaises(ConnectionError):
                ler(_Sh(_Ws([ConnectionError("caiu")])), "X")

    def test_429_passageiro_e_repetido(self):
        for ler in LEITORES:
            with self.subTest(ler.__name__):
                sh = _Sh(_Ws([_erro(), [["cab"], ["1693"]]]))
                self.assertEqual(ler(sh, "X"), {"1693"})

    def test_aba_ausente_devolve_vazio(self):
        for ler in LEITORES:
            with self.subTest(ler.__name__):
                self.assertEqual(ler(_Sh(erro=gspread.WorksheetNotFound("X")), "X"), set())

    def test_modelo_nao_grava_quando_a_leitura_falha(self):
        config = {"multimodelo": {"aba_classificacao": "CLASSIF__{modelo}"}}
        elegiveis = [{"linha": 2, "id": "1693"}]
        with mock.patch.object(pl, "append_aba") as grava, \
                self.assertRaises(gspread.exceptions.APIError):
            cm.classificar_modelo(_Sh(_Ws([_erro()])), config, "sgd", elegiveis, 0,
                                  ([], []), mock.Mock(aplicar=True))
        grava.assert_not_called()


if __name__ == "__main__":
    unittest.main()

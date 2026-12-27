#!/usr/bin/env python3
"""Rotina de arquivo: nenhuma linha sai sem copia identica e nenhum leitor muda."""

from __future__ import annotations

import json
import random
import sys
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts" / "migracoes"))
sys.path.insert(0, str(RAIZ / "src"))

import arquivar_rodadas as ar  # noqa: E402
import auditar_alinhamento_id as aud  # noqa: E402

CAB = ["run_id", "linha_planilha", "id_chamado", "v"]


class FakeWs:
    """Grade em memoria que aplica os pedidos do batchUpdate usados aqui."""

    def __init__(self, titulo, valores, id_=1, linhas=None):
        self.title, self.id = titulo, id_
        self.col_count = max(len(r) for r in valores)
        self.row_count = linhas or len(valores)
        self.v = [list(r) for r in valores] + [[] for _ in range(self.row_count - len(valores))]

    def get_values(self, faixa, value_render_option=None):  # noqa: ARG002
        a, b = faixa.split(":")
        bloco = [ar.aparar(r) for r in self.v[int(a[1:]) - 1:int(b.lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ"))]]
        while bloco and not bloco[-1]:
            bloco.pop()
        return bloco


class FakeSh:
    def __init__(self, abas):
        self.abas = {w.title: w for w in abas}

    def worksheets(self):
        return list(self.abas.values())

    def get_worksheet_by_id(self, i):
        return next(w for w in self.abas.values() if w.id == i)

    def batch_update(self, corpo):
        for p in corpo["requests"]:
            if "deleteSheet" in p:
                alvo = self.get_worksheet_by_id(p["deleteSheet"]["sheetId"])
                del self.abas[alvo.title]
            elif "deleteDimension" in p:
                f = p["deleteDimension"]["range"]
                w = self.get_worksheet_by_id(f["sheetId"])
                del w.v[f["startIndex"]:f["endIndex"]]
                w.row_count = len(w.v)
            else:
                f = p["updateCells"]["range"]
                w = self.get_worksheet_by_id(f["sheetId"])
                for i in range(f["startRowIndex"], f["endRowIndex"]):
                    w.v[i] = []


def ultima(valores, col):
    return {ar._chave(r[col]): r for r in valores[1:]}


class TestRegraUltima(unittest.TestCase):
    def test_leitores_por_id_e_por_linha_recebem_o_mesmo(self):
        rnd = random.Random(1)
        valores = [CAB] + [[f"r{n}", float(rnd.randint(2, 60)), rnd.randint(1, 80), n]
                           for n in range(500)]
        fora = set(ar.linhas_a_apagar(valores, 2, 1, len(valores)))
        restam = [r for i, r in enumerate(valores) if i not in fora]
        self.assertGreater(len(fora), 200)
        for col in (1, 2):
            self.assertEqual(ultima(restam, col), ultima(valores, col))

        class Sh:
            def __init__(self, v):
                self.v = v

            def worksheet(self, _n):
                return self

            def get_values(self, *_a, **_k):
                return self.v
        self.assertEqual(aud.ultima_classificacao_por_linha(Sh(restam), "x"),
                         aud.ultima_classificacao_por_linha(Sh(valores), "x"))

    def test_nao_apaga_linha_fora_do_arquivo_nem_sem_id(self):
        valores = [CAB, ["a", 2, 1, 0], ["b", 2, "", 0], ["c", 2, 1, 0], ["d", 2, 1, 0]]
        self.assertEqual(ar.linhas_a_apagar(valores, 2, 1, len(valores)), [1, 3])
        self.assertEqual(ar.linhas_a_apagar(valores, 2, 1, 3), [1])


class TestEnxugar(unittest.TestCase):
    def cenario(self, valores, regra, copia=None, linhas=None):
        w = FakeWs("X", valores, linhas=linhas)
        sh = FakeSh([w])
        arq = FakeSh([FakeWs("X__20261227", copia or valores)])
        plano = {"X": {"regra": regra, "id": 2, "linha": 1}}
        return w, sh, arq, plano

    VAL = [CAB, ["a", 2, 1, 0], ["b", 3, 2, 0], ["c", 2, 1, 1], ["d", 3, 2, 1]]

    def test_ultima(self):
        w, sh, arq, plano = self.cenario(self.VAL, "ultima")
        self.assertEqual(ar.enxugar(sh, arq, plano, "20261227", True), 0)
        self.assertEqual(w.v, [CAB, self.VAL[3], self.VAL[4]])

    def test_dry_run_nao_altera(self):
        for regra in ("ultima", "esvaziar", "retirar"):
            w, sh, arq, plano = self.cenario(self.VAL, regra)
            ar.enxugar(sh, arq, plano, "20261227", False)
            self.assertEqual(w.v, self.VAL)
            self.assertIn("X", sh.abas)

    def test_copia_diferente_impede_qualquer_exclusao(self):
        ruim = [list(r) for r in self.VAL]
        ruim[2][3] = 99
        for regra in ("ultima", "esvaziar", "retirar"):
            w, sh, arq, plano = self.cenario(self.VAL, regra, copia=ruim)
            self.assertEqual(ar.enxugar(sh, arq, plano, "20261227", True), 1)
            self.assertEqual(w.v, self.VAL)
            self.assertIn("X", sh.abas)

    def test_esvaziar_deixa_cabecalho_e_cem_linhas(self):
        valores = [CAB] + [["a", i, i, i] for i in range(300)]
        w, sh, arq, plano = self.cenario(valores, "esvaziar")
        self.assertEqual(ar.enxugar(sh, arq, plano, "20261227", True), 0)
        self.assertEqual(w.row_count, 101)
        self.assertEqual([r for r in w.v if r], [CAB])

    def test_linha_nova_depois_da_copia_permanece(self):
        for regra in ("esvaziar", "ultima"):
            novo = self.VAL + [["e", 9, 9, 9]]
            w, sh, arq, plano = self.cenario(novo, regra, copia=self.VAL)
            self.assertEqual(ar.enxugar(sh, arq, plano, "20261227", True), 0)
            self.assertIn(["e", 9, 9, 9], w.v)

    def test_retirar(self):
        _w, sh, arq, plano = self.cenario(self.VAL, "retirar")
        self.assertEqual(ar.enxugar(sh, arq, plano, "20261227", True), 0)
        self.assertNotIn("X", sh.abas)


class TestLeitura(unittest.TestCase):
    def test_linha_em_branco_no_meio_preserva_posicao(self):
        w = FakeWs("X", [CAB, ["a", 1, 1, 1], [], ["b", 2, 2, 2]], linhas=10)
        self.assertEqual(ar.ler_tudo(w)[3], ["b", 2, 2, 2])

    def test_formula_so_conta_quando_difere_do_valor(self):
        self.assertTrue(ar.eh_formula("=A1", 3))
        self.assertFalse(ar.eh_formula("=A1", "=A1"))
        self.assertFalse(ar.eh_formula("texto", ""))


class TestPlano(unittest.TestCase):
    def test_abas_protegidas_ficam_de_fora(self):
        cfg = json.loads((RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
        plano = ar.montar_plano(cfg)
        self.assertEqual(len(plano), 18)
        for aba in (cfg["aba_principal"], "CORTE_B_20261030", "CONFERENCIA_MULTIMODELO",
                    "VALIDACAO_NAO_SUPERVISIONADA", "RECLASS_HISTORICO", "CLASSIF__lstm"):
            self.assertNotIn(aba, plano)


if __name__ == "__main__":
    unittest.main()

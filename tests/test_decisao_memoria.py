#!/usr/bin/env python3
"""Testes offline da memoria de decisao (conferencias M/N/P) e do veto de
categorias na predicao e nos ensembles. Nao tocam na planilha."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import decisao_validada as dv  # noqa: E402
import planilha as pl  # noqa: E402
from classificacao_multimodelo import _prever_com_veto, prever_out_of_fold  # noqa: E402
from avaliacao_final import (mcnemar_p, peso_log_odds, votar_maioria,  # noqa: E402
                             confianca_maxima)
from analise_erros import cliffs_delta, cobertura_termos  # noqa: E402


class _WorksheetFalsa:
    def __init__(self, valores):
        self.valores = valores

    def get_values(self, *_args, **_kwargs):
        return self.valores


class _SpreadsheetFalsa:
    def __init__(self, valores):
        self.valores = valores

    def worksheet(self, _nome):
        return _WorksheetFalsa(self.valores)


def _linha(*valores, largura=16):
    return list(valores) + [""] * max(0, largura - len(valores))


class TestDecidir(unittest.TestCase):
    def test_acerto_conferido_trava(self):
        # N=Correto: a categoria da IA (G) vira decisao travada.
        d = dv.decidir("HIDRAULICA", "ELETRICA", "", None, "Correto", None)
        self.assertEqual(d["status"], dv.STATUS_DECIDIDO)
        self.assertEqual(d["decidida"], "ELETRICA")
        self.assertEqual(d["fonte_decisao"], "conferencia_ia")

    def test_erro_conferido_elimina(self):
        # M=Errado: o historico (C) fica vetado; nada decidido.
        d = dv.decidir("HIDRAULICA", "ELETRICA", "", "Errado", None, None)
        self.assertEqual(d["status"], dv.STATUS_RESTRITO)
        self.assertIsNone(d["decidida"])
        self.assertEqual(d["eliminadas"], {"HIDRAULICA"})

    def test_glpi_certo_ia_errada(self):
        # M=Correto + N=Errado: decisao = historico; categoria da IA eliminada.
        d = dv.decidir("HIDRAULICA", "ELETRICA", "", "Correto", "Errado", None)
        self.assertEqual(d["decidida"], "HIDRAULICA")
        self.assertEqual(d["eliminadas"], {"ELETRICA"})

    def test_ambos_errados(self):
        # M=Errado + N=Errado: duas categorias vetadas, verdade desconhecida.
        d = dv.decidir("HIDRAULICA", "ELETRICA", "", "Errado", "Errado", None)
        self.assertEqual(d["status"], dv.STATUS_RESTRITO)
        self.assertEqual(d["eliminadas"], {"HIDRAULICA", "ELETRICA"})

    def test_conflito_devolvido(self):
        # M=Correto e N=Correto com C != G: contraditorio -> sem decisao.
        d = dv.decidir("HIDRAULICA", "ELETRICA", "", "Correto", "Correto", None)
        self.assertTrue(d["conflito"])
        self.assertIsNone(d["decidida"])

    def test_concordantes_corretos(self):
        # C == G e ambos Corretos: decide sem conflito.
        d = dv.decidir("HIDRAULICA", "HIDRAULICA", "", "Correto", "Correto", None)
        self.assertFalse(d["conflito"])
        self.assertEqual(d["decidida"], "HIDRAULICA")

    def test_reclass_conferida(self):
        # P=Correto trava a categoria da reclassificacao (O).
        d = dv.decidir("HIDRAULICA", "ELETRICA", "CLIMATIZACAO", None, None, "Correto")
        self.assertEqual(d["decidida"], "CLIMATIZACAO")
        self.assertEqual(d["fonte_decisao"], "conferencia_reclass")

    def test_reclass_correta_trava(self):
        d = dv.decidir("HIDRAULICA", "ELETRICA", "CLIMATIZACAO", None, None, "Correto")
        self.assertEqual(d["status"], dv.STATUS_DECIDIDO)
        self.assertEqual(d["decidida"], "CLIMATIZACAO")

    def test_decidida_nao_eliminada(self):
        # Mesma categoria certa numa conferencia e errada noutra coluna nao
        # pode constar eliminada (ex.: C==O, M=Correto, P=Errado e impossivel
        # na pratica, mas a decisao prevalece).
        d = dv.decidir("X", "", "X", "Correto", None, "Errado")
        self.assertEqual(d["decidida"], "X")
        self.assertNotIn("X", d["eliminadas"])

    def test_categoria_manual_resolve_restrito(self):
        # M=Errado, sem nenhum Correto: restrito. Categoria manual preenchida
        # -> vira decidido, fonte 'manual'.
        d = dv.decidir("HIDRAULICA", "ELETRICA", "", "Errado", None, None,
                       categoria_manual="CLIMATIZACAO")
        self.assertEqual(d["status"], dv.STATUS_DECIDIDO)
        self.assertEqual(d["decidida"], "CLIMATIZACAO")
        self.assertEqual(d["fonte_decisao"], "manual")
        self.assertNotIn("CLIMATIZACAO", d["eliminadas"])

    def test_categoria_manual_sem_nenhuma_conferencia_errada_nao_decide(self):
        # Sem nenhum M/N/P preenchido (nem Correto nem Errado), a categoria
        # manual sozinha nao deveria aparecer nesse cenario na pratica, mas a
        # funcao pura ainda decide se ela vier preenchida (quem decide gravar
        # so quando restrito e o fluxo de carregar_decisoes/planilha).
        d = dv.decidir("HID", "ELE", "", None, None, None, categoria_manual="CLIMA")
        self.assertEqual(d["decidida"], "CLIMA")
        self.assertEqual(d["fonte_decisao"], "manual")

    def test_categoria_manual_ignorada_quando_ja_decidido(self):
        # N=Correto ja decide via IA; categoria manual concordante nao muda nada.
        d = dv.decidir("HID", "ELE", "", None, "Correto", None, categoria_manual="ELE")
        self.assertEqual(d["decidida"], "ELE")
        self.assertEqual(d["fonte_decisao"], "conferencia_ia")

    def test_categoria_manual_divergente_de_conferencia_correta_vira_conflito(self):
        # N=Correto decide 'ELE', mas a categoria manual diverge -> contraditorio.
        d = dv.decidir("HID", "ELE", "", None, "Correto", None, categoria_manual="CLIMA")
        self.assertTrue(d["conflito"])
        self.assertIsNone(d["decidida"])
        self.assertEqual(d["status"], dv.STATUS_RESTRITO)

    def test_categoria_manual_vazia_mantem_comportamento_antigo(self):
        d = dv.decidir("HID", "ELE", "", "Errado", None, None)
        self.assertEqual(d["status"], dv.STATUS_RESTRITO)
        self.assertIsNone(d["decidida"])


class _ModeloFixo:
    """Modelo de mentira com distribuicao conhecida para testar o veto."""
    classes = ["A", "B", "C"]

    def predict_score(self, textos):
        return ["A"] * len(textos), [0.6] * len(textos)

    def predict_dist(self, textos):
        return self.classes, np.array([[0.6, 0.3, 0.1]] * len(textos))


class TestVeto(unittest.TestCase):
    def test_sem_veto_argmax(self):
        preds, scores = _prever_com_veto(_ModeloFixo(), ["t"], [set()])
        self.assertEqual(preds, ["A"])
        self.assertAlmostEqual(scores[0], 0.6)

    def test_veto_cai_para_segunda(self):
        preds, scores = _prever_com_veto(_ModeloFixo(), ["t"], [{"A"}])
        self.assertEqual(preds, ["B"])
        # renormalizada: 0.3 / (0.3 + 0.1)
        self.assertAlmostEqual(scores[0], 0.75)

    def test_veto_total_ignorado(self):
        # Se TODAS as classes fossem vetadas, o veto e ignorado (sem opcao).
        preds, _ = _prever_com_veto(_ModeloFixo(), ["t"], [{"A", "B", "C"}])
        self.assertEqual(preds, ["A"])

    def test_oof_respeita_veto(self):
        # Corpus sintetico bem separavel; o veto da classe verdadeira forca a 2a.
        lote = [{"texto": f"agua vazamento torneira {i}", "categoria_original": "HID"}
                for i in range(10)]
        base_t = [f"agua vazamento torneira pia {i}" for i in range(30)] + \
                 [f"energia tomada disjuntor luz {i}" for i in range(30)]
        base_c = ["HID"] * 30 + ["ELE"] * 30
        preds, _, _, _ = prever_out_of_fold(
            "naive_bayes", lote, base_t, base_c, k_folds=5, min_base=10,
            fracao_topup=0.9, vetos=[{"HID"}] * len(lote))
        self.assertTrue(all(p != "HID" for p in preds))


class TestLeituraPorCabecalho(unittest.TestCase):
    def test_decisao_por_cabecalhos_ordem_normal(self):
        cab = _linha("ID", "TITULO", "CATEGORIA COMPLETA", "D", "E", "F",
                     "Classificacao IA", "H", "I", "J", "K", "L",
                     "CONFERENCIA GLPI", "CONFERENCIA IA", "Classificacao IA - 2",
                     "CONFERENCIA IA - 2")
        vals = [cab, _linha("1", "", "HID", "", "", "", "ELE", "", "", "", "", "", "Errado", "Correto", "", "")]
        decisoes = dv.carregar_decisoes(_SpreadsheetFalsa(vals), "Aba")
        self.assertEqual(decisoes[2]["decidida"], "ELE")
        conferencias = pl.ler_conferencias(_SpreadsheetFalsa(vals), "Aba")
        self.assertEqual(conferencias["2"]["ia"], "Correto")
        self.assertEqual(conferencias["2"]["glpi"], "Errado")

    def test_decisao_por_cabecalhos_com_acentos(self):
        cab = _linha("ID", "TÍTULO", "CATEGORIA COMPLETA", "D", "E", "F",
                     "Classificação IA", "H", "I", "J", "K", "L",
                     "CONFERÊNCIA GLPI", "CONFERÊNCIA IA", "Classificação IA - 2",
                     "CONFERÊNCIA IA - 2")
        vals = [cab, _linha("1", "", "HID", "", "", "", "ELE", "", "", "", "", "", "Correto", "Correto", "CLIMA", "")]
        decisoes = dv.carregar_decisoes(_SpreadsheetFalsa(vals), "Aba")
        self.assertTrue(decisoes[2]["conflito"])

    def test_fallback_posicional_sem_cabecalho(self):
        cab = _linha("A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L", "M", "N", "O", "P")
        vals = [cab, _linha("1", "", "HID", "", "", "", "ELE", "", "", "", "", "", "Errado", "", "CLIMA", "Correto")]
        decisoes = dv.carregar_decisoes(_SpreadsheetFalsa(vals), "Aba")
        self.assertEqual(decisoes[2]["decidida"], "CLIMA")

    def test_categoria_errada_vira_veto(self):
        cab = _linha("ID", "TITULO", "CATEGORIA COMPLETA", "D", "E", "F",
                     "Classificacao IA", "H", "I", "J", "K", "L",
                     "CONFERENCIA GLPI", "CONFERENCIA IA", "Classificacao IA - 2",
                     "CONFERENCIA IA - 2")
        vals = [cab, _linha("1", "", "HID", "", "", "", "ELE", "", "", "", "", "", "Errado", "", "", "")]
        decisoes = dv.carregar_decisoes(_SpreadsheetFalsa(vals), "Aba")
        self.assertEqual(decisoes[2]["status"], dv.STATUS_RESTRITO)
        self.assertEqual(decisoes[2]["eliminadas"], {"HID"})

    def test_categoria_correta_manual_resolve_restrito_via_planilha(self):
        cab = _linha("ID", "TITULO", "CATEGORIA COMPLETA", "D", "E", "F",
                     "Classificacao IA", "H", "I", "J", "K", "L",
                     "CONFERENCIA GLPI", "CONFERENCIA IA", "Classificacao IA - 2",
                     "CONFERENCIA IA - 2", "CATEGORIA CORRETA MANUAL", largura=17)
        vals = [cab, _linha("1", "", "HID", "", "", "", "ELE", "", "", "", "", "",
                            "Errado", "Errado", "", "", "CLIMA", largura=17)]
        decisoes = dv.carregar_decisoes(_SpreadsheetFalsa(vals), "Aba")
        self.assertEqual(decisoes[2]["status"], dv.STATUS_DECIDIDO)
        self.assertEqual(decisoes[2]["decidida"], "CLIMA")
        self.assertEqual(decisoes[2]["fonte_decisao"], "manual")

    def test_categoria_correta_manual_ausente_permanece_restrito(self):
        cab = _linha("ID", "TITULO", "CATEGORIA COMPLETA", "D", "E", "F",
                     "Classificacao IA", "H", "I", "J", "K", "L",
                     "CONFERENCIA GLPI", "CONFERENCIA IA", "Classificacao IA - 2",
                     "CONFERENCIA IA - 2", "CATEGORIA CORRETA MANUAL", largura=17)
        vals = [cab, _linha("1", "", "HID", "", "", "", "ELE", "", "", "", "", "",
                            "Errado", "Errado", "", "", "", largura=17)]
        decisoes = dv.carregar_decisoes(_SpreadsheetFalsa(vals), "Aba")
        self.assertEqual(decisoes[2]["status"], dv.STATUS_RESTRITO)
        self.assertIsNone(decisoes[2]["decidida"])


class TestEnsembles(unittest.TestCase):
    def test_maioria_respeita_veto(self):
        preds_linha = {"m1": {"pred": "A", "conf": 0.9},
                       "m2": {"pred": "A", "conf": 0.8},
                       "m3": {"pred": "B", "conf": 0.7}}
        self.assertEqual(votar_maioria(preds_linha, None, set()), "A")
        self.assertEqual(votar_maioria(preds_linha, None, {"A"}), "B")

    def test_maioria_ponderada(self):
        preds_linha = {"m1": {"pred": "A", "conf": 0.9},
                       "m2": {"pred": "B", "conf": 0.8},
                       "m3": {"pred": "B", "conf": 0.7}}
        pesos = {"m1": 5.0, "m2": 1.0, "m3": 1.0}
        self.assertEqual(votar_maioria(preds_linha, pesos, set()), "A")

    def test_confianca_maxima_veto(self):
        preds_linha = {"m1": {"pred": "A", "conf": 0.99},
                       "m2": {"pred": "B", "conf": 0.5}}
        self.assertEqual(confianca_maxima(preds_linha, {}, set()), "A")
        self.assertEqual(confianca_maxima(preds_linha, {}, {"A"}), "B")

    def test_mcnemar_e_pesos(self):
        self.assertIsNone(mcnemar_p(0, 0))
        p = mcnemar_p(20, 5)
        self.assertIsNotNone(p)
        self.assertLess(p, 0.05)
        self.assertGreater(peso_log_odds(0.9), peso_log_odds(0.6))
        self.assertAlmostEqual(peso_log_odds(0.5), 0.0)


class TestAnaliseErros(unittest.TestCase):
    def test_cliffs_delta_extremos(self):
        a = np.array([1.0, 2.0, 3.0])
        b = np.array([10.0, 11.0, 12.0])
        self.assertAlmostEqual(cliffs_delta(a, b), -1.0)
        self.assertAlmostEqual(cliffs_delta(b, a), 1.0)
        self.assertAlmostEqual(cliffs_delta(a, a), 0.0)

    def test_cobertura_termos(self):
        texto = "ar condicionado nao esta gelando na sala"
        termos = ["ar condicionado", "gelando", "split", "gas"]
        self.assertAlmostEqual(cobertura_termos(texto, termos), 0.5)
        self.assertEqual(cobertura_termos(texto, []), 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class _WorksheetFalsa:
    def __init__(self, bloco):
        self._bloco = bloco

    def get_values(self, *_a, **_k):
        return self._bloco


class _PlanilhaFalsa:
    """Stub minimo: carregar_decisoes so chama sh.worksheet(nome).get_values()."""

    def __init__(self, bloco):
        self._ws = _WorksheetFalsa(bloco)

    def worksheet(self, _nome):
        return self._ws


class _PlanilhaComMudanca:
    """Duas abas: a principal e a MUDANCA_CATEGORIAS."""

    def __init__(self, bloco, mudanca):
        self._abas = {"PRINCIPAL": _WorksheetFalsa(bloco),
                      pl.ABA_MUDANCA_CATEGORIAS: _WorksheetFalsa(mudanca)}

    def worksheet(self, nome):
        return self._abas[nome]


class TestMudancaDeCategorias(unittest.TestCase):
    """A decisao de 28/12/2026 prevalece sobre M/N/P/Q dos chamados da lista."""

    CAB = ["ID Chamado", "TÍTULO", "CATEGORIA COMPLETA", "", "", "", "Classificação IA",
           "", "", "", "", "", "CONFERÊNCIA GLPI", "CONFERÊNCIA IA", "Classificação IA - 2",
           "CONFERÊNCIA IA - 2", "CATEGORIA CORRETA MANUAL"]
    NOVA = "Estrutura Predial > Pintura"

    def _linha(self, id_, c, g, m, n):
        return [id_, "t", c, "", "", "", g, "", "", "", "", "", m, n, "", "", ""]

    def _abrir(self):
        bloco = [self.CAB,
                 self._linha(10.0, self.NOVA, "Elétrica > Gerador", "Errado", "Correto"),
                 self._linha(11.0, "Elétrica > Gerador", "Elétrica > Gerador", "Correto", "Correto")]
        mudanca = [["ID Chamado", "Categoria antiga", "Categoria nova"],
                   ["10", "Elétrica > Gerador", self.NOVA]]
        return _PlanilhaComMudanca(bloco, mudanca)

    def test_chamado_da_lista_usa_a_categoria_nova(self):
        for chave, k in (("linha", 2), ("id", "10")):
            d = dv.carregar_decisoes(self._abrir(), "PRINCIPAL", chave=chave)[k]
            self.assertEqual(d["decidida"], self.NOVA)
            self.assertEqual(d["fonte_decisao"], dv.FONTE_MUDANCA)
            self.assertFalse(d["conflito"])
            self.assertEqual(d["eliminadas"], set())

    def test_chamado_fora_da_lista_segue_as_conferencias(self):
        d = dv.carregar_decisoes(self._abrir(), "PRINCIPAL")[3]
        self.assertEqual(d["decidida"], "Elétrica > Gerador")
        self.assertEqual(d["fonte_decisao"], "conferencia_ia")

    def test_conferencia_derivada_usa_a_categoria_nova(self):
        import conferencia_derivada as cd
        chamados = {c["id"]: c for c in cd.ler_chamados(self._abrir(), {"aba_principal": "PRINCIPAL"})}
        self.assertEqual(chamados["10"]["categoria_glpi"], self.NOVA)
        self.assertEqual(chamados["10"]["conf_glpi"], "Correto")
        self.assertEqual(chamados["11"]["conf_glpi"], "Correto")

    def test_aba_sem_os_cabecalhos_e_ignorada(self):
        self.assertEqual(pl.ler_mudanca_categorias(_PlanilhaFalsa([self.CAB, ["10"]])), {})


class TestNormalizacaoSimetricaEmCarregarDecisoes(unittest.TestCase):
    """Regressao do incidente de 2026-08-01.

    `decidir` decide conflito por igualdade de STRING. Enquanto so C e Q
    passavam pelo mapa canonico em carregar_decisoes, um chamado cuja categoria
    o GLPI mesclou aparecia com C ja no nome novo e G/O ainda no nome antigo --
    duas conferencias 'Correto' apontando para strings diferentes, ou seja,
    conflito artificial. Os conflitos saltaram de 201 para 7.469 e os decididos
    cairam de 8.895 para 1.927.
    """

    ANTIGO = "Área Externa e Ambiental > Manutenção área externa / meio ambiente"
    NOVO = ("Área Externa e Ambiental > Área externa e controle de pragas "
            "(poda, roçagem, drenagem, cupim, marimbondo)")

    CABECALHO = ["ID Chamado", "TITULO", "CATEGORIA COMPLETA", "d", "e", "f",
                 "Classificação IA", "h", "i", "j", "k", "l",
                 "CONFERENCIA GLPI", "CONFERENCIA IA", "Classificação IA - 2",
                 "CONFERENCIA IA - 2", "CATEGORIA CORRETA MANUAL"]

    def _linha(self, categoria_c, categoria_g, conf_glpi, conf_ia,
               categoria_o="", conf_reclass=""):
        linha = [""] * len(self.CABECALHO)
        linha[0] = "1693"
        linha[2] = categoria_c
        linha[6] = categoria_g
        linha[12] = conf_glpi
        linha[13] = conf_ia
        linha[14] = categoria_o
        linha[15] = conf_reclass
        return linha

    def test_mapa_real_cobre_o_caso(self):
        self.assertEqual(pl.normalizar_categoria(self.ANTIGO), self.NOVO)

    def test_c_mesclado_e_g_antigo_nao_geram_conflito(self):
        """O caso do incidente: GLPI ja mesclou C, G ainda tem o nome antigo,
        e o avaliador marcou as duas fontes como Corretas."""
        bloco = [self.CABECALHO,
                 self._linha(self.NOVO, self.ANTIGO, "Correto", "Correto")]
        decisoes = dv.carregar_decisoes(_PlanilhaFalsa(bloco), "QUALQUER")
        d = decisoes[2]
        self.assertFalse(d["conflito"])
        self.assertEqual(d["status"], dv.STATUS_DECIDIDO)
        self.assertEqual(d["decidida"], self.NOVO)

    def test_coluna_o_tambem_normalizada(self):
        bloco = [self.CABECALHO,
                 self._linha(self.NOVO, "", "Correto", "",
                             categoria_o=self.ANTIGO, conf_reclass="Correto")]
        decisoes = dv.carregar_decisoes(_PlanilhaFalsa(bloco), "QUALQUER")
        d = decisoes[2]
        self.assertFalse(d["conflito"])
        self.assertEqual(d["decidida"], self.NOVO)

    def test_categorias_realmente_diferentes_ainda_conflitam(self):
        """A correcao nao pode mascarar conflito legitimo."""
        bloco = [self.CABECALHO,
                 self._linha("Elétrica > Gerador", "Hidráulica > Vazamento",
                             "Correto", "Correto")]
        decisoes = dv.carregar_decisoes(_PlanilhaFalsa(bloco), "QUALQUER")
        d = decisoes[2]
        self.assertTrue(d["conflito"])
        self.assertIsNone(d["decidida"])


class TestVerdadeSoPelaConferenciaGlpi(unittest.TestCase):
    """so_conferencia_glpi=True: a verdade vem apenas de M (+Q).

    Decisao do pesquisador em 2026-08-01: N (CONFERENCIA IA) conferia UMA unica
    IA -- a de producao, na coluna G -- e nao representa um experimento com 7
    modelos mais o BERTimbau. Mesma regra de src/conferencia_derivada.py.
    """

    CABECALHO = ["ID Chamado", "TITULO", "CATEGORIA COMPLETA", "d", "e", "f",
                 "Classificação IA", "h", "i", "j", "k", "l",
                 "CONFERENCIA GLPI", "CONFERENCIA IA", "Classificação IA - 2",
                 "CONFERENCIA IA - 2", "CATEGORIA CORRETA MANUAL"]

    def _bloco(self, c, g, m, n, o="", p="", q=""):
        linha = [""] * len(self.CABECALHO)
        linha[0] = "1693"; linha[2] = c; linha[6] = g
        linha[12] = m; linha[13] = n; linha[14] = o; linha[15] = p; linha[16] = q
        return [self.CABECALHO, linha]

    def _decidir(self, bloco, so_glpi):
        """None quando a linha nem entra no mapa (nenhuma conferencia
        considerada = 'sem_validacao' implicito, ver carregar_decisoes)."""
        return dv.carregar_decisoes(_PlanilhaFalsa(bloco), "X",
                                    so_conferencia_glpi=so_glpi).get(2)

    def test_m_correto_trava_a_categoria_historica(self):
        b = self._bloco("Elétrica > Gerador", "Hidráulica > Vazamento",
                        m="Correto", n="")
        d = self._decidir(b, True)
        self.assertEqual(d["status"], dv.STATUS_DECIDIDO)
        self.assertEqual(d["decidida"], "Elétrica > Gerador")

    def test_n_deixa_de_gerar_conflito(self):
        """O caso que travava 7.469 chamados: M e N Corretos com C != G."""
        b = self._bloco("Elétrica > Gerador", "Hidráulica > Vazamento",
                        m="Correto", n="Correto")
        antigo = self._decidir(b, False)
        novo = self._decidir(b, True)
        self.assertTrue(antigo["conflito"])
        self.assertIsNone(antigo["decidida"])
        self.assertFalse(novo["conflito"])
        self.assertEqual(novo["decidida"], "Elétrica > Gerador")

    def test_n_sozinho_nao_produz_mais_verdade(self):
        """Sem M, N nao decide nada: a IA de producao nao e mais fonte."""
        b = self._bloco("Elétrica > Gerador", "Hidráulica > Vazamento",
                        m="", n="Correto")
        self.assertIsNone(self._decidir(b, True))
        self.assertEqual(self._decidir(b, False)["decidida"], "Hidráulica > Vazamento")

    def test_m_errado_com_q_trava_a_categoria_manual(self):
        b = self._bloco("Elétrica > Gerador", "", m="Errado", n="",
                        q="Hidráulica > Vazamento")
        d = self._decidir(b, True)
        self.assertEqual(d["status"], dv.STATUS_DECIDIDO)
        self.assertEqual(d["decidida"], "Hidráulica > Vazamento")
        self.assertEqual(d["fonte_decisao"], "manual")

    def test_m_errado_sem_q_fica_restrito(self):
        b = self._bloco("Elétrica > Gerador", "", m="Errado", n="")
        d = self._decidir(b, True)
        self.assertEqual(d["status"], dv.STATUS_RESTRITO)
        self.assertIsNone(d["decidida"])

    def test_p_tambem_e_ignorado(self):
        b = self._bloco("Elétrica > Gerador", "", m="", n="",
                        o="TI / Dados / Rede > Ponto de rede", p="Correto")
        self.assertIsNone(self._decidir(b, True))
        self.assertEqual(self._decidir(b, False)["decidida"],
                         "TI / Dados / Rede > Ponto de rede")

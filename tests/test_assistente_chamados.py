"""Assistente de chamados, com dados inventados."""
import math
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import assistente_chamados as a  # noqa: E402


def base(n=240):
    tipos = [("trocar lampada queimada", "Elétrica", "Campus A > Bloco 1", "lampada led 18w"),
             ("torneira pingando", "Hidráulica", "Campus A > Bloco 2", "torneira de mesa"),
             ("ar condicionado sem gelar", "Climatização", "Campus B", "carga de gas r410")]
    chamados, itens, ordens = [], {}, set()
    for i in range(n):
        t, cat, loc, item = tipos[i % 3]
        c = {"id": str(i), "data": datetime(2025, 1, 1) + timedelta(days=i), "status": "fechado", "titulo": f"{t} sala {i % 9}",
             "titulo_original": f"{t} sala {i % 9}", "descricao": "", "categoria": cat, "categoria_glpi": cat,
             "campus": loc.split(" > ")[0], "local": loc}
        chamados.append(c)
        if i % 2 == 0:
            itens[c["id"]] = {item: {"qtd": 2.0, "unidade": "UN"}}
            ordens.add(c["id"])
    return chamados, itens, ordens


class TestUtilidades(unittest.TestCase):
    def test_numero_data_e_descricao(self):
        self.assertEqual(a.numero("R$ 2.810,89"), 2810.89)
        self.assertEqual(a.numero("22,50%"), 22.5)
        self.assertTrue(math.isnan(a.numero("#N/A")))
        self.assertEqual(a.data(45658).date(), datetime(2025, 1, 1).date())
        self.assertIsNone(a.data(""))
        self.assertEqual(a.norm_item("Tubo PVC, DN 50. AF_11/2017"), "tubo pvc dn 50")

    def test_preco_do_contrato(self):
        r = {"preco_tabela": 100.0, "DESCONTO OFERTADO DA CATEGORIA": 0.14, "CATEGORIA": "MATERIAIS"}
        self.assertAlmostEqual(a.preco_contrato(r), 103.2)
        r.update({"DESCONTO OFERTADO DA CATEGORIA": "22,50%", "CATEGORIA": "SERVIÇOS"})
        self.assertAlmostEqual(a.preco_contrato(r), 99.975)
        self.assertTrue(math.isnan(a.preco_contrato({**r, "CATEGORIA": "OUTRA"})))

    def test_usa_o_ultimo_reajuste(self):
        self.assertEqual(a.coluna_preco_vigente(["PREÇO", "PREÇO + 5,72% INCC", "PREÇO + 6,58% INCC"]), "PREÇO + 6,58% INCC")
        with self.assertRaises(RuntimeError):
            a.coluna_preco_vigente(["PREÇO"])

    def test_riscos(self):
        self.assertEqual(a.riscos("Tomada com CURTO-CIRCUITO"), ["Risco elétrico"])
        self.assertEqual(a.riscos("trocar lampada"), [])


class AbaFalsa:
    def __init__(self, linhas):
        self.linhas = linhas

    def worksheet(self, _):
        return self

    def row_values(self, _):
        return self.linhas[0]

    def batch_get(self, faixas, **_):
        return [[[r[ord(f[0]) - 65]] for r in self.linhas[1:]] for f in faixas]


class TestLeitura(unittest.TestCase):
    def test_cabecalho_ignora_maiusculas_e_espacos(self):
        aba = AbaFalsa([[" ITEM", "Categoria", "PREÇO"], ["1", "MATERIAIS", 5]])
        self.assertEqual(a.ler_colunas(aba, "ORSE", ["PREÇO", "CATEGORIA"]), [{"PREÇO": 5, "CATEGORIA": "MATERIAIS"}])
        with self.assertRaises(RuntimeError):
            a.ler_colunas(aba, "ORSE", ["UNIDADE"])


class TestMontagem(unittest.TestCase):
    def test_postos_ficam_de_fora_e_quantidade_soma(self):
        r = {"Categoria Licitação": "MATERIAIS", "Descrição": "Lâmpada LED", "Qtd": 2, "Unidade": "un", "ID Chamado": 7.0}
        s = a.montar_itens([r, dict(r), {**r, "Categoria Licitação": "POSTOS DE TRABALHO", "Descrição": "Pedreiro"}])
        self.assertEqual(s, {"7": {"lampada led": {"qtd": 4.0, "unidade": "UN"}}})

    def test_categoria_manual_vence_e_osm_nao_entra(self):
        g = [{"ID Chamado": 1, "TÍTULO": "t", "DATA E HORA ABERTURA": "01/02/2026 10:00", "STATUS": "Novo", "CAMPUS": "A",
              "LOCALIZAÇÃO COMPLETA": "A", "CATEGORIA COMPLETA": "x"}]
        e = [{"ID Chamado": "1", "TÍTULO": "t", "CATEGORIA COMPLETA": "x", "DESCRIÇÃO GLPI": "d", "CATEGORIA CORRETA MANUAL": "y",
              "TÍTULO O.S.M.": "segredo"}]
        c = a.montar_chamados(g, e)[0]
        self.assertEqual((c["categoria"], c["categoria_glpi"]), ("y", "x"))
        self.assertNotIn("segredo", str(c))

    def test_habilitada_vence(self):
        r = {"DESCRICAO DA COMPOSICAO": "Tubo PVC", "UNIDADE": "M", "preco_tabela": 1, "DESCONTO OFERTADO DA CATEGORIA": 0,
             "CATEGORIA": "MATERIAIS"}
        c = a.montar_catalogo([{**r, "ITEM": "1", "Habilitado": "Não"}, {**r, "ITEM": "2", "Habilitado": "Sim"}])
        self.assertEqual(c["tubo pvc"]["codigo"], "2")


class TestModelos(unittest.TestCase):
    def test_avaliacao_aprende_o_padrao(self):
        r = a.avaliar(*base(), {}, com_descricao=True)
        self.assertGreater(r["categoria"], 0.95)
        self.assertGreater(r["itens_algum"], 0.95)

    def test_sugestao_alerta_e_preco(self):
        chamados, itens, ordens = base()
        for i, c in enumerate(chamados[-3:]):
            c["status"] = ("processando atribuido", "em atendimento planejado", "novo")[i]
        chamados[-1].update(categoria_glpi="Elétrica", local="Campus A > Bloco 1")
        cat = {"carga de gas r410": {"codigo": "C1", "descricao": "Carga", "unidade": "UN", "habilitado": True, "preco": 10.0}}
        linhas, comp = a.sugerir(chamados, itens, ordens, {}, cat)
        self.assertEqual(len(linhas), 3)
        self.assertEqual(linhas[2][4], "Climatização")
        self.assertIn("Conferir categoria", linhas[2][11])
        self.assertIn("Conferir local", linhas[2][11])
        primeiro = next(r for r in comp if r[0] == linhas[2][0])
        self.assertEqual((primeiro[2], primeiro[5], primeiro[7]), ("C1", 2.0, 20.0))
        self.assertTrue(all(len(r) == len(a.CAB_CHAMADOS) for r in linhas) and all(len(r) == len(a.CAB_ITENS) for r in comp))

    def test_confianca_e_calibrada(self):
        rng = np.random.default_rng(0)
        X = rng.normal(size=(400, 5)); y = np.where(X[:, 0] + rng.normal(size=400) > 0, "a", "b")
        m = a.Classificador().treinar(X[:200], y[:200]).calibrar(X[200:], y[200:])
        _, conf = m.prever(X[200:])
        self.assertAlmostEqual(conf.mean(), (m.prever(X[200:])[0][:, 0] == y[200:]).mean(), places=1)


if __name__ == "__main__":
    unittest.main()

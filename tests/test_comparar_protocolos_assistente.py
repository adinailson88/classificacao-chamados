"""Comparacao de protocolos, com dados inventados."""
import contextlib
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import comparar_protocolos_assistente as c  # noqa: E402

TIPOS = [("revisao mensal do gerador", "Manutenção Preventiva > Gerador"), ("limpeza periodica do split", "Manutenção Preventiva > Ar condicionado split"),
         ("lampada queimada", "Elétrica > Iluminação"), ("torneira pingando", "Hidrossanitária > Hidráulica")]


class TestComparar(unittest.TestCase):
    def test_restricao_nunca_mistura(self):
        X = [TIPOS[i % 4][0] + f" sala {i}" for i in range(80)]
        y = [TIPOS[i % 4][1] for i in range(80)]
        s = c.rodar_assistente(X, y, X + ["gerador queimado pingando", "split"], None, y + y[:2])
        self.assertEqual(list(c.e_preventiva(s["restrito"])), list(s["porta"]))
        self.assertTrue(c.e_preventiva(s["prev"]).all())
        self.assertEqual([c.familia(k) for k in s["hier"]], list(s["mae"]))
        self.assertEqual([c.familia(k) for k in s["filha"]], [c.familia(k) for k in y + y[:2]])
        self.assertFalse(c.e_preventiva(s["corr"]).any())

    def test_relatorio_sai_inteiro(self):
        regs = [{"titulo": f"{TIPOS[i % 4][0]} sala {i}", "descricao_glpi": "", "titulo_osm": "", "descricao_osm": ""} for i in range(120)]
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            c.comparar(regs, [TIPOS[i % 4][1] for i in range(120)], [str(i) for i in range(120)], list(range(120)), jobs=1)
        self.assertIn("so preventiva, no tempo, recentes", saida.getvalue())
        self.assertIn("mae depois filha, no tempo, recentes", saida.getvalue())
        self.assertNotIn("sala", saida.getvalue())


if __name__ == "__main__":
    unittest.main()

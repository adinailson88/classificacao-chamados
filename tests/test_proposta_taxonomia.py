"""Proposta de categorias, com dados inventados."""
import contextlib
import io
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import proposta_taxonomia as pt  # noqa: E402


class TestProposta(unittest.TestCase):
    def test_o_objeto_decide(self):
        self.assertEqual(pt.pelo_objeto(pt.ALVENARIA, "Fixação de quadro branco"), pt.FIXAR)
        self.assertEqual(pt.pelo_objeto(pt.INSTALACAO, "Instalar suporte de TV"), pt.FIXAR)
        self.assertEqual(pt.pelo_objeto(pt.ALVENARIA, "Piso solto"), pt.EP + "Piso, parede, tampa e bancada")
        self.assertEqual(pt.pelo_objeto(pt.REDE, "Acesso ao SIGAA"), pt.FORA)
        self.assertEqual(pt.pelo_objeto(pt.TOMADAS, "Tomada e ponto de rede"), pt.propor(pt.TOMADAS))
        self.assertEqual(pt.pelo_objeto("Climatização > Ar condicionado split", "Suporte do ar"), "Climatização > Ar condicionado split")

    def test_preventiva_continua_preventiva(self):
        for c in ("Hidráulica", "Esgoto", "Telhados, calhas, rufos, etc.", "Iluminação"):
            for t in ("quadro branco", "goteira", "camera", "limpeza de reservatório"):
                self.assertTrue(pt.pelo_objeto(pt.MP + c, t).startswith(pt.MP))

    def test_coerente_so_usa_nomes_atuais(self):
        self.assertEqual(pt.coerente(pt.ALVENARIA, "suporte de tv"), pt.INSTALACAO)
        self.assertEqual(pt.coerente(pt.ALVENARIA, "piso tátil"), pt.ALVENARIA)
        self.assertEqual(pt.coerente(pt.INSTALACAO, "suporte de tv"), pt.INSTALACAO)

    def test_relatorio(self):
        T = [("Trocar quadro branco", pt.ALVENARIA), ("Lampada queimada", pt.EL + "Iluminação"), ("Suporte de tv", pt.INSTALACAO),
             ("Piso quebrado", pt.ALVENARIA), ("Preventiva mensal gerador", pt.MP + "Gerador")]
        regs = [{"titulo": f"{T[i % 5][0]} sala {i}", "descricao": "favor", "historico": "", "titulo_osm": "", "descricao_osm": "", "local": "A > B",
                 "abertura": datetime(2025, 1, 1) + timedelta(days=i), "ordem": None} for i in range(150)]
        s = io.StringIO()
        with contextlib.redirect_stdout(s):
            pt.comparar(regs, [T[i % 5][1] for i in range(150)], [str(i) for i in range(150)], jobs=1)
            pt.detalhar(regs, [T[i % 5][1] for i in range(150)], [str(i) for i in range(150)], jobs=1)
        self.assertIn("atual lido nos nomes novos", s.getvalue())
        self.assertIn("proposta, por mae", s.getvalue())
        self.assertIn("regra trocou", s.getvalue())
        self.assertIn("recentes   treino coerente", s.getvalue())
        self.assertNotIn("sala", s.getvalue())


if __name__ == "__main__":
    unittest.main()

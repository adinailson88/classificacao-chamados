import contextlib
import io
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import teto_categorias as tc


class TesteTeto(unittest.TestCase):
    def test_concordancia_nao_conta_o_proprio_chamado(self):
        self.assertEqual(tc.concordancia(["a", "a", "b", ""], ["x", "y", "x", "x"]), (0.0, 2))
        self.assertEqual(tc.concordancia(["a", "a", "a"], ["x", "x", "x"]), (1.0, 3))

    def test_limiar_mantem_o_alvo(self):
        conf, certo = np.array([0.9, 0.8, 0.7, 0.6]), np.array([1, 1, 0, 0])
        self.assertEqual(tc.limiar_para(conf, certo, 0.9), 0.8)
        self.assertEqual(tc.limiar_para(conf, np.zeros(4), 0.9), np.inf)

    def test_roda_com_dados_inventados(self):
        rng = np.random.default_rng(0)
        temas = {"Elétrica > Lâmpadas": "lampada queimada sala", "Climatização > Ar condicionado": "ar condicionado pingando",
                 "Manutenção Preventiva > Climatização": "preventiva limpeza filtro split", "Hidrossanitária > Torneira": "torneira vazando banheiro"}
        regs, y = [], []
        for i in range(400):
            c = list(temas)[i % 4]
            t = " ".join(rng.permutation(temas[c].split())) + f" bloco {rng.integers(60)}"
            regs.append({"titulo": t, "descricao": t + " favor verificar", "titulo_osm": "", "descricao_osm": "", "historico": "",
                         "local": "", "abertura": datetime(2024, 1, 1) + timedelta(days=i), "ordem": None})
            y.append(c)
        s = io.StringIO()
        with contextlib.redirect_stdout(s):
            tc.medir(regs, y, [r["titulo"] for r in regs], jobs=1)
        self.assertIn("combinacao de 5", s.getvalue())
        self.assertNotIn("favor verificar", s.getvalue())


if __name__ == "__main__":
    unittest.main()

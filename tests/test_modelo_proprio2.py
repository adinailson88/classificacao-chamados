import contextlib
import importlib.util
import io
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import modelo_proprio as mp
import modelo_proprio2 as m2

TEMAS = {"Elétrica > Lâmpadas": "lampada queimada sala", "Climatização > Ar condicionado": "ar condicionado pingando",
         "Manutenção Preventiva > Climatização": "preventiva limpeza filtro split", "Hidrossanitária > Torneira": "torneira vazando banheiro"}


def dados(n=240):
    rng, regs, y = np.random.default_rng(0), [], []
    for i in range(n):
        c = list(TEMAS)[i % 4]
        t = " ".join(rng.permutation(TEMAS[c].split())) + f" bloco {rng.integers(60)}"
        regs.append({"titulo": t, "descricao": t + " favor verificar", "titulo_osm": "", "descricao_osm": "", "historico": "",
                     "local": "CSC > Bloco", "abertura": datetime(2024, 1, 1) + timedelta(days=i), "ordem": None})
        y.append(c)
    return regs, y


class TesteModeloProprio2(unittest.TestCase):
    def test_ano_fica_de_fora(self):
        s = m2.sem_ano(mp.ler(dados(4)[0][0]), 2024)
        self.assertIn("1_lampada", s)
        self.assertNotIn("a_2024", s)

    @unittest.skipUnless(importlib.util.find_spec("torch"), "sem torch")
    def test_no_tempo_treina_so_com_o_passado(self):
        regs, y = dados()
        s = io.StringIO()
        with contextlib.redirect_stdout(s):
            m2.comparar(regs, y, [r["titulo"] for r in regs], "tempo", {"tudo": np.ones(len(y), bool)}, jobs=3)
        linha = next(x for x in s.getvalue().splitlines() if "PROPRIO 2 " in x and "acerto=" in x)
        self.assertGreater(float(linha.split("acerto=")[1][:5]), 0.9)
        self.assertIn("treino=[168, 192, 216] teste=[24, 24, 24]", s.getvalue())
        self.assertNotIn("favor verificar", s.getvalue())


if __name__ == "__main__":
    unittest.main()

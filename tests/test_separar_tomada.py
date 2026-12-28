import contextlib
import io
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import separar_tomada as st


class TesteTomada(unittest.TestCase):
    def test_so_separa_dentro_de_instalacoes_eletricas(self):
        self.assertEqual(st.separar(st.ELETRICA, "trocar tomadas da sala"), st.TOMADA)
        self.assertEqual(st.separar(st.LUZ, "trocar tomadas da sala"), st.LUZ)
        self.assertEqual(st.separar(st.ELETRICA, "disjuntor desarmando"), st.ELETRICA)
        self.assertEqual(st.grupo("ponto de energia no lab"), "ponto eletrico")

    def test_roda_sem_mostrar_titulo(self):
        rng = np.random.default_rng(0)
        temas = [(st.LUZ, "lampada queimada sala"), (st.ELETRICA, "tomada solta sala"), (st.ELETRICA, "disjuntor desarmando quadro"),
                 ("Manutenção Preventiva > Climatização", "preventiva limpeza filtro")]
        regs, y = [], []
        for i in range(400):
            c, t = temas[i % 4]
            t = " ".join(rng.permutation(t.split())) + f" segredo {rng.integers(60)}"
            regs.append({"id": str(i), "titulo": t, "descricao": t, "titulo_osm": "", "descricao_osm": "", "historico": "", "local": "",
                         "abertura": datetime(2019, 1, 1) + timedelta(days=6 * i), "ordem": None})
            y.append(c)
        s = io.StringIO()
        with contextlib.redirect_stdout(s):
            st.medir(regs, y, [r["titulo"] for r in regs], {str(i): {"item a": {}, f"item {i % 4}": {}} for i in range(400)}, jobs=1)
        self.assertIn("semelhanca de material", s.getvalue())
        self.assertNotIn("segredo", s.getvalue())


if __name__ == "__main__":
    unittest.main()

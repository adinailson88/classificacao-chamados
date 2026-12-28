import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import testar_ajudas as ta


class TesteAjudas(unittest.TestCase):
    def test_medida_e_rotulo_trocado(self):
        rng = np.random.default_rng(0)
        C = [("E > Porta", "porta fechadura"), ("E > Forro", "forro caindo"), ("H > Vaso", "vaso entupido"), ("H > Bomba", "bomba parada")]
        regs, z = [], []
        for i in range(400):
            c, t = C[i % 4]
            t = f"{t} sala {rng.integers(400)} {rng.integers(400)}"
            regs.append({"id": str(i), "titulo": t, "descricao": t, "titulo_osm": "", "descricao_osm": "", "historico": "", "local": "",
                         "abertura": datetime(2020, 1, 1) + timedelta(days=i), "ordem": None})
            z.append(c)
        certo, z = np.array(z, dtype=object), np.array(z, dtype=object)
        z[[0, 40, 80]] = "H > Bomba"
        E = np.array([[c == k for k, _ in C] for c in certo], dtype=np.float32) + rng.normal(0, .05, (400, 4)).astype(np.float32)
        G = [r["titulo"] for r in regs]
        ruim = ta.suspeitos(ta.Vetores(ta.ca.BASE).fit_transform([ta.visao(r, 0) for r in regs]).tocsr(), z, G, limite=0.5)
        self.assertTrue(ruim[[0, 40, 80]].all())
        self.assertLessEqual(ruim.sum(), 6)
        L = ta.medir(regs, z, G, E, jobs=1)
        self.assertEqual(len(L), 5)
        self.assertTrue(all(r[1] > 0.9 for r in L))
        self.assertEqual(L[0][6], [[0, 0]] * 6)


if __name__ == "__main__":
    unittest.main()

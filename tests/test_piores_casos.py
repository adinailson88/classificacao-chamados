import sys
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import piores_casos as pc

A, B, C = "Predial > Porta", "Predial > Piso", "Manutenção Preventiva > Esgoto"


class TestePioresCasos(unittest.TestCase):
    def test_abre_so_a_categoria_fraca(self):
        rng, regs, y = np.random.default_rng(0), [], []
        for i in range(300):
            c = (A, B, C)[i % 3]
            t = {A: "porta emperrada", B: rng.choice(["porta emperrada", "piso solto"]), C: "preventiva fossa"}[c] + f" {rng.integers(90)}"
            regs.append({"id": str(i), "titulo": t, "descricao": t, "titulo_osm": "", "descricao_osm": "", "historico": "", "local": "",
                         "abertura": datetime(2018, 1, 1) + timedelta(days=9 * i), "ordem": None})
            y.append(c)
        ps = types.SimpleNamespace(PISO=B, objeto_citado=lambda t: ("piso", B) if "piso" in t else ("sem objeto", None))
        z = np.array(y, dtype=object)
        prev = pc.responder(regs, z, [r["titulo"] for r in regs], jobs=1)
        self.assertFalse(any(p is None for p in prev))
        casos, palavras, chamados = pc.dissecar(regs, y, z, prev, ps, corte=0.8)
        nomes = [r[0] for r in casos]
        self.assertIn(B, nomes)
        self.assertNotIn(C, nomes)
        caso = casos[nomes.index(B)]
        self.assertEqual(len(caso), len(pc.CAB_CASOS))
        self.assertEqual(sum(caso[7:11]), 100)
        self.assertIn("Porta", caso[5])
        self.assertIn([B, "piso"], [r[:2] for r in palavras])
        self.assertEqual(sum(r[0] == B for r in chamados), 100)
        self.assertTrue(all(len(r) == len(pc.CAB_LISTA) for r in chamados) and all(len(r) == len(pc.CAB_PALAVRAS) for r in palavras))


if __name__ == "__main__":
    unittest.main()

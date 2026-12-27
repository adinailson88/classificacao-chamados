import sys
import unittest
from datetime import datetime
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import prova_cega as pv


class TesteProvaCega(unittest.TestCase):
    def test_sorteio_peso_e_vizinhos(self):
        certo = np.array([True] * 80 + [False] * 20)
        grupos = [f"g{i // 2}" for i in range(100)]
        alvos, peso = pv.sortear(certo, grupos, 5)
        self.assertEqual((len(alvos), int((~certo[alvos]).sum())), (10, 5))
        self.assertEqual(len({grupos[i] for i in alvos}), 10)
        self.assertAlmostEqual(5 * peso[True] + 5 * peso[False], 1.0)
        regs = [{"id": str(i), "titulo": t, "descricao": t, "titulo_osm": "", "descricao_osm": "", "historico": "", "local": "", "abertura": datetime(2024, 1, 1), "ordem": None}
                for i, t in enumerate(["porta quebrada"] * 2 + ["porta emperrada", "lampada queimada"])]
        v = pv.parecidos(regs, ["P", "P", "P2", "L"], ["a", "a", "b", "c"], [0], k=1)
        self.assertEqual(v, ["porta emperrada => P2"])

    def test_tira_contato(self):
        self.assertEqual(pv.limpo("fale  com fulano@ufsb.edu.br ou (73) 99999-1234", 200), "fale com [contato] ou [contato]")


if __name__ == "__main__":
    unittest.main()

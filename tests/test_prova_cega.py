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

    def test_solucao_sai_e_prova_nao_vaza(self):
        d = "Descrição - Tomada sem energia.  Histórico / solução - Enviado para o setor errado.\nFim"
        r = {"id": "1", "titulo": "tomada", "descricao": d, "titulo_osm": "", "descricao_osm": "", "historico": "", "local": "", "abertura": datetime(2024, 1, 1), "ordem": None}
        self.assertEqual(pv.so_pedido(d), "Descrição - Tomada sem energia.")
        self.assertNotIn("setor", pv.visao(r, 0)["texto"])
        self.assertIn("setor", pv.visao(r, None)["texto"])
        regs = [dict(r, id=str(i), titulo=t) for i, t in enumerate(["tomada solta", "tomada solta sala", "tomada velha", "porta"])]
        gab = [{"Nº": n, "ID Chamado": str(n - 1), "Resposta do motor": "X", "Peso": 0.5} for n in (1, 2)]
        L = pv.repetir(regs, np.array(["A", "B", "C", "D"], dtype=object), ["a", "b", "c", "d"], gab, ["M"] * 4)
        self.assertEqual([x[1] for x in L], ["0", "1"])
        self.assertTrue(all("=> C" in x[4] and "=> A" not in x[4] and "=> B" not in x[4] for x in L))
        self.assertTrue(all(len(x) == len(pv.CAB_REPETE) and "setor" not in x[3] for x in L))

    def test_tira_contato(self):
        self.assertEqual(pv.limpo("fale  com fulano@ufsb.edu.br ou (73) 99999-1234", 200), "fale com [contato] ou [contato]")


if __name__ == "__main__":
    unittest.main()

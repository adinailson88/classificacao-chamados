import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cenario_41 as c4
import cenario_41_antes as ca41
import proposta_taxonomia as ps

LIMPO = "ar condicionado parado"


class TesteAntes(unittest.TestCase):
    def setUp(self):
        C = [(ps.HIDRAULICA, "vaso entupido"), (ps.SPLIT, LIMPO), (ps.MP + "Gerador", "manutencao semanal gerador"), (ps.TOMADAS, "disjuntor desarmado"), (ps.ALVENARIA, "ventilador ruidoso")]
        rng, self.regs, self.y = np.random.default_rng(0), [], []
        for i in range(400):
            c, t = C[i % 5]
            t = f"{t} {rng.integers(9000)}"
            self.regs.append({"id": str(i), "titulo": t, "descricao": t, "titulo_osm": "", "descricao_osm": "", "historico": "", "local": "", "ref": c, "grupo": t,
                              "abertura": datetime(2018, 1, 1) + timedelta(days=3 * i), "ordem": None})
            self.y.append(c)

    def test_regra_vale_para_os_dois_rotulos(self):
        s = ca41.situacoes(self.regs, self.y)
        self.assertEqual(s[ca41.S41][4], c4.AR)  # ventilador em alvenaria
        self.assertEqual(s[ca41.S41][1], c4.AR)
        self.assertEqual(s[ca41.S41][2], ps.MP + "Gerador")
        self.assertEqual(list(s[ca41.HOJE][:5]), self.y[:5])

    def test_mede_e_conta_correcoes(self):
        antes = list(self.y)
        antes[1] = ps.MP + "Ar condicionado split"  # correcao que a regra nao resolve
        antes[4] = ps.TOMADAS  # ventilador, a regra leva ao mesmo lugar
        antes[6], antes[11] = [ps.MP + "Ar condicionado split"] * 2
        original = {r["id"]: c for r, c in zip(self.regs, antes)}
        self.assertEqual(len(ca41.iguais_minimo(self.regs, original)), 397)
        R = {ca41.ANTES: ca41.situacoes(self.regs, antes), ca41.CORRIGIDA: ca41.situacoes(self.regs, self.y)}
        k = ca41.correcoes(R)
        self.assertEqual((k["corrigidos"], k["ainda diferentes nas 41"], k["destes, entre corretiva e preventiva"]), (4, 3, 3))
        M = ca41.medir(R, *ca41.prever(self.regs, [r["grupo"] for r in self.regs], R, jobs=1))
        self.assertEqual((len(M["RESUMO"]), len(M["CRUZADO"])), (8, 4))
        self.assertTrue(all(r["sorteio"][0] > 0.9 and len(r["partes"]) == 6 for r in M["RESUMO"]))


if __name__ == "__main__":
    unittest.main()

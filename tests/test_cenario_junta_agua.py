import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cenario_41_antes as c
import cenario_junta_agua as cj
import proposta_taxonomia as ps
import regras_tipo as rt


class TesteJunta(unittest.TestCase):
    def test_junta_e_mede(self):
        C = [(ps.HIDRAULICA, "vaso entupido"), (cj.AGUA, "revisao dos banheiros"), (rt.VISTORIA, "vistoria predio"), (cj.RESERVATORIO, "limpeza reservatorio")]
        rng, regs, y = np.random.default_rng(0), [], []
        for i in range(320):
            k, t = C[i % 4]
            t = f"{t} {rng.integers(9000)}"
            regs.append({"id": str(i), "titulo": t, "descricao": t, "titulo_osm": "", "descricao_osm": "", "historico": "", "local": "", "ref": k, "grupo": t,
                         "abertura": datetime(2018, 1, 1) + timedelta(days=3 * i), "ordem": None})
            y.append(k)
        z = np.array(y, dtype=object)
        v = cj.situacoes(z, z)
        self.assertEqual((v[cj.VIST][1], v[cj.RES][1], v[cj.VIST][0]), (rt.VISTORIA, cj.RESERVATORIO, ps.HIDRAULICA))
        R = {c.ANTES: v, c.CORRIGIDA: v}
        M = cj.medir(R, *c.prever(regs, [r["grupo"] for r in regs], R, jobs=1))
        self.assertEqual([r["categorias"] for r in M[:4]], [4, 3, 3, 3])
        for r in M:
            self.assertGreater(r["sorteio"]["acerto"], 0.95)
            self.assertGreater(r["sorteio"]["agua, no teste"], 50)
            self.assertLessEqual(r["sorteio"]["agua, certos"], r["sorteio"]["agua, no teste"])


if __name__ == "__main__":
    unittest.main()

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cenario_41 as c4


class TesteCenario41(unittest.TestCase):
    def test_junta_e_mede(self):
        ps = SimpleNamespace(CAMERA="TI > Câmera", REDE="TI > Rede", VENTILADOR="Clima > Ventilador", SPLIT="Clima > Split", propor=lambda c: c + " nova")
        M = c4.mapas(ps)
        C = [("TI > Câmera", "camera parada"), ("TI > Rede nova", "ponto de rede"), ("Clima > Ventilador", "ventilador ruim"), ("Clima > Split", "ar condicionado"), ("Manutenção Preventiva > Split", "preventiva mensal ar")]
        rng, regs, z = np.random.default_rng(0), [], []
        for i in range(400):
            c, t = C[i % 5]
            t = f"{t} {rng.integers(900)}"
            regs.append({"id": str(i), "titulo": t, "descricao": t, "titulo_osm": "", "descricao_osm": "", "historico": "", "local": "",
                         "abertura": datetime(2018, 1, 1) + timedelta(days=3 * i), "ordem": None})
            z.append(c)
        z = np.array(z, dtype=object)
        final = c4.trocar(z, M[c4.C41])
        self.assertEqual(list(final[:5]), ["TI > Rede nova", "TI > Rede nova", c4.AR, c4.AR, "Manutenção Preventiva > Split"])
        self.assertEqual(z[0], "TI > Câmera")
        eram = np.isin(z.astype(str), [ps.CAMERA, ps.VENTILADOR])
        resumo, F, partes = c4.medir(regs, list(z), z, [r["titulo"] for r in regs], M, eram, jobs=1)
        self.assertEqual([r[1] for r in resumo], [5, 3, 4, 4, 3])
        self.assertTrue(all(len(r) == len(c4.CAB_RESUMO) and r[3] > 0.9 for r in resumo))
        self.assertGreaterEqual(resumo[1][3], resumo[0][3])
        self.assertEqual(len(partes[0]), 7)
        linha = {r[0]: r for r in F}
        self.assertEqual(linha[c4.AR][1], "")
        self.assertGreater(linha[c4.AR][2], 0.9)


if __name__ == "__main__":
    unittest.main()

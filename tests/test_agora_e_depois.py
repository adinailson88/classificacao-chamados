import sys
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import agora_e_depois as ad
from separar_tomada import ELETRICA, LUZ, TOMADA

NOVO = "Elétrica > Tomada, circuito e falta de energia"
VENT = "Climatização > Ventilador"


class TesteAgoraEDepois(unittest.TestCase):
    def test_abas_batem_entre_si(self):
        propor = lambda c: NOVO if c == ELETRICA else c  # noqa: E731
        ps = types.SimpleNamespace(TOMADAS=ELETRICA, propor=propor, ler_nova=lambda c: c,
                                   nova=lambda c, t: VENT if "ventilador" in t else propor(c))
        rng, regs, y = np.random.default_rng(0), [], []
        temas = [(LUZ, "lampada queimada"), (ELETRICA, "tomada solta"), (ELETRICA, "ventilador parado"), ("Manutenção Preventiva > Climatização", "preventiva filtro")]
        for i in range(400):
            c, t = temas[i % 4]
            t = f"{t} sala {rng.integers(80)}"
            regs.append({"id": str(i), "titulo": t, "descricao": t, "titulo_osm": "", "descricao_osm": "", "historico": "", "local": "",
                         "abertura": datetime(2019, 1, 1) + timedelta(days=6 * i), "ordem": None})
            y.append(c)
        resumo, categorias = ad.montar_abas(regs, y, [r["titulo"] for r in regs], ps, jobs=1)
        self.assertEqual(sum(r[5] for r in categorias), 400)
        self.assertEqual([r[0] for r in resumo], ["Como está hoje", "Como está hoje, com tomada separada", "Como ficaria", "Como ficaria, com tomada separada"])
        self.assertTrue(all(len(r) == len(ad.CAB_CATEGORIAS) for r in categorias) and all(len(r) == len(ad.CAB_RESUMO) for r in resumo))
        prev = "Manutenção Preventiva > Climatização"
        original = {str(i): c for i, c in enumerate(y)} | {"3": LUZ}
        glpi = {str(i): c for i, c in enumerate(y)} | {"3": LUZ}
        chamados, preventivas, trabalho = ad.montar_chamados(regs, y, original, glpi, ps)
        self.assertEqual(trabalho, [["Preventivas", 99, 0, 1, 100], ["Demais", 100, 100, 100, 300], ["Total", 199, 100, 101, 400]])
        self.assertEqual(preventivas[0], [LUZ, LUZ, prev, ad.UM_A_UM, 1, 0, 0, 1])
        self.assertEqual({r[7] for r in chamados if r[5] == NOVO}, {TOMADA})
        self.assertNotIn("sala", str(categorias) + str(chamados))


if __name__ == "__main__":
    unittest.main()

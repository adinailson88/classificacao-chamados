import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cenario_materiais as cm
from test_cenario_projeto import LUZ, PORTA, falsa


class TesteCenarioMateriais(unittest.TestCase):
    def test_destino_limbo_e_medida(self):
        rng, ps, regs, y = np.random.default_rng(0), falsa(), [], []
        ps.HIDRAULICA = "H > Hidráulica"
        M = cm.MATERIAIS
        for i in range(480):
            c, t = [(PORTA, "basculante porta"), (LUZ, "lampada queimada"), (M, "materiais para estoque"), (M, "compra de cimento"), (M, "cadeado da porta"),
                    (M, "basculante travado")][i % 6]
            t += f" {rng.integers(90)}"
            regs.append({"id": str(i), "titulo": t, "descricao": t, "titulo_osm": "", "descricao_osm": "", "historico": "", "local": "",
                         "abertura": datetime(2018, 1, 1) + timedelta(days=5 * i), "ordem": None})
            y.append(c)
        alvos, eram, motivo, origem = cm.cenarios(regs, y, ps)
        z = alvos[cm.DEPOIS]
        self.assertEqual(list(z[:6]), [PORTA, LUZ, cm.ESTOQUE, cm.ESTOQUE, PORTA, None])
        self.assertEqual(int(eram.sum()), 320)
        lista, palavras = cm.limbo(regs, y, z, origem, ps)
        self.assertEqual(len(lista), 80)
        self.assertIn("basculante, Porta (100%)", lista[0][6])
        linha = {r[0]: r for r in palavras}
        self.assertEqual(linha["basculante"][5], "Aponta uma categoria")
        self.assertEqual(linha["travado"][5], "Só no limbo")
        self.assertTrue(all(len(r) == len(cm.CAB_LIMBO) for r in lista) and all(len(r) == len(cm.CAB_PALAVRAS) for r in palavras))
        resumo, _, _ = cm.cp.medir(regs, y, [r["titulo"] for r in regs], alvos, eram, jobs=1, base=cm.ANTES, final=cm.DEPOIS)
        self.assertEqual([r[2] for r in resumo], [400, 400])
        self.assertEqual(len(resumo[0]), len(cm.CAB_RESUMO))


if __name__ == "__main__":
    unittest.main()

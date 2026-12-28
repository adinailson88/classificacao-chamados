import sys
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cenario_projeto as cp

PORTA, LUZ, PROJ = "Predial > Porta", "Elétrica > Luz", "Projetos e Reformas > Projeto ou reforma"


def falsa():
    import re
    return types.SimpleNamespace(PROJETO=PROJ, SPLIT="C > Split", CAMERA="T > Câmera", EP="Estrutura Predial > ", REDE="T > Rede", HI="H > ", EL="Elétrica > ",
                                 LUZ=LUZ, GOTEIRA="E > Goteira", ASSENTO="F > Quadro", FORA="O > Fora", propor=lambda c: c,
                                 OBJETOS=[("porta", PORTA, re.compile(r"\bportas?\b")), ("lampada", LUZ, re.compile(r"\blampadas?\b"))],
                                 nova=lambda c, t: PROJ if c.startswith(("Projeto >", "Projetos e Reformas")) else c)


class TesteCenarioProjeto(unittest.TestCase):
    def test_destinos_e_mesma_conta(self):
        rng, ps, regs, y = np.random.default_rng(0), falsa(), [], []
        for i in range(400):
            c, t = [(PORTA, "porta emperrada"), (LUZ, "lampada queimada"), ("Projetos e Reformas > Reforma", ["troca de porta", "reforma geral"][i % 8 // 4]),
                    ("Projeto > Elétrico", "projeto eletrico do bloco")][i % 4]
            t += f" {rng.integers(90)}"
            regs.append({"id": str(i), "titulo": t, "descricao": t, "titulo_osm": "", "descricao_osm": "", "historico": "", "local": "",
                         "abertura": datetime(2018, 1, 1) + timedelta(days=5 * i), "ordem": None})
            y.append(c)
        alvos, duas, motivo = cp.cenarios(regs, y, ps)
        self.assertEqual(int(duas.sum()), 200)
        self.assertEqual([alvos[cp.COM][i] for i in (0, 1, 2, 3, 6)], [PORTA, LUZ, PORTA, cp.ELABORAR, None])
        self.assertIsNone(alvos[cp.SEM][3])
        self.assertEqual((motivo[0], motivo[3]), ("", "elabora ou analisa projeto"))
        resumo, categorias, pares = cp.medir(regs, y, [r["titulo"] for r in regs], alvos, duas, jobs=1)
        self.assertEqual([r[2] for r in resumo], [350, 250, 350])
        self.assertEqual({r[0]: r[1] for r in categorias}, {cp.ELABORAR: 100, PORTA: 50})
        self.assertTrue(all(len(r) == len(cp.CAB_RESUMO) for r in resumo) and all(len(r) == len(cp.CAB_CATEGORIAS) for r in categorias))
        self.assertGreater(resumo[2][3], 0.95)
        self.assertEqual(len(pares[0]), 1 + 3 + len(cp.JANELAS))


if __name__ == "__main__":
    unittest.main()

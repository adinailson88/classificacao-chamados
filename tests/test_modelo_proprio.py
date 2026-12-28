import contextlib
import importlib.util
import io
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import modelo_proprio as mp


class TesteModeloProprio(unittest.TestCase):
    def test_objetos_na_ordem_em_que_aparecem(self):
        self.assertEqual(mp.citados("trocar fechadura da porta e lampada", mp.OBJ)[:2], ["porta", "lampada"])
        self.assertEqual(mp.citados("nada conhecido aqui", mp.OBJ), [])

    def test_mae_vem_antes_da_filha(self):
        classes = np.array(["Elétrica > A", "Elétrica > B", "Hidrossanitária > C"])
        self.assertEqual(mp.escolher(np.array([[0.31, 0.29, 0.40]]), classes)[0], "Elétrica > A")

    def test_juiz_confia_em_quem_acerta(self):
        rng, classes = np.random.default_rng(0), np.array(["a", "b", "c"])
        y = classes[rng.integers(3, size=300)]
        bom = np.where(classes[None, :] == y[:, None], 0.8, 0.1)
        j = mp.Juiz(("bom", "ruim")).treinar({"bom": bom, "ruim": rng.dirichlet(np.ones(3), 300)}, y, classes)
        self.assertGreater(j.w[0], j.w[1])

    @unittest.skipUnless(importlib.util.find_spec("torch"), "sem torch")
    def test_roda_com_dados_inventados(self):
        rng = np.random.default_rng(0)
        temas = {"Elétrica > Lâmpadas": "lampada queimada sala", "Climatização > Ar condicionado": "ar condicionado pingando",
                 "Manutenção Preventiva > Climatização": "preventiva limpeza filtro split", "Hidrossanitária > Torneira": "torneira vazando banheiro"}
        regs, y = [], []
        for i in range(400):
            c = list(temas)[i % 4]
            t = " ".join(rng.permutation(temas[c].split())) + f" bloco {rng.integers(60)}"
            regs.append({"titulo": t, "descricao": t + " favor verificar", "titulo_osm": "", "descricao_osm": "", "historico": "",
                         "local": "CSC > Bloco", "abertura": datetime(2024, 1, 1) + timedelta(days=i), "ordem": None})
            y.append(c)
        s = io.StringIO()
        with contextlib.redirect_stdout(s):
            mp.comparar(regs, y, [r["titulo"] for r in regs], sementes=(1,), jobs=1)
        linha = next(x for x in s.getvalue().splitlines() if "PROPRIO " in x)
        self.assertGreater(float(linha.split("acerto=")[1][:5]), 0.95)
        self.assertNotIn("favor verificar", s.getvalue())


if __name__ == "__main__":
    unittest.main()

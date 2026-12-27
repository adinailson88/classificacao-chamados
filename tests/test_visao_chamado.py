"""Visao do chamado no tempo, com dados inventados."""
import contextlib
import io
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import comparar_atraso_assistente as ca  # noqa: E402
import visao_chamado as v  # noqa: E402

H = ("[02/03/2026 08:00] Acompanhamento (fulano.tal): Beltrano,\n\nFavor trocar a torneira.\n\n"
     "[05/03/2026 09:00] Solução (fulano.tal): Trocado o registro: ok.")


def chamado(**k):
    base = {"titulo": "Vazamento", "descricao": "pia", "historico": H, "titulo_osm": "Troca", "descricao_osm": "sifao", "local": "Campus A > Bloco 1",
            "abertura": datetime(2026, 3, 1, 10), "ordem": datetime(2026, 3, 2)}
    return {**base, **k}


class TestVisao(unittest.TestCase):
    def test_nada_do_futuro_entra(self):
        um = v.visao(chamado(), 1)
        self.assertIn("torneira", um["historico"])
        self.assertNotIn("registro", um["historico"])
        self.assertIn("sifao", um["ordem"])
        self.assertEqual(v.visao(chamado(ordem=datetime(2026, 3, 3)), 1)["ordem"], "")
        self.assertEqual(v.visao(chamado(ordem=None), 1)["ordem"], "")

    def test_abertura_so_tem_o_que_a_pessoa_escreveu(self):
        z = v.visao(chamado(ordem=datetime(2026, 3, 1)), 0)
        self.assertEqual((z["historico"], z["ordem"]), ("", ""))
        self.assertEqual(z["lugar"], "l_campus_a l_bloco_1")

    def test_tudo_e_sem_nome_de_usuario(self):
        t = v.visao(chamado(ordem=None), None)
        self.assertIn("registro", t["historico"])
        self.assertIn("sifao", t["ordem"])
        self.assertNotIn("fulano", t["historico"])

    def test_sorteio_70_30(self):
        y = np.array(["A > x"] * 500 + ["B > y"] * 100, dtype=object)
        grupos = [f"g{i // 3}" for i in range(600)]
        for juntos in (True, False):
            tr, te = ca.sortear(y, grupos, 1, juntos)
            self.assertEqual(len(set(tr) | set(te)), 600)
            self.assertFalse(set(tr) & set(te))
            self.assertAlmostEqual(len(te) / 600, 0.3, delta=0.02)
            self.assertAlmostEqual(np.mean(y[te] == "B > y"), 1 / 6, delta=0.02)
            if juntos:
                self.assertFalse({grupos[i] for i in tr} & {grupos[i] for i in te})
        self.assertFalse(np.array_equal(ca.sortear(y, grupos, 1, True)[1], ca.sortear(y, grupos, 2, True)[1]))

    def test_misto_30_40_30(self):
        y = np.array(["A > x", "A > x", "B > y"] * 200, dtype=object)
        quando = np.arange(600)[::-1]
        for juntos in (True, False):
            tr, te = ca.sortear(y, [f"g{i // 3}" for i in range(600)], 1, juntos, quando=quando, antigos=0.3)
            self.assertEqual(len(tr) + len(te), 600)
            self.assertTrue((quando[te] >= 180).all())
            if not juntos:  # aqui cada grupo cruza as duas categorias e volta ao treino
                self.assertAlmostEqual(len(te) / 600, 0.3, delta=0.02)

    def test_relatorio(self):
        T = [("gerador", "Manutenção Preventiva > Gerador"), ("lampada", "Elétrica > Iluminação"), ("tomada", "Elétrica > Instalações elétricas")]
        regs = [chamado(titulo=f"{T[i % 3][0]} sala {i}", abertura=datetime(2026, 1, 1) + timedelta(days=i)) for i in range(120)]
        s = io.StringIO()
        with contextlib.redirect_stdout(s):
            ca.comparar(regs, [T[i % 3][1] for i in range(120)], [str(i) for i in range(120)], jobs=1)
            ca.comparar_sorteio(regs, [T[i % 3][1] for i in range(120)], [str(i) for i in range(120)], jobs=1)
            ca.comparar_retreino(regs, [T[i % 3][1] for i in range(120)], blocos=3, jobs=1)
        self.assertIn("1 dia, treino com tudo", s.getvalue())
        self.assertIn("treino de 96 a 112", s.getvalue())
        self.assertNotIn("sala", s.getvalue())


if __name__ == "__main__":
    unittest.main()

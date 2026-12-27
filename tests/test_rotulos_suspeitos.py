import sys
import unittest
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import rotulos_suspeitos as rs


class TesteRotulosSuspeitos(unittest.TestCase):
    def test_acha_os_trocados(self):
        rng = np.random.default_rng(0)
        C = [("Estrutura > Porta", "porta fechadura"), ("Estrutura > Forro", "forro caindo"), ("Hidro > Vaso", "vaso entupido"), ("Manutenção Preventiva > Bomba", "bomba mensal")]
        regs, z = [], []
        for i in range(400):
            c, t = C[i % 4]
            t = f"{t} {rng.integers(900)}"
            regs.append({"id": str(i), "titulo": t, "descricao": f"Descrição - {t} Histórico / solução - feito", "titulo_osm": "", "descricao_osm": "", "historico": "", "local": "",
                         "abertura": datetime(2020, 1, 1) + timedelta(days=i), "ordem": None})
            z.append(c)
        z = np.array(z, dtype=object)
        z[0], z[41] = "Manutenção Preventiva > Bomba", "Estrutura > Porta"
        with mock.patch.object(rs, "LIMITE", 0.5):
            L, R, conta = rs.montar_lista(regs, list(z), z, [r["titulo"] for r in regs], {"0": "Mantida na conferência"})
        por = {r[1]: r for r in L}
        self.assertTrue({"0", "41"} <= set(por))
        self.assertLessEqual(len(L), 4)
        self.assertEqual((por["0"][7], por["0"][10], por["0"][11]), ("Estrutura > Porta", "Preventiva ou corretiva", "Mantida na conferência"))
        self.assertEqual(por["41"][10], "Mesmo grupo")
        self.assertTrue(all(len(r) == len(rs.CAB) and "feito" not in r[4] and not r[4].startswith("Descrição") for r in L))
        self.assertEqual(sum(r[4] for r in R), len(L))
        self.assertEqual(conta["alta"] + conta["media"], len(L))

    def test_so_o_nome_nao_e_regra(self):
        self.assertEqual(rs.principal(["A", "A", "A", "B"], ["A novo", "A novo", "B", "B"]), {"A": "A novo", "B": "B"})

    def test_prioridade_e_trava(self):
        self.assertEqual(rs.prioridade(0.9, "A", Counter(A=6, B=4)), "Alta")
        self.assertEqual(rs.prioridade(0.9, "A", Counter(A=1, B=9)), "Média")
        self.assertEqual(rs.prioridade(0.4, "A", Counter(A=6, B=4)), "Média")
        self.assertEqual(rs.prioridade(0.4, "A", Counter(B=4)), "")
        d = SimpleNamespace(worksheets=lambda: [SimpleNamespace(title=rs.ABA)])
        for valor, motivo, esperado in (("Pendente", "", False), ("Trocar", "", True), ("Pendente", "ver", True)):
            with mock.patch.object(rs.ac, "ler_colunas", return_value=[{"Sua avaliação": valor, "Motivo": motivo}]):
                self.assertEqual(rs.ja_avaliada(d), esperado)


if __name__ == "__main__":
    unittest.main()

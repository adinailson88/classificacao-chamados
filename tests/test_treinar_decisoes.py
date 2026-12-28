import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import regras_chamado as rc
import treinar_decisoes as td


class TesteRegras(unittest.TestCase):
    def test_grupo(self):
        self.assertTrue(rc.grupo("Manutenção semanal do gerador")[1])
        self.assertTrue(rc.grupo("Limpeza de caixa d'água")[1])
        self.assertTrue(rc.grupo("Recarga de extintores")[1])
        self.assertFalse(rc.grupo("Vistoria em vaso entupido")[1])
        self.assertIsNone(rc.grupo("Verificar sala 3"))

    def test_item(self):
        casos = {"Interruptor da sala não desliga": "Elétrica > Iluminação", "Trocar lâmpada e tomada solta": "Elétrica > Instalações elétricas", "Fechadura do armário": "Estrutura Predial > Esquadrias",
                 "Instalar banner": "Fixação e Sinalização", "Retirar marimbondos": "Área Externa", "Compra de cloro": "Hidrossanitária > ETA", "Bomba não liga": "Hidrossanitária > Bomba",
                 "Goteira no ar condicionado": "Climatização", "Goteira na sala": "Estrutura Predial > Cobertura", "Trocar cabo HDMI": "TI / Dados / Rede"}
        for t, c in casos.items():
            self.assertTrue(rc.item(t)[1].startswith(c), t)
        for t in ("Preciso de cerca de 10 cadeiras", "Manutenção mensal da bomba", "Porta da subestação", "Bombeiro civil"):
            self.assertIsNone(rc.item(t), t)

    def test_encerrado(self):
        self.assertIsNotNone(rc.encerrado("O chamado foi enviado para o setor errado."))
        self.assertIsNone(rc.encerrado("O chamado foi enviado para o setor errado. O serviço foi executado."))
        self.assertIsNone(rc.encerrado("Lâmpada trocada."))


class TesteTreino(unittest.TestCase):
    def test_mede(self):
        F = "Outros > Chamado de outro setor"
        C = [("El > Luz", "El > Luz (nova)", "lampada queimada", "feito"), ("Hi > Agua", "Hi > Agua", "torneira vazando", "feito"),
             ("El > Luz", F, "aparelho parado", "chamado foi enviado para o setor errado"), ("Manutenção Preventiva > Split", "Manutenção Preventiva > Split", "limpeza mensal ar", "feito"),
             ("Hi > Agua", "Hi > Agua", "aparelho parado", "torneira feito")]
        rng, regs, hoje, z = np.random.default_rng(0), [], [], []
        for i in range(500):
            h, f, t, s = C[i % 5]
            t = f"{t} {rng.integers(9000)}"
            regs.append({"id": str(i), "titulo": t, "descricao": f"{t} Histórico / solução - {s}", "titulo_osm": "", "descricao_osm": "", "historico": f"[02/01/2018 10:00] Solução (x): {s}",
                         "local": "", "abertura": datetime(2018, 1, 1) + timedelta(days=i), "ordem": None})
            hoje.append(h)
            z.append(f)
        r = td.medir(regs, hoje, z, {"El > Luz": "El > Luz (nova)"}, [x["titulo"] for x in regs], np.array([i % 5 == 2 for i in range(500)]), jobs=1)
        S = {tuple(x[:3]): x[3:] for x in r["resumo"]}
        self.assertEqual(len(S), 12)
        for t in ("sorteio", "chamados novos"):
            self.assertGreater(S["fechado", td.REGRAS, t][0], 0.97)
            self.assertLess(S["abertura", td.REGRAS, t][0], 0.95)  # a solucao nao pode vazar para a abertura
            self.assertLess(S["fechado", td.HOJE, t][0], 0.85)
            self.assertEqual(S["fechado", td.HOJE, t][3], 0)
        self.assertEqual(len(r["duvida"]), 8)
        self.assertTrue(any("mandado a outro setor" in k for k, _ in r["regras"]))
        self.assertTrue(all(len(x) == len(td.CAB_LISTA) for x in r["lista"]))


if __name__ == "__main__":
    unittest.main()

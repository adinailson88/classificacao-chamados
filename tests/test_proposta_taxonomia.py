"""Proposta de categorias, com dados inventados."""
import contextlib
import io
import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import proposta_taxonomia as pt  # noqa: E402


class TestProposta(unittest.TestCase):
    def test_o_objeto_decide(self):
        self.assertEqual(pt.pelo_objeto(pt.ALVENARIA, "Fixação de quadro branco"), pt.FIXAR)
        self.assertEqual(pt.pelo_objeto(pt.INSTALACAO, "Instalar suporte de TV"), pt.FIXAR)
        self.assertEqual(pt.pelo_objeto(pt.ALVENARIA, "Piso solto"), pt.EP + "Piso, parede, tampa e bancada")
        self.assertEqual(pt.pelo_objeto(pt.REDE, "Acesso ao SIGAA"), pt.FORA)
        self.assertEqual(pt.pelo_objeto(pt.TOMADAS, "Tomada e ponto de rede"), pt.propor(pt.TOMADAS))
        self.assertEqual(pt.pelo_objeto("Climatização > Ar condicionado split", "Suporte do ar"), "Climatização > Ar condicionado split")

    def test_preventiva_continua_preventiva(self):
        for c in ("Hidráulica", "Esgoto", "Telhados, calhas, rufos, etc.", "Iluminação"):
            for t in ("quadro branco", "goteira", "camera", "limpeza de reservatório"):
                self.assertTrue(pt.pelo_objeto(pt.MP + c, t).startswith(pt.MP))
                self.assertTrue(pt.nova(pt.MP + c, t + " porta ventilador").startswith(pt.MP))

    def test_vale_o_primeiro_objeto(self):
        for titulo, destino in (("Assento do vaso quebrado", pt.ASSENTO), ("Tampa de vaso sanitário", pt.ASSENTO), ("Porta e parede", pt.propor(pt.EP + "Esquadrias, porta, portão e janelas")),
                                ("Parede ao lado da porta", pt.PISO), ("Tampa da caixa de esgoto", pt.PISO), ("Exaustor da capela", pt.VENTILADOR), ("Placa de forro caiu", pt.EP + "Forro"),
                                ("Quadro de energia", pt.propor(pt.TOMADAS)), ("Quadro da sala", pt.ASSENTO), ("Vaso solto", pt.propor(pt.HIDRAULICA)), ("Pedido de serviço", pt.PISO)):
            self.assertEqual(pt.nova(pt.ALVENARIA, titulo), destino, titulo)
        self.assertEqual(pt.nova(pt.TOMADAS, "Instalar ventilador"), pt.VENTILADOR)
        self.assertEqual(pt.nova(pt.TOMADAS, "Porta sem tomada"), pt.propor(pt.TOMADAS))
        self.assertEqual(pt.aberta(pt.ALVENARIA, "Piso solto"), pt.EP + "Piso, rampa, escada e calçada")

    def test_coerente_so_usa_nomes_atuais(self):
        self.assertEqual(pt.coerente(pt.ALVENARIA, "suporte de tv"), pt.INSTALACAO)
        self.assertEqual(pt.coerente(pt.ALVENARIA, "piso tátil"), pt.ALVENARIA)
        self.assertEqual(pt.coerente(pt.INSTALACAO, "suporte de tv"), pt.INSTALACAO)

    def test_categoria_original_vem_da_copia_anterior(self):
        o, f = pt.categoria_original({"1": "B", "2": "B", "3": "B", "4": "A"}, {"1": "A"}, {"2": "A", "4": "Z"}, {"1", "2", "3"})
        self.assertEqual(o, {"1": "A", "2": "A", "4": "A"})
        self.assertEqual(f["alterado sem copia anterior, fora"], 1)

    def test_correcao_e_cruzamento(self):
        T = [("Trocar quadro branco", pt.ALVENARIA, pt.INSTALACAO), ("Lampada queimada", pt.EL + "Iluminação", pt.EL + "Iluminação"), ("Ventilador parado", pt.TOMADAS, pt.TOMADAS)]
        regs = [{"titulo": f"{T[i % 3][0]} sala {i}", "descricao": "favor", "historico": "", "titulo_osm": "", "descricao_osm": "", "local": "A > B",
                 "abertura": datetime(2025, 1, 1) + timedelta(days=i), "ordem": None, "ref": T[i % 3][2]} for i in range(120)]
        y, s = [T[i % 3][1] for i in range(120)], io.StringIO()
        with contextlib.redirect_stdout(s):
            pt.medir_correcao(regs, y)
            pt.cruzar_rotulos(regs, y, [str(i) for i in range(120)], jobs=1)
        linhas = [x.split(" ", 1) for x in s.getvalue().splitlines()]
        alv = next(d for d in (json.loads(b) for a, b in linhas if a == "ORIGINAL") if d["nome"] == pt.ALVENARIA)
        self.assertEqual((alv["original"], alv["mantidos"], alv["foi_para"]), (40, 0, [[pt.INSTALACAO, 40]]))
        self.assertEqual(sum(a == "CRUZADO" for a, _ in linhas), 4)
        self.assertNotIn("sala", s.getvalue())

    def test_relatorio(self):
        T = [("Trocar quadro branco", pt.ALVENARIA), ("Lampada queimada", pt.EL + "Iluminação"), ("Suporte de tv", pt.INSTALACAO),
             ("Piso quebrado", pt.ALVENARIA), ("Preventiva mensal gerador", pt.MP + "Gerador")]
        regs = [{"titulo": f"{T[i % 5][0]} sala {i}", "descricao": "favor", "historico": "", "titulo_osm": "", "descricao_osm": "", "local": "A > B",
                 "abertura": datetime(2025, 1, 1) + timedelta(days=i), "ordem": None} for i in range(150)]
        s = io.StringIO()
        with contextlib.redirect_stdout(s):
            pt.comparar(regs, [T[i % 5][1] for i in range(150)], [str(i) for i in range(150)], jobs=1)
            pt.detalhar(regs, [T[i % 5][1] for i in range(150)], [str(i) for i in range(150)], jobs=1)
            pt.avaliar_nomes(regs, [T[i % 5][1] for i in range(150)], [str(i) for i in range(150)], jobs=1)
            pt.rodadas(regs, [T[i % 5][1] for i in range(150)], [str(i) for i in range(150)], jobs=1)
        ciclo = [json.loads(x.split(" ", 1)[1]) for x in s.getvalue().splitlines() if x.startswith("CANDIDATA ")]
        self.assertEqual({x["rodada"] for x in ciclo}, {"atual", "primeira", "segunda", "aberta"})
        self.assertEqual(len({round(sum(x["n"] for x in ciclo if x["rodada"] == r)) for r in ("atual", "primeira", "segunda", "aberta")}), 1)
        linhas = [json.loads(x.split(" ", 1)[1]) for x in s.getvalue().splitlines() if x.startswith(("ATUAL ", "NOVO "))]
        self.assertEqual(sum(x["n"] for x in linhas if "acerto" in x), sum(x["n"] for x in linhas if "acerto" not in x))
        for x in linhas:
            if "acerto" in x:
                self.assertLessEqual(x["acerto"] + sum(q for _, q in x["erros"]), 1.001)
        self.assertIn("atual lido nos nomes novos", s.getvalue())
        self.assertIn("proposta, por mae", s.getvalue())
        self.assertIn("regra trocou", s.getvalue())
        self.assertIn("metade nao olhada", s.getvalue())
        self.assertIn("recentes   treino coerente", s.getvalue())
        self.assertNotIn("sala", s.getvalue())


if __name__ == "__main__":
    unittest.main()

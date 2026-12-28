import json
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import numpy as np

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "src"))
import comparar_motor_vivo as cmv
import executar_etapa1 as e1
import motor_hierarquico as mh
import regras_chamado as rc
from visao_chamado import visao

LUZ, AGUA, PREV = "Elétrica > Iluminação (lâmpada)", "Hidrossanitária > Hidráulica (torneira)", "Manutenção Preventiva > Ar condicionado split"
ESQ = "Estrutura Predial > Esquadrias (porta)"


def base(n=400):
    rng, regs, z = np.random.default_rng(0), [], []
    C = [(LUZ, "lampada queimada"), (AGUA, "torneira vazando"), (PREV, "limpeza mensal do ar"), (ESQ, "fechadura da porta")]
    for i in range(n):
        c, t = C[i % 4]
        regs.append({"titulo": f"{t} {rng.integers(9000)}", "descricao": f"{t} Histórico / solução - servico feito"})
        z.append(c)
    return regs, z


class TesteMotor(unittest.TestCase):
    def test_aprende_e_calibra(self):
        regs, z = base()
        regs, z = regs + [{"titulo": "coisa rara", "descricao": ""}], z + ["Projeto > Raro"]
        m = mh.MotorHierarquico().fit(regs, z)
        self.assertNotIn("Projeto > Raro", m.modelo.classes_)
        p, c = m.predict_score([{"titulo": "lampada queimada", "descricao": ""}, {"titulo": "limpeza mensal do ar", "descricao": ""}])
        self.assertEqual(list(p), [LUZ, PREV])
        self.assertTrue(((c >= 0) & (c <= mh.TETO)).all())
        self.assertIn(("item", "fechadura"), m.regras)

    def test_defeito_nunca_vira_preventiva(self):
        m = mh.MotorHierarquico().fit(*base())
        p, _ = m.predict_score([{"titulo": "conserto limpeza do ar", "descricao": "limpeza mensal do ar"}])
        self.assertFalse(p[0].startswith(rc.PREVENTIVA))

    def test_nao_le_a_solucao(self):
        r = {"titulo": "Sala 3", "descricao": "aparelho parado\nHistórico / solução - lampada trocada", "titulo_osm": "ordem", "descricao_osm": "",
             "historico": "", "local": "", "abertura": datetime(2026, 1, 1), "ordem": None}
        self.assertNotIn("lampada", mh.ler(r)["texto"])
        self.assertEqual(mh.ler(r)["texto"], visao(r, 0)["texto"])
        self.assertNotIn("lampada", cmv.texto_abertura(r))
        self.assertIn("lampada", cmv.texto_inteiro(r))

    def test_destino_das_regras_existe(self):
        mapa = json.loads((RAIZ / "config_categorias_canonicas.json").read_text(encoding="utf-8"))["mapa"]
        nomes = set(mapa.values()) | {"Hidrossanitária > Bomba", "Climatização > Ar condicionado central",
                                      "Segurança contra Incêndio > Sistemas de combate a incêndio (extintores, hidrantes)"}
        for nome, _, _, destino in rc.ITENS:
            self.assertEqual(sum(c.startswith(destino) for c in nomes), 1, nome)
        self.assertTrue(any(c.startswith(rc.FORA) for c in nomes))


class TesteEtapa1(unittest.TestCase):
    def test_nao_treina_com_o_chamado_que_responde(self):
        regs, z = base(40)
        eleg = [{"linha": i + 2, "categoria_original": c, **r} for i, (r, c) in enumerate(zip(regs, z))]
        with mock.patch.object(mh.MotorHierarquico, "fit", autospec=True) as fit:
            fit.side_effect = RuntimeError("parou")
            with self.assertRaises(RuntimeError):
                e1.prever_hierarquico(eleg, eleg[-5:], [{"linha_planilha": "2", "categoria": AGUA}], eleg[-2:])
        _, treino, cats = fit.call_args.args
        self.assertEqual(len(treino), 35)
        self.assertEqual(cats[0], AGUA)

    def test_ensaio_nao_grava(self):
        with mock.patch.object(sys, "argv", ["x"]):
            self.assertEqual(e1.parse_args().modelo, "producao")
        with mock.patch.object(sys, "argv", ["x", "--ensaio", "10", "--aplicar"]), mock.patch("sys.stderr"):
            with self.assertRaises(SystemExit):
                e1.parse_args()


class TesteAgendamento(unittest.TestCase):
    def test_rotina_usa_o_motor_novo(self):
        t = (RAIZ / ".github/workflows/etapa1_turnos.yml").read_text(encoding="utf-8")
        self.assertIn("github.event.inputs.modelo || 'hierarquico'", t)
        self.assertIn("default: hierarquico", t)


class TesteComparacao(unittest.TestCase):
    def test_divide_sem_misturar(self):
        regs = [{"titulo": f"t{i // 2}", "descricao": "", "titulo_osm": "", "descricao_osm": ""} for i in range(400)]
        a, b = cmv.dividir(regs, "novos3")
        self.assertLess(max(a), min(b))
        a, b = cmv.dividir(regs, "sorteio1")
        self.assertFalse({regs[i]["titulo"] for i in a} & {regs[i]["titulo"] for i in b})
        self.assertAlmostEqual(len(b) / 400, 0.3, delta=0.08)

    def test_medida(self):
        m = cmv.medida([LUZ, PREV], [LUZ, LUZ], [0.99, 0.5])
        self.assertEqual((m["acertos"], m["sem_preventivas"], m["conf95_parte"], m["conf95_acerto"]), (1, 1.0, 0.5, 1.0))


if __name__ == "__main__":
    unittest.main()

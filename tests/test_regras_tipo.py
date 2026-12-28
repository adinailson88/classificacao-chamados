import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cenario_41_antes as c
import cenario_regras_tipo as cr
import proposta_taxonomia as ps
import regras_tipo as rt

MP = ps.MP
# (categoria de hoje, titulo, pedido, categoria esperada). Textos inventados.
CASOS = [
    (ps.SPLIT, "Manutenção semestral ar condicionado", "", MP + "Ar condicionado split"),
    (ps.HIDRAULICA, "Limpeza de caixa d'água", "", MP + "Reservatório"),
    ("Segurança contra Incêndio > " + rt.INCENDIO, "Recarga de extintores", "", MP + rt.INCENDIO),
    (MP + "Hidráulica", "Vistoria no vaso", "vaso entupido", ps.HIDRAULICA),
    (MP + "Gerador", "Manutenção semanal gerador", "Se houver defeito, abrir outro chamado", MP + "Gerador"),
    (MP + "Gerador", "Manutenção corretiva no gerador", "", ps.EL + "Gerador"),
    (MP + "Telhados, calhas, rufos, etc.", "Limpeza de calha", "", rt.TELHADO),
    (rt.VISTORIA, "Relatório de viagens 1: piso quebrado", "", ps.ALVENARIA),
    (rt.TELHADO, "Vistoria no CUNI", "verificar vazamentos e lâmpadas", rt.VISTORIA),
    (ps.HIDRAULICA, "Revisão de todos os banheiros", "", MP + "Hidráulica"),
    (MP + "Hidráulica", "Revisão de banheiros", "Verificar reparos de válvulas e sifões", MP + "Hidráulica"),
    (ps.SPLIT, "Revisar um ar condicionado", "", ps.SPLIT),
    (rt.VISTORIA, "Vistoria ar condicionado campus", "atualizar cadastro", rt.VISTORIA),
    (ps.TOMADAS, "Tomada sem energia", "técnico fez manutenção preventiva ontem", ps.TOMADAS),
    ("Posto de trabalho > Contratação de Posto de trabalho", "Manutenção mensal", "", "Posto de trabalho > Contratação de Posto de trabalho"),
    (ps.ERRO, "Manutenção preventiva mensal dos elevadores", "", MP + "Elevador"),
    (ps.ERRO, "Chamado repetido", "", ps.ERRO),
]


class TesteRegras(unittest.TestCase):
    def test_casos(self):
        for era, titulo, pedido, quer in CASOS:
            with self.subTest(titulo=titulo):
                self.assertEqual(rt.aplicar(era, titulo, pedido)[0], quer)

    def test_nao_le_a_solucao(self):
        self.assertEqual(rt.aplicar(MP + "Gerador", "Gerador", "ok Histórico / Solução: troca de bateria"), (MP + "Gerador", ""))

    def test_mede(self):
        C = [(ps.HIDRAULICA, "vaso entupido"), (ps.HIDRAULICA, "limpeza semestral de reservatorio"), (MP + "Gerador", "manutencao semanal gerador"), (ps.TOMADAS, "disjuntor desarmado")]
        rng, regs, y = np.random.default_rng(0), [], []
        for i in range(320):
            k, t = C[i % 4]
            t = f"{t} {rng.integers(9000)}"
            regs.append({"id": str(i), "titulo": t, "descricao": t, "titulo_osm": "", "descricao_osm": "", "historico": "", "local": "", "ref": k, "grupo": t,
                         "abertura": datetime(2018, 1, 1) + timedelta(days=3 * i), "ordem": None})
            y.append(k)
        v, g = cr.rotular(regs, y)
        self.assertEqual((v[c.S41][1], v[c.S41 + cr.COM][1], g.count("programado")), (ps.propor(ps.HIDRAULICA), MP + "Reservatório", 80))
        R = {c.ANTES: v, c.CORRIGIDA: v}
        M = cr.medir(R, *c.prever(regs, [r["grupo"] for r in regs], R, jobs=1))
        self.assertEqual((len(M["RESUMO"]), len(M["NOME"])), (10, 4))
        com, sem = M["RESUMO"][3]["sorteio"], M["RESUMO"][4]["sorteio"]
        self.assertGreater(com["acerto"], 0.95)
        self.assertAlmostEqual(sem["tipo trocado"], 0.25, delta=0.08)  # treinado sem a regra erra o reservatorio
        self.assertEqual(sem["acerto nos mexidos"], 0)


if __name__ == "__main__":
    unittest.main()

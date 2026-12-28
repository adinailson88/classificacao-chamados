#!/usr/bin/env python3
"""Mede o LSTM que esta no ar e o motor hierarquico nos mesmos chamados. So leitura.

Os dois aprendem com os mesmos chamados e as mesmas categorias. O LSTM treina como na Etapa 1
(texto inteiro e memoria validada com o peso da configuracao). A resposta que vale e a da
abertura, porque chamado novo ainda nao tem solucao nem ordem de servico.
O registro mostra so agregados e nomes de categorias.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from sklearn.metrics import f1_score

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assistente_chamados as ac  # noqa: E402
import classificador_producao as cp  # noqa: E402
import memoria_validada as mv  # noqa: E402
import planilha as pl  # noqa: E402
import regras_chamado as rc  # noqa: E402
from motor_hierarquico import MotorHierarquico  # noqa: E402
from tipo_manutencao import familia  # noqa: E402
from visao_chamado import so_pedido  # noqa: E402

JANELAS = {"novos1": (0.7, 0.8), "novos2": (0.8, 0.9), "novos3": (0.9, 1.0)}
SORTEIOS = {"sorteio1": 1, "sorteio2": 2}
CAMPOS = ["ID Chamado", "TÍTULO", "CATEGORIA COMPLETA", "DESCRIÇÃO GLPI", "TÍTULO O.S.M.", "DESCRIÇÃO O.S.M."]


def texto_inteiro(r: dict) -> str:
    return "\n".join(x for x in (r["titulo"], r["descricao"], r["titulo_osm"], r["descricao_osm"]) if x)


def texto_abertura(r: dict) -> str:
    return "\n".join(x for x in (r["titulo"], so_pedido(r["descricao"]).strip()) if x)


def dividir(regs: list[dict], parte: str) -> tuple[list[int], list[int]]:
    """(treino, teste); `regs` ja em ordem de abertura."""
    n = len(regs)
    if parte in JANELAS:
        i, f = (int(n * x) for x in JANELAS[parte])
        return list(range(i)), list(range(i, f))
    h = [int(hashlib.md5(f"{SORTEIOS[parte]}|{ac.norm(texto_inteiro(r))}".encode()).hexdigest(), 16) % 1000 for r in regs]
    return [k for k in range(n) if h[k] >= 300], [k for k in range(n) if h[k] < 300]


def medida(z, p, c) -> dict:
    z, p, c = np.asarray(z, dtype=object), np.asarray(p, dtype=object), np.asarray(c, dtype=float)
    ok, prev, alta = p == z, np.array([familia(x) == rc.PREVENTIVA for x in z]), c >= 0.95
    r4 = lambda x: round(float(x), 4)  # noqa: E731
    return {"n": len(z), "acertos": int(ok.sum()), "acerto": r4(ok.mean()), "sem_preventivas": r4(ok[~prev].mean()),
            "f1_macro": r4(f1_score(z.astype(str), p.astype(str), average="macro", zero_division=0)),
            "conf95_parte": r4(alta.mean()), "conf95_acerto": r4(ok[alta].mean()) if alta.any() else None}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--credenciais", default=None)
    ap.add_argument("--parte", required=True, choices=[*JANELAS, *SORTEIOS])
    args = ap.parse_args()
    config = json.loads((pl.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    sh = pl.abrir_planilha(pl.id_planilha(config), args.credenciais)
    hist = pl.abrir_planilha(os.environ["HISTORICO_SPREADSHEET_ID"], args.credenciais)
    abertura = {ac.chave(r["ID Chamado"]): ac.data(r["DATA E HORA ABERTURA"])
                for r in ac.ler_colunas(hist, "Chamados GLPI", ["ID Chamado", "DATA E HORA ABERTURA"])}
    memoria = {ac.chave(m["id_chamado"]): m["categoria"] for m in mv.carregar_memoria_validada(sh, config["aba_principal"])}
    regs = []
    for r in ac.ler_colunas(sh, config["aba_principal"], CAMPOS):
        i, cat = ac.chave(r["ID Chamado"]), pl.normalizar_categoria(str(r["CATEGORIA COMPLETA"] or "").strip())
        if cat and r["TÍTULO"] and abertura.get(i):
            regs.append({"id": i, "titulo": str(r["TÍTULO"]), "descricao": str(r["DESCRIÇÃO GLPI"] or ""), "titulo_osm": str(r["TÍTULO O.S.M."] or ""),
                         "descricao_osm": str(r["DESCRIÇÃO O.S.M."] or ""), "categoria": memoria.get(i, cat), "validado": i in memoria, "abertura": abertura[i]})
    q = np.array([r["abertura"].timestamp() for r in regs])
    print("ORDEM " + json.dumps({"chamados": len(regs), "linhas_em_ordem_de_abertura": round(float((np.diff(q) >= 0).mean()), 4)}))
    regs = [regs[k] for k in np.argsort(q, kind="stable")]
    a, b = dividir(regs, args.parte)
    A, B, z = [regs[k] for k in a], [regs[k] for k in b], np.array([regs[k]["categoria"] for k in b], dtype=object)
    y = [r["categoria"] for r in A]
    print("PARTE " + json.dumps({"parte": args.parte, "treino": len(A), "teste": len(B), "categorias_teste": len(set(z))}))

    R = {}
    for nome, regras in (("hierarquico, abertura", True), ("hierarquico sem regras, abertura", False)):
        R[nome] = MotorHierarquico(regras).fit(A, y).predict_score(B)
    peso = int(config.get("memoria_validada", {}).get("peso_treino", 3))
    T, Y = mv.expandir_treino_com_memoria([texto_inteiro(r) for r in A], y,
                                          [{"texto": texto_inteiro(r), "categoria": r["categoria"]} for r in A if r["validado"]], peso=peso)
    clf, eh_lstm = cp.treinar_classificador(T, Y, verbose=0, lstm_config=config.get("modelo_ia", {}).get("lstm", {}))
    if not eh_lstm:
        raise SystemExit("o LSTM nao treinou; sem ele a comparacao nao vale.")
    R["LSTM, abertura"] = cp.predizer(clf, eh_lstm, [texto_abertura(r) for r in B])
    R["LSTM, texto inteiro"] = cp.predizer(clf, eh_lstm, [texto_inteiro(r) for r in B])

    for nome, (p, c) in R.items():
        print("MEDIDA " + json.dumps({"parte": args.parte, "motor": nome, **medida(z, p, c)}, ensure_ascii=False))
    novo, vivo = (np.asarray(R[k][0], dtype=object) == z for k in ("hierarquico, abertura", "LSTM, abertura"))
    print("PAR " + json.dumps({"parte": args.parte, "os_dois": int((novo & vivo).sum()), "so_o_novo": int((novo & ~vivo).sum()),
                               "so_o_lstm": int((vivo & ~novo).sum()), "nenhum": int((~novo & ~vivo).sum())}))
    n, hn, hv = Counter(z), Counter(z[novo]), Counter(z[vivo])
    for c in sorted(n, key=lambda k: -n[k]):
        print("CATEGORIA " + json.dumps([c, n[c], hn[c], hv[c]], ensure_ascii=False))
    print("modo=so leitura (nada gravado).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

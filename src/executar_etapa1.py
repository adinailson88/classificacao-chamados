#!/usr/bin/env python3
"""Etapa 1 do roteiro — classificação inicial PROGRESSIVA (turno a turno).

Cada execução processa só os chamados PENDENTES (coluna G vazia), em turnos de
15, até o limite --max-turnos por execução. Isso permite observar a evolução ao
longo do tempo (o workflow roda de tempos em tempos e a base vai sendo
classificada gradualmente). Segue o roteiro (etapas 3,4,6-16):

- classifica com o modelo de --modelo e marca _BAIXA_CONF no executor abaixo de 95%;
- grava G:J + fórmula de conferência K (=SE(G="";"";G=C), IA x original);
- APPEND nas abas LOG_TURNOS_CLASSIFICACAO, LOG_LINHA_A_LINHA, SNAPSHOT_ETAPA_1;
- atualiza EXPERIMENTO_CONFIG e METRICAS_EXPERIMENTO;
- todas as taxas/confianças são gravadas como FRAÇÃO 0-1 e formatadas como %.

Sem --aplicar = dry-run. Modelos no escopo: producao (LSTM+RF), baseline (TF-IDF) ou
hierarquico (src/motor_hierarquico.py). O agendamento usa hierarquico
desde 28/12/2026.
--ensaio N trata os N ultimos chamados como pendentes, sem gravar nada.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import planilha as pl  # noqa: E402
import classificador_producao as cp  # noqa: E402
import memoria_validada as mv  # noqa: E402
from tempo import agora_bahia  # noqa: E402

RAIZ = Path(__file__).resolve().parents[1]
CONFIG_PADRAO = RAIZ / "config_experimento.json"
DADOS = RAIZ / "dados"

COL_G, COL_J = 7, 10  # Classificação IA ... Criticidade


def git_info(args_):
    def run(cmd, env):
        v = os.getenv(env)
        if v:
            return v
        try:
            return subprocess.check_output(cmd, cwd=str(RAIZ), text=True).strip()
        except Exception:  # noqa: BLE001
            return ""
    return (run(["git", "rev-parse", "--abbrev-ref", "HEAD"], "GITHUB_REF_NAME"),
            run(["git", "rev-parse", "--short", "HEAD"], "GITHUB_SHA"))


def carregar_config(caminho: Path) -> dict[str, Any]:
    with caminho.open("r", encoding="utf-8") as f:
        return json.load(f)


def gravar_json(caminho: Path, dados: Any) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with caminho.open("w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)
        f.write("\n")


def cel(linha, idx) -> str:
    return str(linha[idx] or "").strip() if (idx is not None and idx < len(linha)) else ""


def normalizar_id(valor) -> str:
    """Normaliza IDs vindos do Sheets sem alterar o identificador lógico."""
    bruto = str(valor or "").strip()
    if not bruto:
        return ""
    try:
        return str(int(float(bruto)))
    except (TypeError, ValueError):
        return bruto


def validar_ids_antes_escrita(ws, lote: list[dict[str, Any]]) -> int:
    """Confirma que cada ``linha`` ainda contém o ``id`` lido no início do run.

    As colunas A:D são alimentadas por IMPORTRANGE e podem mudar de posição
    enquanto o modelo treina. G:J, por outro lado, são células literais. Sem
    este gate, uma inserção ou reordenação na origem pode gravar a previsão de
    um chamado sobre outro. A validação é repetida imediatamente antes da
    escrita e aborta todo o lote ao primeiro conjunto de divergências.
    """
    if not lote:
        return 0

    alvos = sorted({
        int(item["linha"]): normalizar_id(item.get("id"))
        for item in lote
    }.items())
    linha_ini, linha_fim = alvos[0][0], alvos[-1][0]
    bloco = pl.ler_valores(ws, f"A{linha_ini}:A{linha_fim}")

    divergencias = []
    for linha, id_esperado in alvos:
        off = linha - linha_ini
        atual = bloco[off][0] if off < len(bloco) and bloco[off] else ""
        id_atual = normalizar_id(atual)
        if id_atual != id_esperado:
            divergencias.append((linha, id_esperado, id_atual))

    if divergencias:
        amostra = "; ".join(
            f"linha {linha}: esperado={esperado or '(vazio)'}, atual={atual or '(vazio)'}"
            for linha, esperado, atual in divergencias[:10]
        )
        raise RuntimeError(
            "alinhamento linha_planilha x id_chamado mudou antes da escrita; "
            f"lote abortado ({len(divergencias)} divergencias). {amostra}"
        )
    return len(alvos)


def garantir_formula_k(ws, total: int) -> bool:
    """Garante que a coluna K (Comparação) tenha a fórmula `=SE(G="";"";G=C)`
    até a linha `total`+1. Retorna True se aplicou/estendeu, False se a
    cobertura já estava completa.

    Verifica a FÓRMULA (via value_render_option="FORMULA") da ÚLTIMA linha da
    faixa atual -- não o valor computado. Depois da 1a aplicação, K2 sempre
    tem uma fórmula, mas o VALOR computado dela é "" enquanto G2 estiver
    vazia; checar o valor (como esta função fazia antes) fazia a aplicação
    nunca mais rodar depois da 1a vez, e qualquer linha nova que entrasse na
    planilha depois disso ficava com K permanentemente em branco -- nenhuma
    fórmula, nem uma que resultasse em "" (incidente de 09/2026: a coluna G
    das linhas novas era escrita normalmente pelo fluxo de pendentes, mas K
    nunca acompanhava, porque o gatilho antigo já tinha disparado uma vez, há
    muito, para a linha 2).

    Reaplica a faixa inteira 2..total+1 sempre que a última linha ainda não
    tiver fórmula -- idempotente (recalcula o mesmo resultado onde já havia
    fórmula) e barato o bastante para não precisar descobrir onde a cobertura
    anterior termina.
    """
    ultima = ws.acell(f"K{total + 1}", value_render_option="FORMULA").value
    if ultima and str(ultima).startswith("="):
        return False
    formulas = [[f'=SE(G{r}="";"";G{r}=C{r})'] for r in range(2, total + 2)]
    ws.update(range_name=f"K2:K{total + 1}", values=formulas, value_input_option="USER_ENTERED")
    return True


def treinar_e_prever(modelo, textos_treino, cats_treino, textos_alvo, config=None):
    if modelo == "producao":
        lstm_config = (config or {}).get("modelo_ia", {}).get("lstm", {})
        clf, eh_lstm = cp.treinar_classificador(textos_treino, cats_treino, lstm_config=lstm_config)
        preds, confs = cp.predizer(clf, eh_lstm, textos_alvo)
        return preds, confs, eh_lstm
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    clf = Pipeline([
        ("tfidf", TfidfVectorizer(strip_accents="unicode", lowercase=True,
                                  ngram_range=(1, 2), min_df=1, max_features=30000)),
        ("clf", LogisticRegression(max_iter=1000, class_weight="balanced", solver="lbfgs")),
    ])
    clf.fit(textos_treino, cats_treino)
    probs = clf.predict_proba(textos_alvo)
    idx = probs.argmax(axis=1)
    return clf.classes_[idx], probs[np.arange(len(idx)), idx], False


def prever_hierarquico(elegiveis, fora, memoria, lote):
    """Treina sem os chamados de `fora`, para nao aprender a categoria que vai responder.

    Decisao humana vale mais que a categoria do GLPI. Le so titulo e descricao do pedido.
    """
    from motor_hierarquico import MotorHierarquico
    decidida = {int(m["linha_planilha"]): m["categoria"] for m in memoria}
    fora = {e["linha"] for e in fora}
    treino = [e for e in elegiveis if e["linha"] not in fora]
    motor = MotorHierarquico().fit(treino, [decidida.get(e["linha"], e["categoria_original"]) for e in treino])
    print(f"hierarquico: treino={len(treino)} | categorias={len(motor.modelo.classes_)} | regras={len(motor.regras)}")
    return motor.predict_score(lote)


def ler_cumulativo_turnos(sh, nome) -> tuple[int, int, int]:
    """Retorna (turnos_existentes, soma_processados, soma_true) do LOG_TURNOS."""
    try:
        ws = sh.worksheet(nome)
        vals = ws.get_all_values()
    except Exception:  # noqa: BLE001
        return 0, 0, 0
    linhas = vals[1:] if len(vals) > 1 else []
    soma_proc = soma_true = 0
    for r in linhas:
        try:
            soma_proc += int(r[4]); soma_true += int(r[5])
        except (IndexError, ValueError):
            pass
    return len(linhas), soma_proc, soma_true


def escrever_metricas_categoria(sh, abas, run_id, gerado) -> int:
    """Recalcula e grava METRICAS_POR_CATEGORIA (1 linha por categoria original).

    Lê o SNAPSHOT_ETAPA_1 (todas as linhas classificadas até agora) e agrega por
    `categoria_original`: qtd, concordância (IA==original), confiança média e a
    distribuição por faixa (<70 / 70-95 / >=95). Equivale ao LOG_TURNOS, mas por
    categoria, e é CUMULATIVA. (Roteiro, Etapa 37.)
    """
    from collections import defaultdict
    try:
        ws = sh.worksheet(abas["snapshot_etapa_1"])
        vals = ws.get_values("A:J", value_render_option="UNFORMATTED_VALUE")
    except Exception:  # noqa: BLE001
        return 0
    if len(vals) < 2:
        return 0
    # SNAPSHOT cols: 0 run_id,1 linha,2 id,3 categoria_original,4 categoria_ia,
    #                5 confianca,6 executor,7 criticidade,8 conferencia,9 data
    agg = defaultdict(lambda: {"n": 0, "true": 0, "soma": 0.0, "lo": 0, "mid": 0, "hi": 0})
    for r in vals[1:]:
        if len(r) < 9:
            continue
        cat = str(r[3]).strip()
        if not cat:
            continue
        try:
            conf = float(r[5])
        except (ValueError, TypeError):
            conf = 0.0
        d = agg[cat]
        d["n"] += 1
        d["true"] += int(str(r[8]).strip().lower() in ("true", "verdadeiro", "sim"))
        d["soma"] += conf
        if conf >= 0.95:
            d["hi"] += 1
        elif conf >= 0.70:
            d["mid"] += 1
        else:
            d["lo"] += 1

    linhas = []
    for cat, d in sorted(agg.items(), key=lambda kv: -kv[1]["n"]):
        n = d["n"]
        linhas.append([run_id, cat, n, d["true"], n - d["true"],
                       round(d["true"] / n, 4), round(d["soma"] / n, 4),
                       d["lo"], d["mid"], d["hi"], gerado])
    cab = ["run_id", "categoria", "qtd_classificados", "qtd_true", "qtd_false",
           "taxa_concordancia", "confianca_media", "qtd_abaixo_70", "qtd_70_95",
           "qtd_acima_95", "atualizado_em"]
    pl.escrever_aba(sh, abas["metricas_por_categoria"], cab, linhas,
                    colunas_percentuais=[6, 7])
    return len(linhas)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Etapa 1 progressiva (turnos de 15).")
    p.add_argument("--config", type=Path, default=CONFIG_PADRAO)
    p.add_argument("--credenciais", default=None)
    p.add_argument("--modelo", choices=["producao", "baseline", "hierarquico"], default="producao")
    p.add_argument("--tamanho-turno", type=int, default=15)
    p.add_argument("--max-turnos", type=int, default=40, help="Turnos por execução (0=todos).")
    p.add_argument("--aplicar", action="store_true")
    p.add_argument("--ensaio", type=int, default=0,
                   help="Trata os N ultimos chamados como pendentes; nunca grava.")
    args = p.parse_args()
    if args.ensaio and args.aplicar:
        p.error("--ensaio nao pode ser usado com --aplicar")
    return args


def main() -> int:
    args = parse_args()
    config = carregar_config(args.config)
    aba = config["aba_principal"]
    abas = config["abas_experimento"]
    lim = config.get("classificacao", {})
    lim_baixa = float(lim.get("limiar_confianca_baixa", 0.7))
    lim_alta = float(lim.get("limiar_alta_confianca", 0.95))
    run_id = config.get("run_id", "")
    gerado = agora_bahia()
    tam = args.tamanho_turno

    try:
        sh = pl.abrir_planilha(pl.id_planilha(config), args.credenciais)
        ws = sh.worksheet(aba)
        valores = pl.ler_valores(ws, config["range_leitura"])
    except FileNotFoundError as e:
        print(str(e), file=sys.stderr); return 2
    except Exception as e:  # noqa: BLE001
        print(f"Falha ao acessar a planilha: {type(e).__name__}: {e}", file=sys.stderr); return 1

    cab = valores[0] if valores else []
    norm = lambda s: " ".join(str(s or "").split()).casefold()  # noqa: E731
    idx = {norm(n): i for i, n in enumerate(cab)}
    i_id, i_tit, i_cat = idx.get(norm("ID Chamado")), idx.get(norm("TÍTULO")), idx.get(norm("CATEGORIA COMPLETA"))
    i_dg, i_to, i_do = idx.get(norm("DESCRIÇÃO GLPI")), idx.get(norm("TÍTULO O.S.M.")), idx.get(norm("DESCRIÇÃO O.S.M."))
    i_cls, i_conf = idx.get(norm("Classificação IA")), idx.get(norm("CONFERÊNCIA"))

    elegiveis, pendentes = [], []
    for pos, linha in enumerate(valores[1:], start=2):
        cat = pl.normalizar_categoria(cel(linha, i_cat))
        texto = "\n".join(c for c in [cel(linha, i_tit), cel(linha, i_dg),
                                      cel(linha, i_to), cel(linha, i_do)] if c)
        if not (cat and texto):
            continue
        reg = {"linha": pos, "id": cel(linha, i_id), "titulo": cel(linha, i_tit),
               "descricao": cel(linha, i_dg), "categoria_original": cat, "texto": texto,
               "conferido": cel(linha, i_conf).upper() in {"TRUE", "VERDADEIRO", "SIM"}}
        elegiveis.append(reg)
        if not cel(linha, i_cls) and not reg["conferido"]:
            pendentes.append(reg)

    if args.ensaio:
        pendentes = elegiveis[-args.ensaio:]

    total = len(valores) - 1
    print(f"run_id={run_id} | total={total} | elegiveis={len(elegiveis)} | pendentes={len(pendentes)} | modelo={args.modelo}")

    if not pendentes:
        print("Etapa 1 concluída (0 pendentes).")
        return 0

    if len(elegiveis) < 2:
        print("Informação insuficiente para verificar."); return 1

    # Lote desta execução
    n_lote = len(pendentes) if args.max_turnos <= 0 else min(len(pendentes), args.max_turnos * tam)
    lote = pendentes[:n_lote]

    memoria_cfg = config.get("memoria_validada", {})
    memoria = []
    if memoria_cfg.get("habilitada", True):
        memoria = mv.carregar_memoria_validada(sh, abas["validacao_humana"])
    resumo_mem = mv.resumir_memoria(memoria)
    peso_mem = int(memoria_cfg.get("peso_treino", 3))
    textos_treino, cats_treino = mv.expandir_treino_com_memoria(
        [e["texto"] for e in elegiveis],
        [e["categoria_original"] for e in elegiveis],
        memoria,
        peso=peso_mem,
    )
    print(f"memoria_validada={resumo_mem['exemplos_validados']} | "
          f"categorias_memoria={resumo_mem['categorias_validadas']} | peso={peso_mem}")

    # Treina na base rotulada (todos elegíveis) e prediz só o lote
    print("treinando modelo...")
    hierarquico = args.modelo == "hierarquico"
    if hierarquico:
        import motor_hierarquico as mh
        eh_lstm, nome_modelo = False, mh.NOME
        preds, confs = prever_hierarquico(elegiveis, pendentes, memoria, lote)
    else:
        preds, confs, eh_lstm = treinar_e_prever(
            args.modelo, textos_treino, cats_treino, [e["texto"] for e in lote], config=config)
        nome_modelo = ("LSTM_Bidirecional" if eh_lstm else
                       ("RandomForest_Fallback" if args.modelo == "producao" else "Baseline_TFIDF_LogReg"))

    for e, p, c in zip(lote, preds, confs):
        conf = round(float(c), 4)
        e["categoria_ia"] = str(p)
        e["confianca"] = conf
        e["executor"] = mh.nome_executor(conf) if hierarquico else cp.nome_executor(conf, eh_lstm)
        e["faixa"] = cp.faixa_confianca(conf)
        e["criticidade"] = cp.estimar_criticidade(e["texto"])
        e["conf_ia"] = (e["categoria_ia"] == e["categoria_original"])

    prev_turnos, acum_proc, acum_true = (0, 0, 0)
    if args.aplicar:
        prev_turnos, acum_proc, acum_true = ler_cumulativo_turnos(sh, abas["log_turnos_classificacao"])

    # Monta turnos (fração 0-1 nas taxas)
    turnos = []
    for k, ini in enumerate(range(0, len(lote), tam)):
        bloco = lote[ini:ini + tam]
        n = len(bloco)
        nt = sum(1 for e in bloco if e["conf_ia"])
        acum_proc += n; acum_true += nt
        cfs = [e["confianca"] for e in bloco]
        turnos.append([
            run_id, prev_turnos + k + 1, bloco[0]["linha"], bloco[-1]["linha"], n, nt, n - nt,
            round(nt / n, 4), round(acum_true / acum_proc, 4),
            round(float(np.mean(cfs)), 4), round(float(np.min(cfs)), 4), round(float(np.max(cfs)), 4),
            sum(1 for e in bloco if e["faixa"] == "abaixo_70"),
            sum(1 for e in bloco if e["faixa"] == "entre_70_95"),
            sum(1 for e in bloco if e["faixa"] == "acima_95"),
            mh.EXECUTOR if hierarquico else ("LSTM" if eh_lstm else "RF_Fallback"), gerado,
        ])

    n_true_lote = sum(1 for e in lote if e["conf_ia"])
    print(f"lote={len(lote)} | turnos_neste_run={len(turnos)} | "
          f"concordancia_lote={round(100.0*n_true_lote/len(lote),2)}% | "
          f"concordancia_acumulada={round(100.0*acum_true/acum_proc,2)}%")

    gravar_json(DADOS / "etapa1_ultimo_lote.json",
                {"run_id": run_id, "gerado_em": gerado, "modelo": nome_modelo,
                 "lote": len(lote), "concordancia_acumulada": round(acum_true / acum_proc, 4)})

    if not args.aplicar:
        print("modo=dry-run (nada gravado na planilha)")
        return 0

    # G:J em lote (% em H)
    ids_confirmados = validar_ids_antes_escrita(ws, lote)
    print(f"gate_alinhamento_id=ok | ids_confirmados={ids_confirmados}")
    linhas_gj = [{"linha": e["linha"],
                  "valores": [e["categoria_ia"], e["confianca"], e["executor"], e["criticidade"]]}
                 for e in lote]
    pl.exportar_lote_gj(ws, linhas_gj, col_inicio=COL_G, col_fim=COL_J)

    # Fórmula de conferência K: cobertura até `total`, self-healing (ver
    # garantir_formula_k -- corrige o gap que deixava linhas novas sem K).
    try:
        if garantir_formula_k(ws, total):
            print("fórmula de conferência K aplicada/estendida.")
    except Exception as e:  # noqa: BLE001
        print(f"aviso: não consegui aplicar a fórmula K ({e})", file=sys.stderr)

    # APPEND LOG_TURNOS (taxas col 8,9 e confianças 10,11,12 como %)
    cab_t = ["run_id", "turno", "linha_inicial", "linha_final", "qtd_processados", "qtd_true",
             "qtd_false", "taxa_concordancia", "concordancia_acumulada", "confianca_media",
             "confianca_min", "confianca_max", "qtd_abaixo_70", "qtd_70_95", "qtd_acima_95",
             "executor", "data_hora"]
    pl.append_aba(sh, abas["log_turnos_classificacao"], cab_t, turnos,
                  colunas_percentuais=[8, 9, 10, 11, 12])

    # APPEND LOG_LINHA_A_LINHA (confianca col 11 como %)
    cab_l = ["run_id", "etapa", "turno", "linha_planilha", "id_chamado", "titulo", "data_abertura",
             "categoria_original", "categoria_ia", "conferencia", "confianca", "executor",
             "criticidade", "data_hora"]
    linhas_l = []
    for k, ini in enumerate(range(0, len(lote), tam)):
        for e in lote[ini:ini + tam]:
            linhas_l.append([run_id, 1, prev_turnos + k + 1, e["linha"], e["id"], e["titulo"][:200],
                             "", e["categoria_original"], e["categoria_ia"], str(e["conf_ia"]),
                             e["confianca"], e["executor"], e["criticidade"], gerado])
    pl.append_aba(sh, abas["log_linha_a_linha"], cab_l, linhas_l, colunas_percentuais=[11])

    # APPEND SNAPSHOT_ETAPA_1 (confianca col 6 como %)
    cab_s = ["run_id", "linha_planilha", "id_chamado", "categoria_original", "categoria_ia_etapa_1",
             "confianca_etapa_1", "executor_etapa_1", "criticidade_etapa_1", "conferencia_etapa_1", "data_snapshot"]
    linhas_s = [[run_id, e["linha"], e["id"], e["categoria_original"], e["categoria_ia"],
                 e["confianca"], e["executor"], e["criticidade"], str(e["conf_ia"]), gerado] for e in lote]
    pl.append_aba(sh, abas["snapshot_etapa_1"], cab_s, linhas_s, colunas_percentuais=[6])

    # EXPERIMENTO_CONFIG (uma vez)
    try:
        ws_cfg = sh.worksheet(abas["config"])
        cfg_vazia = not ws_cfg.acell("A1").value
    except Exception:  # noqa: BLE001
        cfg_vazia = True
    if cfg_vazia:
        branch, commit = git_info(args)
        pl.escrever_aba(sh, abas["config"], ["campo", "valor"], [
            ["run_id", run_id], ["data_inicio", gerado],
            ["aba_principal", aba], ["total_chamados", total], ["total_elegiveis", len(elegiveis)],
            ["tamanho_turno", tam], ["limiar_confianca_baixa", lim_baixa],
            ["limiar_alta_confianca", lim_alta], ["modelo", nome_modelo], ["branch", branch],
            ["commit", commit], ["observacoes", "Etapa 1 progressiva; concordancia = IA x original (col C)."],
            ["responsavel", "classificacao-bot (conta de servico)"]])

    # METRICAS_EXPERIMENTO (acumulada global + faixa/executor do último lote)
    met = [["concordancia_acumulada_global", round(acum_true / acum_proc, 4)],
           ["processados_acumulado", acum_proc],
           ["pendentes_restantes", len(pendentes) - len(lote)],
           ["modelo", nome_modelo], ["atualizado_em", gerado]]
    for fx in ("acima_95", "entre_70_95", "abaixo_70"):
        sub = [e for e in lote if e["faixa"] == fx]
        if sub:
            tt = sum(1 for e in sub if e["conf_ia"])
            met.append([f"ultimo_lote_faixa_{fx}_qtd", len(sub)])
            met.append([f"ultimo_lote_faixa_{fx}_concordancia", round(tt / len(sub), 4)])
    pl.escrever_aba(sh, abas["metricas"], ["metrica", "valor"], met)

    # METRICAS_POR_CATEGORIA (cumulativa, lida do SNAPSHOT) — Etapa 37.
    n_cat = escrever_metricas_categoria(sh, abas, run_id, gerado)

    print(f"OK: {len(lote)} classificados | restam {len(pendentes) - len(lote)} pendentes | "
          f"abas atualizadas (turnos/linha/snapshot/config/metricas + {n_cat} categorias).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Assistente de triagem: categoria, local, ordem de servico e composicao.

Le o chamado (titulo e descricao) e devolve sugestoes com confianca calibrada.
Aprende com o historico chamado -> ordem -> itens. Sem API externa.

  avaliar   treina no passado, mede nos chamados mais recentes, so imprime agregados
  sugerir   treina em tudo e escreve sugestoes dos chamados abertos (exige --aplicar)

Nunca escreve nas planilhas de origem. O repositorio e publico: o log so mostra
contagens e metricas, nunca texto de chamado, nome ou numero.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.pipeline import make_union
from sklearn.preprocessing import normalize
from sklearn.svm import LinearSVC

sys.path.insert(0, str(Path(__file__).resolve().parent))
import planilha  # noqa: E402

ABERTOS = ("novo", "processando", "em atendimento", "pendente")
POSTO = "postos de trabalho"
# Contrato vigente: preco da tabela x (1 - desconto) x (1 + BDI da categoria).
BDI = {"materiais": 0.20, "servicos": 0.29}
RISCOS = {
    "Risco elétrico": r"choque|curto circuito|curto-circuito|faisca|fio(?:s)? (?:solto|exposto|desencapado)|cheiro de queimado|pegando fogo|superaquec",
    "Risco estrutural": r"desab|rachadura|trinca|caindo|cedendo|risco de queda|despenc",
    "Gás ou incêndio": r"vazamento de gas|cheiro de gas|incendio|extintor vencido|fumaca",
    "Água em excesso": r"alag|inunda|transbord|cano estour|vazamento (?:grande|intenso|forte)",
    "Pessoa presa": r"pres[oa]s? no elevador|elevador parado com",
}


# ---------------------------------------------------------------- utilidades
def norm(texto: Any) -> str:
    t = unicodedata.normalize("NFKD", str(texto or "").lower())
    t = t.encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def norm_item(texto: Any) -> str:
    """Descricao de composicao sem o sufixo de versao (AF_11/2017)."""
    return norm(re.sub(r"\baf_\d+/\d+(_\w+)?", " ", str(texto or ""), flags=re.I))


def chave(valor: Any) -> str:
    return re.sub(r"\.0$", "", str(valor if valor is not None else "").strip())


def numero(valor: Any) -> float:
    if isinstance(valor, (int, float)) and not isinstance(valor, bool):
        return float(valor)
    t = re.sub(r"[^\d,.\-]", "", str(valor or ""))
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return float("nan")


def data(valor: Any) -> datetime | None:
    if isinstance(valor, (int, float)) and valor > 0:
        return datetime(1899, 12, 30) + timedelta(days=float(valor))
    for f in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(valor).strip(), f)
        except ValueError:
            continue
    return None


def riscos(texto: str) -> list[str]:
    t = norm(texto)
    return [nome for nome, padrao in RISCOS.items() if re.search(padrao, t)]


# ------------------------------------------------------------------- leitura
def ler_colunas(sh, aba: str, nomes: list[str]) -> list[dict[str, Any]]:
    """Le so as colunas pedidas, pelo cabecalho. Nome de requisitante nao entra."""
    ws = planilha._com_retry(lambda: sh.worksheet(aba), rotulo=f"abrir {aba}")
    # Maiusculas e acentos variam entre as tabelas de preco.
    cab = [norm(c) for c in planilha._com_retry(lambda: ws.row_values(1), rotulo=f"cabecalho {aba}")]
    faltam = [n for n in nomes if norm(n) not in cab]
    if faltam:
        raise RuntimeError(f"{aba}: colunas ausentes {faltam}")
    letras = [planilha._coluna_letra(cab.index(norm(n)) + 1) for n in nomes]
    blocos = planilha._com_retry(
        lambda: ws.batch_get([f"{c}2:{c}" for c in letras], value_render_option="UNFORMATTED_VALUE"),
        rotulo=f"ler {aba}")
    cols = [[(r[0] if r else "") for r in b] for b in blocos]
    n = max((len(c) for c in cols), default=0)
    return [{k: (c[i] if i < len(c) else "") for k, c in zip(nomes, cols)} for i in range(n)]


def montar_chamados(glpi: list[dict], esqueleto: list[dict]) -> list[dict]:
    extra = {chave(r["ID Chamado"]): r for r in esqueleto}
    saida, vistos = [], set()
    for r in glpi:
        i, quando = chave(r["ID Chamado"]), data(r["DATA E HORA ABERTURA"])
        if not i or i in vistos or quando is None:
            continue
        vistos.add(i)
        e = extra.get(i, {})
        cat = str(e.get("CATEGORIA CORRETA MANUAL") or e.get("CATEGORIA COMPLETA") or r["CATEGORIA COMPLETA"] or "").strip()
        titulo = norm(e.get("TÍTULO") or r["TÍTULO"])
        saida.append({
            "id": i, "data": quando, "status": norm(r["STATUS"]), "titulo": titulo,
            "titulo_original": str(e.get("TÍTULO") or r["TÍTULO"] or "").strip(),
            "descricao": norm(e.get("DESCRIÇÃO GLPI"))[:1500], "categoria": cat,
            "categoria_glpi": str(e.get("CATEGORIA COMPLETA") or r["CATEGORIA COMPLETA"] or "").strip(),
            "campus": str(r["CAMPUS"] or "").strip(), "local": str(r["LOCALIZAÇÃO COMPLETA"] or "").strip(),
        })
    return sorted(saida, key=lambda c: (c["data"], c["id"]))


def montar_itens(itens: list[dict]) -> dict[str, dict[str, dict]]:
    """chamado -> {descricao normalizada: {qtd, unidade}}; sem postos de trabalho."""
    saida: dict[str, dict[str, dict]] = defaultdict(dict)
    for r in itens:
        d, q = norm_item(r["Descrição"]), numero(r["Qtd"])
        if len(d) < 4 or norm(r["Categoria Licitação"]) == POSTO:
            continue
        atual = saida[chave(r["ID Chamado"])].setdefault(d, {"qtd": 0.0, "unidade": str(r["Unidade"]).strip().upper()})
        atual["qtd"] += 0.0 if np.isnan(q) else q
    return dict(saida)


def montar_catalogo(linhas: list[dict]) -> dict[str, dict]:
    """descricao normalizada -> composicao vigente. Habilitada vence a nao habilitada."""
    cat: dict[str, dict] = {}
    for r in linhas:
        d = norm_item(r["DESCRICAO DA COMPOSICAO"])
        if len(d) < 4:
            continue
        novo = {"codigo": str(r["ITEM"]).strip(), "descricao": str(r["DESCRICAO DA COMPOSICAO"]).strip(),
                "unidade": str(r["UNIDADE"]).strip().upper(), "habilitado": norm(r["Habilitado"]) == "sim",
                "preco": preco_contrato(r)}
        if d not in cat or (novo["habilitado"] and not cat[d]["habilitado"]):
            cat[d] = novo
    return cat


def preco_contrato(r: dict) -> float:
    desconto = numero(r["DESCONTO OFERTADO DA CATEGORIA"])
    desconto = desconto / 100 if desconto > 1 else desconto
    bdi = BDI.get(norm(r["CATEGORIA"]), float("nan"))
    return numero(r["preco_tabela"]) * (1 - desconto) * (1 + bdi)


# ------------------------------------------------------------------- modelos
def vetorizador():
    return make_union(
        TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True),
        TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=3, sublinear_tf=True, max_features=150_000))


def texto_modelo(c: dict, com_descricao: bool = True) -> str:
    # O titulo entra duas vezes: e curto e mais direto que a descricao.
    return f"{c['titulo']} {c['titulo']} {c['descricao']}" if com_descricao else c["titulo"]


class Classificador:
    """LinearSVC com a margem convertida em chance de acerto, medida em dado recente."""

    def __init__(self, C: float = 0.5):
        self.C, self.calibrador = C, None

    def treinar(self, X, y) -> "Classificador":
        self.modelo = LinearSVC(C=self.C).fit(X, y)
        return self

    def _ordem(self, X):
        D = self.modelo.decision_function(X)
        if D.ndim == 1:
            D = np.c_[-D, D]
        o = np.argsort(-D, axis=1)
        linhas = np.arange(len(o))
        return self.modelo.classes_[o], D[linhas, o[:, 0]] - D[linhas, o[:, 1]]

    def distribuicao(self, X) -> list[dict[str, float]]:
        """Peso relativo de cada classe; serve para combinar, nao como confianca."""
        D = self.modelo.decision_function(X)
        if D.ndim == 1:
            D = np.c_[-D, D]
        E = np.exp(3 * (D - D.max(axis=1, keepdims=True)))
        E /= E.sum(axis=1, keepdims=True)
        return [dict(zip(self.modelo.classes_, map(float, e))) for e in E]

    def calibrar(self, X, y) -> "Classificador":
        classes, margem = self._ordem(X)
        self.calibrador = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=0.99)
        self.calibrador.fit(margem, (classes[:, 0] == np.asarray(y)).astype(float))
        return self

    def prever(self, X):
        classes, margem = self._ordem(X)
        return classes, self.calibrador.predict(margem) if self.calibrador is not None else margem


class SugestorItens:
    """Itens das ordens de chamados parecidos, com reforco das categorias previstas.

    O chamado novo entra so com titulo e descricao. O resumo da ordem enriquece
    apenas os chamados antigos, onde ele ja existe.
    """

    def __init__(self, vizinhos: int = 15, decaimento: float = 0.6, peso_cat_vizinho: float = 0.2, peso_cat_item: float = 1.0):
        self.k, self.dec, self.wv, self.wi = vizinhos, decaimento, peso_cat_vizinho, peso_cat_item
        self.calibrador: IsotonicRegression | None = None

    def treinar(self, chamados: list[dict], itens: dict[str, dict[str, dict]], resumos: dict[str, str]) -> "SugestorItens":
        self.base = [c for c in chamados if itens.get(c["id"])]
        self.itens = {c["id"]: itens[c["id"]] for c in self.base}
        docs = [f"{c['titulo']} {resumos.get(c['id'], '')}" for c in self.base]
        self.vets = [TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True),
                     TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=2, sublinear_tf=True)]
        self.mats = [v.fit_transform(docs) for v in self.vets]
        self.datas = np.array([c["data"].timestamp() for c in self.base])
        cont: dict[str, Counter] = defaultdict(Counter)
        self.qtds: dict[str, list[float]] = defaultdict(list)
        for c in self.base:
            cont[c["categoria"]].update(self.itens[c["id"]].keys())
            for d, v in self.itens[c["id"]].items():
                if v["qtd"] > 0:
                    self.qtds[d].append(v["qtd"])
        self.freq = {k: {d: v / sum(x.values()) for d, v in x.items()} for k, x in cont.items()}
        return self

    def sugerir(self, chamado: dict, cats: dict[str, float], hoje: datetime, n: int = 10):
        """Devolve [(descricao, pontos, quantidade)], vizinhos e forca do conjunto."""
        sim = sum(0.5 * np.asarray((m @ v.transform([chamado["titulo"]]).T).todense()).ravel()
                  for v, m in zip(self.vets, self.mats))
        idade = np.maximum(hoje.timestamp() - self.datas, 0) / (365 * 86400)
        prob = np.array([cats.get(c["categoria"], 0.0) for c in self.base])
        peso = (sim + self.wv * prob) * np.exp(-self.dec * idade)
        topo = np.argsort(-peso)[: self.k]
        pontos: Counter = Counter()
        for a in topo:
            seus = self.itens[self.base[a]["id"]]
            for d in seus:
                pontos[d] += peso[a] / len(seus) ** 0.3
        maior = max(pontos.values(), default=0) or 1.0
        pontos = Counter({d: v / maior for d, v in pontos.items()})
        for cat, pr in sorted(cats.items(), key=lambda kv: -kv[1])[:3]:
            for d, f in self.freq.get(cat, {}).items():
                pontos[d] += self.wi * pr * f
        saida = []
        for d, p in pontos.most_common(n):
            perto = [self.itens[self.base[a]["id"]][d]["qtd"] for a in topo if d in self.itens[self.base[a]["id"]]]
            q = [x for x in perto if x > 0] or self.qtds.get(d) or [1.0]
            saida.append((d, float(p), float(np.median(q))))
        parecidos = [self.base[a]["id"] for a in np.argsort(-sim)[:3] if sim[a] > 0.2]
        return saida, parecidos, float(peso[topo[:3]].mean()) if len(topo) else 0.0

    def calibrar(self, forcas: list[float], certos: list[bool]) -> "SugestorItens":
        self.calibrador = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=0.99).fit(forcas, np.array(certos, float))
        return self


def testar_itens(sug: SugestorItens, chamados: list[dict], itens: dict, probs: list[dict[str, float]]):
    """(algum certo, cobertura, forca) dos chamados que de fato viraram ordem."""
    algum, cobertura, forca = [], [], []
    for c, pr in zip(chamados, probs):
        if not itens.get(c["id"]):
            continue
        s, _, f = sug.sugerir(c, pr, c["data"])
        certo, dado = set(itens[c["id"]]), {d for d, _, _ in s}
        algum.append(bool(certo & dado)); cobertura.append(len(certo & dado) / len(certo)); forca.append(f)
    return np.array(algum), np.array(cobertura), np.array(forca)


# ----------------------------------------------------------------- avaliacao
def _faixas(ok: np.ndarray, conf: np.ndarray) -> str:
    partes = []
    for corte in (0.95, 0.90, 0.80):
        m = conf >= corte
        partes.append(f">={corte:.2f}: {m.mean():.1%} dos chamados, acerto {ok[m].mean():.1%}" if m.any() else f">={corte:.2f}: nenhum")
    return " | ".join(partes)


def ajustar(passado: list[dict], itens: dict, ordens: set[str], resumos: dict[str, str], com_descricao: bool = True,
            fracao_calibracao: float = 0.12) -> dict[str, Any]:
    """Calibra com o modelo do passado sobre a janela final e depois treina em tudo."""
    corte = len(passado) - max(1, int(len(passado) * fracao_calibracao))
    antes, janela = passado[:corte], passado[corte:]
    vet = vetorizador()
    X = vet.fit_transform([texto_modelo(c, com_descricao) for c in antes])
    J = vet.transform([texto_modelo(c, com_descricao) for c in janela])
    calib = {f: Classificador().treinar(X, [c[f] for c in antes]).calibrar(J, [c[f] for c in janela])
             for f in ("categoria", "campus", "local")}
    piloto = SugestorItens().treinar(antes, itens, resumos)
    algum, _, forca = testar_itens(piloto, janela, itens, calib["categoria"].distribuicao(J))
    vet = vetorizador()
    X = vet.fit_transform([texto_modelo(c, com_descricao) for c in passado])
    modelos = {}
    for f, piloto_f in calib.items():
        modelos[f] = Classificador().treinar(X, [c[f] for c in passado])
        modelos[f].calibrador = piloto_f.calibrador
    yo = np.array([c["id"] in ordens for c in passado], int)
    sug = SugestorItens().treinar(passado, itens, resumos)
    if len(algum) > 1:
        sug.calibrar(list(forca), list(algum))
    return {"vet": vet, "com_descricao": com_descricao, **modelos, "itens": sug,
            "ordem": LogisticRegression(C=2, max_iter=600).fit(X, yo)}


def avaliar(chamados: list[dict], itens: dict, ordens: set[str], resumos: dict[str, str], com_descricao: bool) -> dict[str, float]:
    b = int(len(chamados) * 0.8)
    passado, teste = chamados[:b], chamados[b:]
    print(f"\n== descricao={'sim' if com_descricao else 'nao'} | passado={b} teste={len(teste)} desde {teste[0]['data']:%d/%m/%Y}")
    m = ajustar(passado, itens, ordens, resumos, com_descricao)
    T = m["vet"].transform([texto_modelo(c, com_descricao) for c in teste])
    res: dict[str, float] = {}
    for campo in ("categoria", "campus", "local"):
        ye = [c[campo] for c in teste]
        classes, conf = m[campo].prever(T)
        ok = classes[:, 0] == np.array(ye)
        tres = np.mean([y in classes[i, :3] for i, y in enumerate(ye)])
        base = np.mean(np.array(ye) == Counter(c[campo] for c in passado).most_common(1)[0][0])
        res[campo] = float(ok.mean())
        print(f"{campo}: acerto={ok.mean():.1%} top3={tres:.1%} sempre_a_mais_comum={base:.1%}\n    {_faixas(ok, conf)}")
    ye = np.array([c["id"] in ordens for c in teste], int)
    p = m["ordem"].predict_proba(T)[:, 1]
    res["ordem_auc"] = float(roc_auc_score(ye, p))
    print(f"vira ordem: taxa={ye.mean():.1%} AUC={res['ordem_auc']:.3f} precisao_media={average_precision_score(ye, p):.3f}")
    algum, cob, forca = testar_itens(m["itens"], teste, itens, m["categoria"].distribuicao(T))
    res["itens_algum"], res["itens_cobertura"] = float(algum.mean()), float(cob.mean())
    o = np.argsort(-forca)[: max(1, len(forca) // 4)]
    print(f"itens (10 sugestoes, {len(algum)} chamados com ordem): algum_certo={algum.mean():.1%} cobertura={cob.mean():.1%} "
          f"| 25% de maior forca: algum_certo={algum[o].mean():.1%} cobertura={cob[o].mean():.1%}")
    if m["itens"].calibrador is not None:
        print("    " + _faixas(algum, m["itens"].calibrador.predict(forca)))
    return res


# ------------------------------------------------------------------ sugestoes
CAB_CHAMADOS = ["ID Chamado", "Aberto em", "Título", "Categoria atual", "Categoria sugerida", "Confiança da categoria",
                "Local atual", "Local sugerido", "Confiança do local", "Chance de virar ordem", "Chance de algum item servir", "Alertas",
                "Chamados parecidos com ordem"]
CAB_ITENS = ["ID Chamado", "Posição", "Código", "Composição", "Unidade", "Quantidade típica", "Preço unitário",
             "Total estimado", "Habilitada", "Força da sugestão"]


def repetidos(c: dict, x, abertos: list[dict], Xa, limiar: float = 0.75) -> list[str]:
    sim = np.asarray((Xa @ x.T).todense()).ravel()
    return [o["id"] for o, s in zip(abertos, sim) if o["id"] != c["id"] and o["local"] == c["local"] and s >= limiar]


def sugerir(chamados: list[dict], itens: dict, ordens: set[str], resumos: dict[str, str], catalogo: dict[str, dict]):
    abertos = [c for c in chamados if c["status"].startswith(ABERTOS)]
    if not abertos:
        return [], []
    m = ajustar([c for c in chamados if not c["status"].startswith(ABERTOS)], itens, ordens, resumos)
    T = m["vet"].transform([texto_modelo(c) for c in abertos])
    (cats, conf_c), (locs, conf_l) = m["categoria"].prever(T), m["local"].prever(T)
    dist, chance, Tn = m["categoria"].distribuicao(T), m["ordem"].predict_proba(T)[:, 1], normalize(T)
    sug, hoje, linhas, comp = m["itens"], datetime.now(), [], []
    for i, c in enumerate(abertos):
        cat, cc, loc, cl = cats[i, 0], float(conf_c[i]), locs[i, 0], float(conf_l[i])
        alertas = riscos(f"{c['titulo']} {c['descricao']}")
        if cat != c["categoria_glpi"] and cc >= 0.90:
            alertas.append("Conferir categoria")
        if loc != c["local"] and cl >= 0.90 and not c["local"].startswith(loc):
            alertas.append("Conferir local")
        iguais = repetidos(c, Tn[i], abertos, Tn)
        if iguais:
            alertas.append("Possível repetido de " + ", ".join(iguais[:3]))
        s, parecidos, forca = sug.sugerir(c, dist[i], hoje)
        chance_item = float(sug.calibrador.predict([forca])[0]) if sug.calibrador is not None else ""
        linhas.append([c["id"], c["data"].strftime("%d/%m/%Y"), c["titulo_original"], c["categoria_glpi"], cat, round(cc, 3),
                       c["local"], loc, round(cl, 3), round(float(chance[i]), 3),
                       round(chance_item, 3) if chance_item != "" else "", "; ".join(alertas), ", ".join(parecidos)])
        for pos, (d, pontos, qtd) in enumerate(s, 1):
            v = catalogo.get(d)
            tem = bool(v) and not np.isnan(v["preco"])
            comp.append([c["id"], pos, v["codigo"] if v else "", v["descricao"] if v else d, v["unidade"] if v else "",
                         round(qtd, 2), round(v["preco"], 2) if tem else "", round(v["preco"] * qtd, 2) if tem else "",
                         ("Sim" if v["habilitado"] else "Não") if v else "Fora da tabela atual", round(pontos, 3)])
    return linhas, comp


# ----------------------------------------------------------------- principal
def carregar(config: dict, credenciais: str | None):
    hist_id, orc_id = os.environ.get("HISTORICO_SPREADSHEET_ID", ""), os.environ.get("ORCAMENTO_SPREADSHEET_ID", "")
    if not hist_id or not orc_id:
        raise RuntimeError("defina HISTORICO_SPREADSHEET_ID e ORCAMENTO_SPREADSHEET_ID")
    esq = planilha.abrir_planilha(planilha.id_planilha(config), credenciais)
    hist, orc = planilha.abrir_planilha(hist_id, credenciais), planilha.abrir_planilha(orc_id, credenciais)
    esqueleto = ler_colunas(esq, config["aba_principal"], ["ID Chamado", "TÍTULO", "CATEGORIA COMPLETA", "DESCRIÇÃO GLPI", "CATEGORIA CORRETA MANUAL"])
    glpi = ler_colunas(hist, "Chamados GLPI", ["ID Chamado", "TÍTULO", "DATA E HORA ABERTURA", "STATUS", "CAMPUS", "LOCALIZAÇÃO COMPLETA", "CATEGORIA COMPLETA"])
    ordens = ler_colunas(hist, "Ordens de Serviços", ["OS", "Chamado vinculado", "Resumo"])
    itens = ler_colunas(hist, "Itens", ["Categoria Licitação", "Descrição", "Qtd", "Unidade", "ID Chamado"])
    linhas = []
    for aba in ("SINAPI", "ORSE", "SICRO", "OUTROS"):
        ws = planilha._com_retry(lambda a=aba: orc.worksheet(a), rotulo=f"abrir {aba}")
        cab = [str(c) for c in planilha._com_retry(lambda w=ws: w.row_values(1), rotulo=f"cabecalho {aba}")]
        linhas += ler_catalogo_aba(orc, aba, cab)
    chamados = montar_chamados(glpi, esqueleto)
    mi, cat = montar_itens(itens), montar_catalogo(linhas)
    so = {chave(r["Chamado vinculado"]) for r in ordens if chave(r["OS"])}
    resumos: dict[str, str] = defaultdict(str)
    for r in ordens:
        resumos[chave(r["Chamado vinculado"])] += " " + norm(r["Resumo"])
    ids = {c["id"] for c in chamados}
    print(f"chamados={len(chamados)} com_descricao={sum(bool(c['descricao']) for c in chamados)} "
          f"abertos={sum(c['status'].startswith(ABERTOS) for c in chamados)} com_ordem={len(so & ids)} "
          f"com_itens={len(set(mi) & ids)} composicoes={len(cat)} habilitadas={sum(v['habilitado'] for v in cat.values())}")
    print(f"situacoes={dict(Counter(c['status'] for c in chamados).most_common(12))} "
          f"mais_recente={max(c['data'] for c in chamados):%d/%m/%Y}")
    vistos = {d for v in mi.values() for d in v}
    print(f"itens distintos no historico={len(vistos)} encontrados na tabela atual={len(vistos & set(cat))}")
    return chamados, mi, so, dict(resumos), cat


def coluna_preco_vigente(cabecalho: list[str]) -> str:
    """Ultima coluna de preco com INCC; e a do reajuste em vigor."""
    incc = [c for c in cabecalho if "INCC" in c.upper()]
    if not incc:
        raise RuntimeError("tabela sem coluna de preco com INCC")
    return incc[-1].strip()


def ler_catalogo_aba(orc, aba: str, cabecalho: list[str]) -> list[dict]:
    preco = coluna_preco_vigente(cabecalho)
    linhas = ler_colunas(orc, aba, ["ITEM", "CATEGORIA", "DESCRICAO DA COMPOSICAO", "UNIDADE", preco,
                                    "DESCONTO OFERTADO DA CATEGORIA", "Habilitado"])
    for r in linhas:
        r["preco_tabela"] = r.pop(preco)
    return linhas


def gravar(sh, aba: str, cabecalho: list[str], linhas: list[list[Any]], percentuais: list[int]) -> None:
    ws = planilha.aba_por_nome(sh, aba, linhas=len(linhas) + 10, colunas=len(cabecalho))
    ws.resize(rows=len(linhas) + 10, cols=len(cabecalho))
    planilha.escrever_aba(sh, aba, cabecalho, linhas, colunas_percentuais=percentuais)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("modo", choices=["avaliar", "sugerir"])
    ap.add_argument("--credenciais", default=None)
    ap.add_argument("--aplicar", action="store_true", help="gravar as sugestoes na planilha do assistente")
    args = ap.parse_args()
    config = json.loads((planilha.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    chamados, itens, ordens, resumos, catalogo = carregar(config, args.credenciais)
    if args.modo == "avaliar":
        avaliar(chamados, itens, ordens, resumos, com_descricao=False)
        avaliar(chamados, itens, ordens, resumos, com_descricao=True)
        return 0
    linhas, comp = sugerir(chamados, itens, ordens, resumos, catalogo)
    print(f"sugestoes: chamados={len(linhas)} itens={len(comp)} com_alerta={sum(bool(r[11]) for r in linhas)} "
          f"itens_com_preco={sum(r[6] != '' for r in comp)}")
    tipos = Counter(re.sub(r" de [\d, ]+$", "", a) for r in linhas for a in r[11].split("; ") if a)
    print(f"alertas por tipo: {dict(tipos)}")
    if not args.aplicar:
        print("modo=dry-run (nada gravado).")
        return 0
    destino = os.environ.get("ASSISTENTE_SPREADSHEET_ID", "")
    if not destino:
        print("defina ASSISTENTE_SPREADSHEET_ID.", file=sys.stderr)
        return 2
    sh = planilha.abrir_planilha(destino, args.credenciais)
    gravar(sh, "Sugestões", CAB_CHAMADOS, linhas, [6, 9, 10, 11])
    gravar(sh, "Composição sugerida", CAB_ITENS, comp, [])
    print("sugestoes gravadas.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

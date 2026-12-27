#!/usr/bin/env python3
"""Modelo proprio para categorias de chamados de manutencao predial.

Cinco leitores olham o mesmo chamado por angulos diferentes:
  objeto    o que a pessoa cita (porta, vaso, quadro), com que problema, onde e em que ano
  titulo    so o titulo e o local
  texto     titulo e descricao, com palavras e pedacos de palavra
  vizinhos  chamados parecidos, com mais peso para os proximos no tempo
  rede      rede neural pequena, com vetores de palavra aprendidos dos proprios
            chamados e uma atencao por categoria
Um juiz aprende, numa parte do treino que os leitores nao viram, quanto confiar em
cada um. A escolha final segue a taxonomia: primeiro a mae, depois a filha.
Nao usa API externa nem modelo pronto.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

import numpy as np
from joblib import Parallel, delayed
from scipy.optimize import minimize
from scipy.sparse import csr_matrix
from scipy.sparse.linalg import svds
from sklearn.feature_extraction.text import CountVectorizer, HashingVectorizer, TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score
from sklearn.pipeline import make_union

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assistente_chamados as ac  # noqa: E402
import comparar_atraso_assistente as ca  # noqa: E402
import planilha  # noqa: E402
from hierarquia_categorias import Hierarquia, No  # noqa: E402
from proposta_taxonomia import pelo_objeto  # noqa: E402
from teto_categorias import limiar_para  # noqa: E402
from tipo_manutencao import familia  # noqa: E402
from visao_chamado import Vetores, visao  # noqa: E402

OBJETOS = {
    "lampada": r"lampadas?|luminarias?|refletor(es)?|iluminacao|luz(es)?|poste", "tomada": r"tomadas?|interruptor(es)?|benjamim",
    "energia": r"energia|disjuntor(es)?|circuitos?|curto|quadro (eletrico|de energia|de distribuicao)|fiacao|nobreak|gerador(es)?|subestacao",
    "ar": r"ar(es)? condicionados?|ar cond\w*|split\w*|evaporadoras?|condensadoras?|climatizac\w+|refrigerac\w+|cassete",
    "ventilador": r"ventilador(es)?|exaustor(es)?|capela", "freezer": r"freezer\w*|geladeiras?|refrigerador(es)?|frigobar|camara fria",
    "porta": r"portas?|portao|portoes|fechaduras?|macanetas?|trincos?|chaves?|cadeados?|dobradicas?|mola", "janela": r"janelas?|vidros?|basculantes?|peliculas?|persianas?|cortinas?",
    "quadro": r"quadros? (branco|de aviso|negro|de vidro|mural)|lousas?|mura(l|is)", "tela": r"tela de projecao|projetor(es)?|datashow|data show|tvs?|televis\w+|monitor(es)?",
    "banheiro": r"dispenser\w*|papeleiras?|saboneteiras?|sabonete|papel toalha|porta papel|cabides?|espelhos?", "suporte": r"suportes?|prateleiras?|fixac\w+|fixar",
    "vaso": r"vasos?|sanitarios?|privadas?|descargas?|mictorios?|assentos?|caixa acoplada", "torneira": r"torneiras?|pias?|lavatorios?|sifao|sifoes|chuveiros?|duchas?|registros?",
    "bebedouro": r"bebedouros?|purificador(es)?", "esgoto": r"esgotos?|fossas?|ralos?|caixa de gordura", "agua": r"agua|vazament\w+|bombas?|reservatorios?|caixa d ?agua|hidrometros?|cisternas?",
    "eta": r"et[ae]s?|estacao de tratamento", "goteira": r"goteiras?|infiltrac\w+|telhados?|calhas?|rufos?|telhas?|mofo", "forro": r"forros?|gesso",
    "piso": r"pisos?|ceramicas?|azulejos?|calcadas?|rejunte", "parede": r"paredes?|reboco|rachaduras?|trincas?|fissuras?|alvenaria|concreto|divisorias?", "bancada": r"bancadas?|granito|marmore|tampas?|tampos?",
    "pintura": r"pinturas?|pintar|tintas?", "placa": r"placas?|sinalizac\w+|adesivos?|tat(il|eis)", "movel": r"mesas?|cadeiras?|armarios?|moveis|mobiliario|estantes?|sofas?|carteiras?",
    "rede": r"pontos? (de )?(rede|logic\w+)|cabeamento|cabos? de rede|fibra|wi ?fi|internet|switch\w*|rack", "computador": r"computador(es)?|impressoras?|notebooks?|sistema|sigaa|e?mail|senha|login|software",
    "camera": r"cameras?|cftv", "elevador": r"elevador(es)?|plataforma elevatoria", "extintor": r"extintor(es)?|hidrantes?|incendio|alarmes?",
    "area": r"podas?|arvores?|rocag\w+|grama\w*|jardim|jardins|mato|capina|terreno", "drenagem": r"drenag\w+|alagament\w+|bueiros?|canaletas?", "praga": r"dedetiz\w+|formigas?|cupins?|abelhas?|marimbondos?|ratos?|morcegos?|escorp\w+|insetos?",
    "gas": r"gas|ar comprimido|compressor(es)?", "solar": r"solar|fotovoltaic\w+|placa solar", "mudanca": r"mudancas?|transporte|remanej\w+|carregament\w+", "projeto": r"projetos?|reformas?|layout|obra|construcao|laudo",
}
PROBLEMAS = {
    "queimou": r"queim\w+|apag\w+", "naofunciona": r"nao (esta )?(func\w+|liga\w*|abre|fecha|acende|gela|resfria)|parou|inoperante|defeito\w*|pane", "vaza": r"vaz\w+|pinga\w*|goteja\w*|escorr\w+",
    "entupiu": r"entup\w+|desentup\w+|obstru\w+", "quebrou": r"quebr\w+|danific\w+|solt\w+|cai\w+|caid\w+|emperr\w+|travad\w+|empenad\w+", "barulho": r"barulho\w*|ruido\w*|vibra\w+", "cheiro": r"cheiro|odor|mau cheiro",
    "instalar": r"instal\w+|coloca\w+|fixa\w+", "trocar": r"troc\w+|substitu\w+", "retirar": r"retir\w+|remo\w+|desinstal\w+", "limpar": r"limp\w+|higieniz\w+", "falta": r"falt\w+|sem", "choque": r"choque\w*|faisca\w*|fumaca|curto",
    "rotina": r"preventiv\w+|semanal|mensal|bimestral|trimestral|semestral|anual|inspecao|vistoria|recarga", "fazer": r"confec\w+|fabric\w+|elabor\w+|solicit\w+", "ajustar": r"ajust\w+|regul\w+|reparo\w*|consert\w+|manutencao",
}
OBJ = {k: re.compile(rf"\b(?:{v})\b") for k, v in OBJETOS.items()}
PRO = {k: re.compile(rf"\b(?:{v})\b") for k, v in PROBLEMAS.items()}


def citados(texto: str, dic: dict) -> list[str]:
    """Nomes citados, na ordem em que aparecem."""
    achados = [(m.start(), k) for k, p in dic.items() if (m := p.search(texto))]
    return [k for _, k in sorted(achados)]


def ler(r: dict) -> dict:
    t, d = ac.norm(r["titulo"]), ac.norm(r["descricao"])
    lugar = [ac.norm(p).replace(" ", "_") for p in str(r["local"] or "").split(">") if ac.norm(p)]
    return {"titulo": t, "descricao": d, "lugar": lugar, "ano": r["abertura"].year, "quando": r["abertura"].timestamp(),
            "o_t": citados(t, OBJ), "o_d": citados(d, OBJ), "p_t": citados(t, PRO), "p_d": citados(d, PRO), "visao": visao(r, 0)}


def sinais(c: dict, ultimo_ano: int) -> str:
    """Objeto, problema, local e ano, e os pares entre eles."""
    # Ano que o treino nao viu vale como o ultimo ano visto.
    ano = f"a_{min(c['ano'], ultimo_ano)}"
    primeiro = (c["o_t"] or c["o_d"] or ["nenhum"])[0]
    s = [f"1_{primeiro}", f"1_{primeiro}|{ano}", ano]
    s += [f"t_{o}" for o in c["o_t"]] + [f"d_{o}" for o in c["o_d"]] + [f"pt_{p}" for p in c["p_t"]] + [f"pd_{p}" for p in c["p_d"]]
    s += [f"1_{primeiro}|{p}" for p in dict.fromkeys(c["p_t"] + c["p_d"])] + [f"{a}+{b}" for a in c["o_t"] for b in c["o_t"] if a < b]
    s += [f"l_{p}" for p in c["lugar"]] + [f"1_{primeiro}|l_{p}" for p in c["lugar"][-1:]]
    return " ".join(s)


class Rede:
    """Atencao por categoria sobre as palavras, somada a pedacos de palavra e aos sinais."""

    TAM, DIM, BALDES = 72, 96, 2 ** 16

    def __init__(self, epocas: int = 9, semente: int = 0, raras: float = 0.4, ler_sinais=sinais):
        self.epocas, self.semente, self.raras, self.sinais = epocas, semente, raras, ler_sinais

    def _entrada(self, lidos, novo: bool):
        import torch
        if novo:
            self.voc = CountVectorizer(token_pattern=r"\S+", min_df=2, max_features=20_000).fit([f"{c['titulo']} {c['descricao']}" for c in lidos]).vocabulary_
            self.sig = CountVectorizer(token_pattern=r"\S+", min_df=3, binary=True).fit([self.sinais(c, self.ano) for c in lidos])
            self.cha = HashingVectorizer(analyzer="char_wb", ngram_range=(3, 4), n_features=self.BALDES, alternate_sign=False, norm="l2")
        ids, campo = np.zeros((len(lidos), self.TAM), int), np.zeros((len(lidos), self.TAM), int)
        for i, c in enumerate(lidos):
            t = [self.voc[p] + 1 for p in c["titulo"].split() if p in self.voc][:22]
            d = [self.voc[p] + 1 for p in c["descricao"].split() if p in self.voc][: self.TAM - len(t)]
            ids[i, : len(t) + len(d)] = t + d
            campo[i, : len(t) + len(d)] = [1] * len(t) + [2] * len(d)
        ids[ids.sum(axis=1) == 0, 0] = len(self.voc) + 1
        X = self.cha.transform([f"{c['titulo']} {c['titulo']} {c['descricao']}" for c in lidos]).tocsr()
        return torch.tensor(ids), torch.tensor(campo), X, self.sig.transform([self.sinais(c, self.ano) for c in lidos]).tocsr().astype(np.float32)

    def _vetores(self, ids) -> np.ndarray:
        """Vetores de palavra tirados dos proprios chamados: quem aparece junto fica perto."""
        n, linhas, colunas = len(self.voc) + 2, [], []
        for salto in range(1, 5):
            a, b = ids[:, :-salto].ravel(), ids[:, salto:].ravel()
            k = (a > 0) & (b > 0)
            linhas += [a[k], b[k]]
            colunas += [b[k], a[k]]
        l, c = np.concatenate(linhas), np.concatenate(colunas)
        M = csr_matrix((np.ones(len(l)), (l, c)), shape=(n, n)).tocoo()
        soma = np.bincount(M.row, M.data, n) + 1e-9
        pmi = np.log(M.data * M.data.sum() / (soma[M.row] * soma[M.col] ** 0.75 * (M.data.sum() / (soma ** 0.75).sum())))
        k = pmi > 0
        dim = min(self.DIM, n - 2)
        U, S, _ = svds(csr_matrix((pmi[k], (M.row[k], M.col[k])), shape=(n, n)), k=dim, v0=np.random.default_rng(self.semente).normal(size=n))
        E = U * np.sqrt(S)
        E = np.hstack([E, np.zeros((n, self.DIM - dim))])
        return (E / (np.linalg.norm(E, axis=1).mean() + 1e-9)).astype(np.float32)

    @staticmethod
    def _bolsa(X, linhas):
        import torch
        S = X[linhas]
        return torch.from_numpy(S.indices.astype(np.int64)), torch.from_numpy(S.indptr[:-1].astype(np.int64)), torch.from_numpy(S.data.astype(np.float32))

    def _montar(self, n_classes: int, E):
        import torch
        from torch import nn
        dim, baldes = self.DIM, self.BALDES

        class M(nn.Module):
            def __init__(s):
                super().__init__()
                s.pal = nn.Embedding.from_pretrained(torch.tensor(E), freeze=False, padding_idx=0)
                s.campo = nn.Embedding(3, dim, padding_idx=0)
                s.conv = nn.Conv1d(dim, dim, 3, padding=1)
                s.olho, s.peso = nn.Linear(dim, n_classes, bias=False), nn.Parameter(torch.randn(n_classes, dim) * 0.05)
                s.cha, s.sin = nn.EmbeddingBag(baldes, dim, mode="sum"), nn.EmbeddingBag(s_n, dim, mode="sum")
                s.fora, s.saida = nn.Dropout(0.35), nn.Sequential(nn.LayerNorm(2 * dim), nn.ReLU(), nn.Dropout(0.35), nn.Linear(2 * dim, n_classes))
                s.escala = nn.Parameter(torch.tensor(1.0))

            def forward(s, ids, campo, cha, sin):
                e = s.fora(s.pal(ids) + s.campo(campo))
                h = torch.tanh(e + s.conv(e.transpose(1, 2)).transpose(1, 2))
                a = s.olho(h).masked_fill((ids == 0)[:, :, None], -1e4).softmax(dim=1)
                lido = s.fora(a.transpose(1, 2) @ h)
                return s.escala * (lido * s.peso).sum(dim=2) + s.saida(torch.cat([s.cha(*cha[:2], per_sample_weights=cha[2]), s.sin(*sin[:2], per_sample_weights=sin[2])], dim=1))

        s_n = max(1, len(self.sig.vocabulary_))
        return M()

    def treinar(self, lidos, y, classes) -> "Rede":
        import torch
        torch.set_num_threads(1)
        torch.manual_seed(self.semente)
        rng = np.random.default_rng(self.semente)
        self.ano = max(c["ano"] for c in lidos)
        ids, campo, cha, sin = self._entrada(lidos, True)
        alvo = torch.tensor(np.searchsorted(classes, y))
        maes = np.array([familia(c) for c in classes])
        nomes = np.unique(maes)
        grupo = torch.tensor((maes[None, :] == nomes[:, None]).astype(np.float32))
        mae = torch.tensor(np.searchsorted(nomes, maes))[alvo]
        cont = np.bincount(alvo.numpy(), minlength=len(classes)).astype(float)
        peso = np.where(cont > 0, cont, 1) ** -self.raras
        peso = torch.tensor(peso / (peso * cont).sum() * cont.sum(), dtype=torch.float32)
        self.m = self._montar(len(classes), self._vetores(ids.numpy()))
        otim = torch.optim.AdamW(self.m.parameters(), lr=3e-3, weight_decay=1e-3)
        lote, n = 64, len(lidos)
        passos = self.epocas * int(np.ceil(n / lote))
        ritmo = torch.optim.lr_scheduler.OneCycleLR(otim, max_lr=3e-3, total_steps=passos, pct_start=0.15)
        self.m.train()
        for _ in range(self.epocas):
            for k in np.array_split(rng.permutation(n), int(np.ceil(n / lote))):
                p = self.m(ids[k], campo[k], self._bolsa(cha, k), self._bolsa(sin, k)).log_softmax(dim=1)
                q = torch.log(p.exp() @ grupo.T + 1e-9)
                perda = torch.nn.functional.nll_loss(p, alvo[k], weight=peso) + 0.4 * torch.nn.functional.nll_loss(q, mae[k])
                otim.zero_grad()
                perda.backward()
                torch.nn.utils.clip_grad_norm_(self.m.parameters(), 2.0)
                otim.step()
                ritmo.step()
        return self

    def pesos(self, lidos) -> np.ndarray:
        import torch
        self.m.eval()
        ids, campo, cha, sin = self._entrada(lidos, False)
        with torch.no_grad():
            return np.vstack([self.m(ids[k], campo[k], self._bolsa(cha, k), self._bolsa(sin, k)).softmax(dim=1).numpy()
                              for k in np.array_split(np.arange(len(lidos)), max(1, len(lidos) // 256))])


LEITORES = ("objeto", "titulo", "texto", "vizinhos", "rede")


def _normal(X):
    return X.multiply(1 / np.maximum(np.sqrt(X.multiply(X).sum(axis=1)), 1e-12)).tocsr()


def leituras(treino, y, classes, novos) -> dict[str, np.ndarray]:
    """Chance de cada categoria segundo cada leitor, sempre com as colunas em `classes`."""
    y = y.astype(str)
    onde = np.searchsorted(classes, np.unique(y))

    def completa(P):
        saida = np.zeros((len(novos), len(classes)))
        saida[:, onde] = P
        return saida

    ano = max(c["ano"] for c in treino)
    v = TfidfVectorizer(token_pattern=r"\S+", min_df=2, binary=True)
    X, T = v.fit_transform([sinais(c, ano) for c in treino]), v.transform([sinais(c, ano) for c in novos])
    P = {"objeto": completa(LogisticRegression(C=5, max_iter=80).fit(X, y).predict_proba(T))}
    v = make_union(TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True), TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=3, sublinear_tf=True),
                   TfidfVectorizer(token_pattern=r"l_\S+", min_df=3))
    junto = lambda cs: [c["titulo"] + " " + " ".join("l_" + p for p in c["lugar"]) for c in cs]  # noqa: E731
    X, T = v.fit_transform(junto(treino)), v.transform(junto(novos))
    P["titulo"] = completa(No(peso="balanced").treinar(X, y).pesos(T))
    v = Vetores(("texto", "lugar"))
    X, T = v.fit_transform([c["visao"] for c in treino]), v.transform([c["visao"] for c in novos])
    P["texto"] = completa(No(peso="balanced").treinar(X, y).pesos(T))
    # A idade entra como um pedaco do proprio vetor: parecido no texto e perto no tempo.
    P["vizinhos"] = _vizinhos(_normal(X), y, classes, _normal(T), np.array([c["quando"] for c in treino]), np.array([c["quando"] for c in novos]))
    P["rede"] = Rede().treinar(treino, y, classes).pesos(novos)
    return P


def _vizinhos(X, y, classes, T, qx, qt, k: int = 25, meia_vida: float = 2.0) -> np.ndarray:
    cod, P = np.searchsorted(classes, y), np.zeros((T.shape[0], len(classes)))
    for i in range(0, T.shape[0], 500):
        S = (T[i:i + 500] @ X.T).toarray()
        S = np.maximum(S, 0) ** 3 * 0.5 ** (np.abs(qt[i:i + 500, None] - qx[None, :]) / (365 * 86400 * meia_vida))
        viz = np.argpartition(-S, min(k, S.shape[1] - 1), axis=1)[:, :k]
        for r in range(S.shape[0]):
            np.add.at(P[i + r], cod[viz[r]], S[r, viz[r]] + 1e-9)
    return P / P.sum(axis=1, keepdims=True)


class Juiz:
    """Peso de cada leitor e um ajuste por categoria, aprendidos em chamados que os leitores nao viram."""

    PISO = 1e-3

    def __init__(self, leitores=LEITORES):
        self.leitores = tuple(leitores)

    def _logs(self, P):
        return np.stack([np.log(P[m] + self.PISO) for m in self.leitores])

    def treinar(self, P, y, classes, l2: float = 0.02) -> "Juiz":
        L, alvo = self._logs(P), np.searchsorted(classes, y.astype(str))
        k, n, c = L.shape
        certo = np.zeros((n, c))
        certo[np.arange(n), alvo] = 1

        def custo(v):
            z = np.tensordot(v[:k], L, axes=1) + v[k:]
            z = z - z.max(axis=1, keepdims=True)
            p = np.exp(z)
            p /= p.sum(axis=1, keepdims=True)
            g = (p - certo) / n
            return (-np.log(p[np.arange(n), alvo] + 1e-12).mean() + l2 * (v[k:] ** 2).mean(),
                    np.r_[np.tensordot(L, g, axes=([1, 2], [0, 1])), g.sum(axis=0) + 2 * l2 * v[k:] / c])

        r = minimize(custo, np.r_[np.full(k, 1 / k), np.zeros(c)], jac=True, method="L-BFGS-B", bounds=[(0, None)] * k + [(-2, 2)] * c)
        self.w, self.b = r.x[:k], r.x[k:]
        return self

    def pesos(self, P) -> np.ndarray:
        z = np.tensordot(self.w, self._logs(P), axes=1) + self.b
        p = np.exp(z - z.max(axis=1, keepdims=True))
        return p / p.sum(axis=1, keepdims=True)


def escolher(P, classes) -> np.ndarray:
    """Primeiro a mae com mais chance somada, depois a melhor filha dela."""
    maes = np.array([familia(c) for c in classes])
    nomes = np.unique(maes)
    M = np.stack([P[:, maes == m].sum(axis=1) for m in nomes], axis=1)
    return classes[np.where(maes[None, :] == nomes[M.argmax(axis=1)][:, None], P, -1).argmax(axis=1)]


def rodada(lidos, y, grupos, a, b, no_tempo: bool, semente: int) -> dict:
    lidos, y = np.asarray(lidos, dtype=object), y.astype(str)
    a, classes = np.asarray(a), np.unique(y[a])
    # Um quinto do treino ensina o juiz: os mais novos no teste por tempo, sorteado nos demais.
    if no_tempo:
        base, juri = a[: int(len(a) * 0.85)], a[int(len(a) * 0.85):]
    else:
        g = np.array([hash_estavel(grupos[k], semente) for k in a])
        base, juri = a[g >= 0.2], a[g < 0.2]
    V, P = leituras(list(lidos[base]), y[base], classes, list(lidos[juri])), leituras(list(lidos[a]), y[a], classes, list(lidos[b]))
    vet = Vetores(ca.BASE)
    X, T = vet.fit_transform([c["visao"] for c in lidos[a]]), vet.transform([c["visao"] for c in lidos[b]])
    saida = {"atual (mae depois filha)": {"previsto": Hierarquia(peso="balanced").treinar(X, y[a]).prever(T, True)}}
    X, T = (lambda v: (v.fit_transform([c["visao"] for c in lidos[a]]), v.transform([c["visao"] for c in lidos[b]])))(Vetores(("texto", "lugar")))
    saida["atual com o local"] = {"previsto": Hierarquia(peso="balanced").treinar(X, y[a]).prever(T, True)}
    for m in LEITORES:
        saida[f"so {m}"] = {"previsto": escolher(P[m], classes)}
    for nome, quais in (("proprio sem a rede", LEITORES[:-1]), ("PROPRIO", LEITORES)):
        j = Juiz(quais).treinar(V, y[juri], classes)
        pv, pt = j.pesos(V), j.pesos(P)
        cv, ct = pv.max(axis=1), pt.max(axis=1)
        ev, et = escolher(pv, classes), escolher(pt, classes)
        r = {"previsto": et, "pesos": dict(zip(quais, j.w.round(2)))}
        topo = classes[np.argsort(-pt, axis=1)[:, :3]]
        r["entre 3"] = float((topo == y[b][:, None]).any(axis=1).mean())
        for alvo in (0.90, 0.95):
            k = ct >= limiar_para(cv, ev == y[juri], alvo)
            r[f"cobre@{alvo:.0%}"], r[f"acerto@{alvo:.0%}"] = float(k.mean()), float((et[k] == y[b][k]).mean()) if k.any() else np.nan
        saida[nome] = r
    return saida


def hash_estavel(grupo: str, semente: int) -> float:
    import hashlib
    return int(hashlib.md5(f"{semente}|{grupo}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


def comparar(regs, y, grupos, sementes=(1, 2, 3), jobs: int = 4) -> None:
    y, lidos = np.array(y, dtype=object), [ler(r) for r in regs]
    quando = np.array([c["quando"] for c in lidos])
    o = np.argsort(quando, kind="stable")
    partes = [(*ca.sortear(y, grupos, s, True), False, s) for s in sementes] + [(o[: int(len(o) * 0.8)], o[int(len(o) * 0.8):], True, 0)]
    print(f"chamados={len(y)} sem objeto conhecido no titulo={np.mean([not c['o_t'] for c in lidos]):.1%} nem na descricao={np.mean([not c['o_t'] and not c['o_d'] for c in lidos]):.1%}")
    R = Parallel(n_jobs=jobs)(delayed(rodada)(lidos, y, grupos, *p) for p in partes)
    for nome, quais in (("sorteio 70/30, media de 3", range(len(sementes))), ("so com o passado, 20% mais recentes", [len(sementes)])):
        print(f"\n== {nome}")
        for m in R[0]:
            v = [(y[partes[i][1]].astype(str), R[i][m]["previsto"].astype(str)) for i in quais]
            print(f"  {m:<25} acerto={np.mean([accuracy_score(p, q) for p, q in v]):.3f} f1_ponderado={np.mean([f1_score(p, q, average='weighted', zero_division=0) for p, q in v]):.3f} "
                  f"f1_macro={np.mean([f1_score(p, q, average='macro', zero_division=0) for p, q in v]):.3f} mae={np.mean([np.mean([familia(s) == familia(t) for s, t in zip(p, q)]) for p, q in v]):.3f}"
                  + "".join(f" {k}={np.nanmean([R[i][m][k] for i in quais]):.3f}" for k in R[0][m] if k not in ("previsto", "pesos")))
        print("  confianca do juiz em cada leitor:", [R[i]["PROPRIO"]["pesos"] for i in quais])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--credenciais", default=None)
    ap.add_argument("--nomes-novos", action="store_true", help="usa a proposta de nomes com a regra do objeto")
    args = ap.parse_args()
    config = json.loads((planilha.RAIZ / "config_experimento.json").read_text(encoding="utf-8"))
    sh = planilha.abrir_planilha(planilha.id_planilha(config), args.credenciais)
    hist = planilha.abrir_planilha(os.environ["HISTORICO_SPREADSHEET_ID"], args.credenciais)
    regs, y, grupos = ca.montar(sh, hist, config)
    if args.nomes_novos:
        y = [pelo_objeto(c, r["titulo"]) for c, r in zip(y, regs)]
    print("nomes", "novos" if args.nomes_novos else "atuais")
    comparar(regs, y, grupos)
    return 0


if __name__ == "__main__":
    sys.exit(main())

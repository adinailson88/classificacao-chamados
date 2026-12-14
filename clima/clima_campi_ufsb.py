# -*- coding: utf-8 -*-
"""
Clima e chuva diários dos campi da UFSB como entrada de modelagem dos chamados do GLPI.

Rodar no Google Colab (precisa de internet). Etapas:
  1. Baixa chuva e temperatura diárias (ERA5-Land via Open-Meteo; NASA POWER como segunda fonte).
  2. Opcional: lê os CSVs horários do INMET (BDMEP) baixados manualmente e agrega por dia.
  3. Cria as variáveis de entrada (defasagens, somas móveis, índice de precipitação antecedente,
     dias de evento extremo, dias de calor).
  4. Opcional: junta com a contagem diária de chamados exportada do GLPI e roda
     a prova de conceito (correlação cruzada e modelo binomial negativo com defasagem distribuída).

Saídas na pasta SAIDA: clima_diario_campi.csv, clima_variaveis_modelo.csv e, com chamados,
correlacao_cruzada.csv, efeito_defasagem_chuva.csv e avaliacao_modelos.csv.

Coordenadas: centro das cidades, aproximadas. Trocar pelas coordenadas de cada campus quando
possível (na grade do ERA5-Land, de cerca de 9 km, a diferença costuma ser pequena).
"""

import io
import json
import os
import time
import urllib.parse
import urllib.request
from datetime import date, timedelta

import numpy as np
import pandas as pd

# ----------------------------------------------------------------------------------------------
# CONFIGURAÇÃO
# ----------------------------------------------------------------------------------------------
INICIO = "2015-01-01"
FIM = (date.today() - timedelta(days=7)).isoformat()   # ERA5 chega com ~5 dias de atraso
SAIDA = "saida_clima"

CAMPI = {
    # nome: (latitude, longitude)  -> aproximadas, centro urbano
    "Itabuna": (-14.78, -39.26),         # mediana das coordenadas dos chamados do CJA e da Reitoria
    "Ilheus": (-14.79, -39.05),
    "Porto Seguro": (-16.42, -39.14),    # mediana dos chamados do Campus Sosígenes Costa
    "Teixeira de Freitas": (-17.53, -39.72),  # mediana dos chamados do Campus Paulo Freire
    "Jequie": (-13.86, -40.08),
}

FONTE = "open-meteo"            # "open-meteo" (ERA5-Land) ou "nasa-power"
LIMIAR_PCT_EVENTO = 0.95         # percentil de chuva diária (dias com chuva) que define evento
LIMIAR_CALOR_C = 32.0            # Tmax acima disso conta como dia de calor
DEFASAGEM_MAX = 14               # dias de defasagem testados
K_API = 0.9                      # fator de decaimento do índice de precipitação antecedente

# Pasta com CSVs horários do INMET (opcional). Deixe None se não tiver.
PASTA_INMET = None               # ex.: "/content/drive/MyDrive/INMET"
MAPA_INMET = {}                  # ex.: {"A434": "Itabuna"} código da estação -> campus

# Chamados do GLPI (opcional): CSV com um chamado por linha.
# O arquivo chamados_glpi_ufsb.csv, extraído da planilha CHAMADOS, já vem no formato abaixo.
ARQ_CHAMADOS = None              # ex.: "/content/drive/MyDrive/chamados_glpi_ufsb.csv"
COL_DATA = "data"                # data e hora de abertura
COL_CAMPUS = "CAMPUS 2"          # coluna do campus; None junta tudo como "UFSB"
COL_CATEGORIA = "CATEGORIA"      # coluna de categoria
FILTRO_CATEGORIA = None          # ex.: ["Estrutura Predial", "Hidrossanit"] (contém o texto)
EXCLUIR_CATEGORIA = ["Manutenção Preventiva"]   # rotinas programadas não respondem à chuva
MAPA_CAMPUS = {                  # campus do GLPI -> série climática
    "Campus Jorge Amado": "Itabuna",
    "Reitoria": "Itabuna",
    "Campus Sosígenes Costa": "Porto Seguro",
    "Campus Paulo Freire": "Teixeira de Freitas",
    "Campus Maria Felipa - Jequié": "Jequie",
}
CAMPUS_CLIMA_PADRAO = "Itabuna"  # clima usado quando COL_CAMPUS é None

# Consumo mensal de energia e água por campus (opcional): painel_mensal_consumo_chamados.csv,
# com colunas campus (nome do GLPI), mes (AAAA-MM), kwh_dia e m3_dia. Entra no modelo como
# intensidade de uso do campus (ocupação), separando o efeito do clima do efeito de ter mais gente.
ARQ_CONSUMO = None               # ex.: "/content/drive/MyDrive/painel_mensal_consumo_chamados.csv"
MIN_CHAMADOS_CAMPUS = 500        # mínimo de chamados corretivos no campus (todas as categorias)
MIN_CHAMADOS_CATEGORIA = 300     # mínimo de chamados da categoria no campus para entrar na análise


# ----------------------------------------------------------------------------------------------
# 1. DOWNLOAD
# ----------------------------------------------------------------------------------------------
def _get_json(url, tentativas=3):
    for i in range(tentativas):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:  # rede instável no Colab
            if i == tentativas - 1:
                raise
            print(f"  tentativa {i + 1} falhou ({e}); repetindo")
            time.sleep(5 * (i + 1))


MODELO_OM = "era5"

def baixar_open_meteo(nome, lat, lon, inicio=INICIO, fim=FIM):
    params = {
        "latitude": lat,
        "longitude": lon,
        "start_date": inicio,
        "end_date": fim,
        "daily": ",".join([
            "precipitation_sum",
            "precipitation_hours",
            "temperature_2m_max",
            "temperature_2m_min",
            "et0_fao_evapotranspiration",
            "wind_gusts_10m_max",
        ]),
        "models": MODELO_OM,
        "timezone": "America/Bahia",
    }
    url = "https://archive-api.open-meteo.com/v1/archive?" + urllib.parse.urlencode(params)
    d = _get_json(url)["daily"]
    df = pd.DataFrame(d).rename(columns={
        "time": "data",
        "precipitation_sum": "chuva_mm",
        "precipitation_hours": "horas_chuva",
        "temperature_2m_max": "tmax_c",
        "temperature_2m_min": "tmin_c",
        "et0_fao_evapotranspiration": "et0_mm",
        "wind_gusts_10m_max": "rajada_kmh",
    })
    df["data"] = pd.to_datetime(df["data"])
    df["campus"] = nome
    df["fonte"] = f"{MODELO_OM.upper()} (Open-Meteo)"
    return df


def baixar_nasa_power(nome, lat, lon, inicio=INICIO, fim=FIM):
    params = {
        "parameters": "PRECTOTCORR,T2M_MAX,T2M_MIN,RH2M,WS2M",
        "community": "AG",
        "latitude": lat,
        "longitude": lon,
        "start": inicio.replace("-", ""),
        "end": fim.replace("-", ""),
        "format": "JSON",
        "time-standard": "LST",
    }
    url = "https://power.larc.nasa.gov/api/temporal/daily/point?" + urllib.parse.urlencode(params)
    p = _get_json(url)["properties"]["parameter"]
    df = pd.DataFrame(p).reset_index().rename(columns={
        "index": "data",
        "PRECTOTCORR": "chuva_mm",
        "T2M_MAX": "tmax_c",
        "T2M_MIN": "tmin_c",
        "RH2M": "umidade_pct",
        "WS2M": "vento_ms",
    })
    df["data"] = pd.to_datetime(df["data"], format="%Y%m%d")
    df = df.replace(-999.0, np.nan)
    df["campus"] = nome
    df["fonte"] = "NASA POWER"
    return df


def baixar_todos(fonte=None):
    fonte = fonte or FONTE
    f = baixar_open_meteo if fonte == "open-meteo" else baixar_nasa_power
    partes = []
    for nome, (lat, lon) in CAMPI.items():
        print(f"Baixando {nome} ({fonte})")
        partes.append(f(nome, lat, lon))
        time.sleep(1)
    return pd.concat(partes, ignore_index=True)


# ----------------------------------------------------------------------------------------------
# 2. INMET (opcional): CSV horário anual do BDMEP -> diário
# ----------------------------------------------------------------------------------------------
def ler_inmet_csv(caminho):
    """Lê um CSV anual do INMET (separador ';', decimal ',', 8 linhas de cabeçalho)."""
    with open(caminho, "r", encoding="latin-1") as fh:
        texto = fh.read()
    linhas = texto.splitlines()
    meta = {}
    for ln in linhas[:8]:
        if ":" in ln or ";" in ln:
            k, _, v = ln.partition(";") if ";" in ln else ln.partition(":")
            meta[k.strip().rstrip(":").upper()] = v.strip()
    df = pd.read_csv(io.StringIO("\n".join(linhas[8:])), sep=";", decimal=",",
                     na_values=["", "-9999"], low_memory=False)
    df.columns = [c.strip() for c in df.columns]
    col_data = next(c for c in df.columns if c.upper().startswith("DATA"))
    col_chuva = next(c for c in df.columns if "PRECIPITA" in c.upper())
    col_tmax = next((c for c in df.columns if "TEMPERATURA M" in c.upper() and "MÁX" in c.upper()), None)
    col_tmin = next((c for c in df.columns if "TEMPERATURA M" in c.upper() and "MÍN" in c.upper()), None)
    out = pd.DataFrame({
        "data": pd.to_datetime(df[col_data].astype(str).str.replace("/", "-"), errors="coerce"),
        "chuva_mm": pd.to_numeric(df[col_chuva], errors="coerce"),
    })
    if col_tmax:
        out["tmax_c"] = pd.to_numeric(df[col_tmax], errors="coerce")
    if col_tmin:
        out["tmin_c"] = pd.to_numeric(df[col_tmin], errors="coerce")
    # dia UTC; para o dia local (UTC-3) a diferença é de 3 horas e pesa pouco no total diário
    agg = {"chuva_mm": lambda s: s.sum(min_count=18)}  # exige 18 de 24 horas válidas
    if "tmax_c" in out:
        agg["tmax_c"] = "max"
    if "tmin_c" in out:
        agg["tmin_c"] = "min"
    dia = out.dropna(subset=["data"]).groupby(out["data"].dt.normalize()).agg(agg).reset_index()
    codigo = meta.get("CODIGO (WMO)", meta.get("CÓDIGO (WMO)", os.path.basename(caminho)[:4]))
    dia["estacao"] = codigo
    return dia


def ler_pasta_inmet(pasta, mapa):
    partes = []
    for arq in sorted(os.listdir(pasta)):
        if arq.lower().endswith(".csv"):
            d = ler_inmet_csv(os.path.join(pasta, arq))
            partes.append(d)
    if not partes:
        return None
    df = pd.concat(partes, ignore_index=True)
    df["campus"] = df["estacao"].map(mapa)
    df["fonte"] = "INMET"
    return df.dropna(subset=["campus"])


# ----------------------------------------------------------------------------------------------
# 3. VARIÁVEIS DE ENTRADA
# ----------------------------------------------------------------------------------------------
def criar_variaveis(clima, defasagem_max=DEFASAGEM_MAX, k_api=K_API,
                    pct_evento=LIMIAR_PCT_EVENTO, limiar_calor=LIMIAR_CALOR_C):
    partes = []
    for campus, g in clima.groupby("campus"):
        g = g.sort_values("data").set_index("data").asfreq("D")
        g["campus"] = campus
        p = g["chuva_mm"]
        for L in range(defasagem_max + 1):
            g[f"chuva_lag{L}"] = p.shift(L)
        for w in (3, 7, 14, 30):
            g[f"chuva_soma{w}d"] = p.rolling(w, min_periods=int(0.8 * w)).sum()
        api = np.zeros(len(p))
        vals = p.fillna(0).to_numpy()
        for i in range(1, len(vals)):
            api[i] = k_api * api[i - 1] + vals[i - 1]
        g["api"] = api  # índice de precipitação antecedente até o dia anterior
        limiar = p[p >= 1.0].quantile(pct_evento)
        g["limiar_evento_mm"] = limiar
        g["evento_extremo"] = (p >= limiar).astype("Int64")
        g["dias_desde_evento"] = _dias_desde(g["evento_extremo"].fillna(0).to_numpy())
        g["dia_chuvoso"] = (p >= 1.0).astype("Int64")
        if "tmax_c" in g:
            g["dia_calor"] = (g["tmax_c"] >= limiar_calor).astype("Int64")
            g["tmax_media3d"] = g["tmax_c"].rolling(3, min_periods=2).mean()
        partes.append(g.reset_index())
    return pd.concat(partes, ignore_index=True)


def _dias_desde(flags):
    out = np.full(len(flags), np.nan)
    ultimo = None
    for i, f in enumerate(flags):
        if f == 1:
            ultimo = i
        if ultimo is not None:
            out[i] = i - ultimo
    return out


# ----------------------------------------------------------------------------------------------
# 4. CHAMADOS + PROVA DE CONCEITO
# ----------------------------------------------------------------------------------------------
def ler_chamados(arq=None):
    """Lê o CSV de chamados, padroniza a data e tira as categorias excluídas (preventiva)."""
    ch = pd.read_csv(arq or ARQ_CHAMADOS, sep=None, engine="python")
    bruto = ch[COL_DATA].astype(str)
    data = pd.to_datetime(bruto, format="ISO8601", errors="coerce")
    falta = data.isna()
    data[falta] = pd.to_datetime(bruto[falta], dayfirst=True, errors="coerce")
    ch["data"] = data.dt.normalize()
    ch = ch.dropna(subset=["data"])
    if COL_CATEGORIA and EXCLUIR_CATEGORIA:
        ch = ch[~ch[COL_CATEGORIA].astype(str).isin(EXCLUIR_CATEGORIA)]
    if COL_CATEGORIA and FILTRO_CATEGORIA:
        m = ch[COL_CATEGORIA].astype(str).str.contains("|".join(FILTRO_CATEGORIA), case=False)
        ch = ch[m]
    ch["campus_ch"] = ch[COL_CAMPUS].astype(str) if COL_CAMPUS else "UFSB"
    ch["campus"] = ch["campus_ch"].map(MAPA_CAMPUS) if COL_CAMPUS else CAMPUS_CLIMA_PADRAO
    return ch.dropna(subset=["campus"])


def serie_diaria(ch, minimo):
    """Contagem diária por campus, com zeros nos dias sem chamado; descarta campus com poucos chamados."""
    partes = []
    for (c, camp), g in ch.groupby(["campus_ch", "campus"]):
        if len(g) < minimo:
            continue
        s = g.groupby("data").size().asfreq("D", fill_value=0).rename("chamados").reset_index()
        s["campus_ch"], s["campus"] = c, camp
        partes.append(s)
    return pd.concat(partes, ignore_index=True) if partes else None


def analisar(cont, var, rotulo):
    """Correlação cruzada e modelo de defasagem para cada campus de uma série de contagens."""
    dados = cont.merge(var, on=["campus", "data"], how="inner")
    if ARQ_CONSUMO:
        cons = pd.read_csv(ARQ_CONSUMO)[["campus", "mes", "kwh_dia", "m3_dia"]]
        cons = cons.rename(columns={"campus": "campus_ch"})
        dados["mes"] = dados["data"].dt.strftime("%Y-%m")
        dados = dados.merge(cons, on=["campus_ch", "mes"], how="left")
    ccs, curvas, avals = [], [], []
    for c in dados["campus_ch"].unique():
        dc = dados[dados["campus_ch"] == c].set_index("data")
        cc = correlacao_cruzada(dc["chamados"], dc["chuva_mm"])
        if "tmax_c" in dc:
            cct = correlacao_cruzada(dc["chamados"], dc["tmax_c"], defasagem_max=7)
            cc = cc.merge(cct.rename(columns={"r": "r_tmax"})[["defasagem_dias", "r_tmax"]],
                          on="defasagem_dias", how="left")
        cc.insert(0, "campus", c)
        cc.insert(0, "categoria", rotulo)
        ccs.append(cc)
        try:
            curva, aval = ajustar_modelo(dados, c)
        except Exception as e:   # série curta ou modelo sem convergência
            print(f"  modelo não ajustado para {rotulo} / {c}: {e}")
            continue
        curva.insert(0, "campus", c)
        curva.insert(0, "categoria", rotulo)
        aval.insert(0, "categoria", rotulo)
        curvas.append(curva)
        avals.append(aval)
    j = lambda x: pd.concat(x, ignore_index=True) if x else pd.DataFrame()
    return j(ccs), j(curvas), j(avals)


def correlacao_cruzada(serie_y, serie_x, defasagem_max=DEFASAGEM_MAX):
    """Correlação entre chamados(t) e chuva(t-L) depois de tirar a sazonalidade semanal e anual."""
    df = pd.concat([serie_y, serie_x], axis=1).dropna()
    df.columns = ["y", "x"]
    idx = df.index
    for c in ("y", "x"):
        med = df.groupby([idx.month, idx.dayofweek])[c].transform("mean")
        df[c + "_res"] = df[c] - med
    n = len(df)
    out = []
    for L in range(defasagem_max + 1):
        r = df["y_res"].corr(df["x_res"].shift(L))
        out.append({"defasagem_dias": L, "r": r, "ic95_aprox": 1.96 / np.sqrt(n)})
    return pd.DataFrame(out)


NOS_DEFASAGEM = (0, 1, 2, 3, 5, 7, 10, 14)   # nós mais densos nas defasagens curtas


def base_defasagem(defasagem_max=DEFASAGEM_MAX, nos=NOS_DEFASAGEM):
    """Base linear por partes (funções-chapéu) sobre as defasagens.

    Cada coluna é um nó; o efeito em cada dia de defasagem é a interpolação linear entre nós.
    Isso deixa a curva livre para ter pico em 1 ou 2 dias sem forçar a forma de um polinômio.
    """
    nos = np.array([n for n in nos if n <= defasagem_max], dtype=float)
    if nos[-1] != defasagem_max:
        nos = np.append(nos, defasagem_max)
    L = np.arange(defasagem_max + 1, dtype=float)
    C = np.zeros((len(L), len(nos)))
    for j, n in enumerate(nos):
        esq = nos[j - 1] if j > 0 else None
        dir_ = nos[j + 1] if j < len(nos) - 1 else None
        for i, l in enumerate(L):
            if l == n:
                C[i, j] = 1.0
            elif esq is not None and esq < l < n:
                C[i, j] = (l - esq) / (n - esq)
            elif dir_ is not None and n < l < dir_:
                C[i, j] = (dir_ - l) / (dir_ - n)
    return C   # (L+1) x nós


def montar_matriz(d, defasagem_max=DEFASAGEM_MAX, com_chuva=True):
    X = pd.DataFrame(index=d.index)
    X["const"] = 1.0
    t = (d["data"] - d["data"].min()).dt.days / 365.25
    X["tendencia"] = t
    doy = d["data"].dt.dayofyear
    for k in (1, 2):
        X[f"sen{k}"] = np.sin(2 * np.pi * k * doy / 365.25)
        X[f"cos{k}"] = np.cos(2 * np.pi * k * doy / 365.25)
    dow = pd.get_dummies(d["data"].dt.dayofweek, prefix="dds", drop_first=True, dtype=float)
    X = X.join(dow)
    if "tmax_media3d" in d:
        X["tmax_media3d"] = d["tmax_media3d"]
    for col in ("kwh_dia", "m3_dia"):
        if col in d and d[col].notna().mean() > 0.8:
            X["log_" + col] = np.log1p(d[col].ffill().bfill())
    if com_chuva:
        C = base_defasagem(defasagem_max)
        lags = d[[f"chuva_lag{L}" for L in range(defasagem_max + 1)]].to_numpy() / 10.0  # por 10 mm
        Z = lags @ C
        for j in range(Z.shape[1]):
            X[f"cb{j}"] = Z[:, j]
    return X


def diebold_mariano(e1, e2, h=1):
    """Teste DM com perda quadrática; e1 e e2 são erros de previsão alinhados."""
    from scipy import stats
    dlt = e1 ** 2 - e2 ** 2
    n = len(dlt)
    dm = dlt.mean()
    gamma = [np.cov(dlt[k:], dlt[:n - k])[0, 1] if k else dlt.var() for k in range(h)]
    var = (gamma[0] + 2 * sum(gamma[1:])) / n
    stat = dm / np.sqrt(var)
    return stat, 2 * (1 - stats.norm.cdf(abs(stat)))


def _ajustar_nb(sm, y, X):
    """Binomial negativa; se Newton não convergir ou não gerar covariância, tenta BFGS."""
    import warnings
    for metodo in ("newton", "bfgs", "nm"):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                kw = {"maxiter": 5000} if metodo == "nm" else {"maxiter": 500}
                m = sm.NegativeBinomial(y, X).fit(method=metodo, disp=0, **kw)
            if np.all(np.isfinite(m.params)) and np.all(np.isfinite(np.diag(m.cov_params()))):
                return m
        except Exception:
            continue
    raise RuntimeError("binomial negativa não convergiu")


def ajustar_modelo(dados, campus, defasagem_max=DEFASAGEM_MAX, meses_teste=12):
    import statsmodels.api as sm
    d = dados[dados["campus_ch"] == campus].dropna(
        subset=[f"chuva_lag{defasagem_max}", "chamados"]).reset_index(drop=True)
    if "tmax_media3d" in d:
        d = d.dropna(subset=["tmax_media3d"]).reset_index(drop=True)
    if "kwh_dia" in d and d["kwh_dia"].notna().any():
        d = d[d["data"] >= d.loc[d["kwh_dia"].notna(), "data"].min()].reset_index(drop=True)
    corte = d["data"].max() - pd.DateOffset(months=meses_teste)
    tr, te = d[d["data"] <= corte], d[d["data"] > corte]
    res = {}
    for nome, com in (("sem_chuva", False), ("com_chuva", True)):
        Xtr = montar_matriz(tr, defasagem_max, com)
        Xte = montar_matriz(te, defasagem_max, com).reindex(columns=Xtr.columns, fill_value=0)
        m = _ajustar_nb(sm, tr["chamados"].to_numpy(), Xtr.astype(float))
        prev = m.predict(Xte.astype(float))
        e = te["chamados"].to_numpy() - np.asarray(prev)
        res[nome] = {"modelo": m, "erro": e,
                     "MAE": np.mean(np.abs(e)), "RMSE": np.sqrt(np.mean(e ** 2)), "AIC": m.aic}
    stat, p = diebold_mariano(res["com_chuva"]["erro"], res["sem_chuva"]["erro"])
    m = res["com_chuva"]["modelo"]
    C = base_defasagem(defasagem_max)
    nomes = [f"cb{j}" for j in range(C.shape[1])]
    beta = m.params[nomes].to_numpy()
    V = m.cov_params().loc[nomes, nomes].to_numpy()
    efeito = C @ beta
    ep = np.sqrt(np.einsum("ij,jk,ik->i", C, V, C))
    curva = pd.DataFrame({
        "defasagem_dias": np.arange(defasagem_max + 1),
        "RR_por_10mm": np.exp(efeito),
        "RR_ic95_inf": np.exp(efeito - 1.96 * ep),
        "RR_ic95_sup": np.exp(efeito + 1.96 * ep),
    })
    soma = C.sum(axis=0)
    ep_acum = np.sqrt(soma @ V @ soma)
    aval = pd.DataFrame([
        {"campus": campus, "modelo": k, "MAE": v["MAE"], "RMSE": v["RMSE"], "AIC": v["AIC"]}
        for k, v in res.items()
    ])
    aval["DM_estatistica"] = stat
    aval["DM_p"] = p
    aval["RR_acumulado_10mm"] = np.exp(soma @ beta)
    aval["RR_acum_ic95"] = f"{np.exp(soma @ beta - 1.96 * ep_acum):.3f} a {np.exp(soma @ beta + 1.96 * ep_acum):.3f}"
    return curva, aval


# ----------------------------------------------------------------------------------------------
# EXECUÇÃO
# ----------------------------------------------------------------------------------------------
def main():
    os.makedirs(SAIDA, exist_ok=True)
    clima = baixar_todos()
    if PASTA_INMET:
        inmet = ler_pasta_inmet(PASTA_INMET, MAPA_INMET)
        if inmet is not None:
            inmet.to_csv(os.path.join(SAIDA, "inmet_diario.csv"), index=False)
            print("INMET lido:", inmet.groupby("campus")["data"].agg(["min", "max", "count"]))
    clima.to_csv(os.path.join(SAIDA, "clima_diario_campi.csv"), index=False)
    var = criar_variaveis(clima)
    var.to_csv(os.path.join(SAIDA, "clima_variaveis_modelo.csv"), index=False)
    print(var.groupby("campus")[["chuva_mm", "limiar_evento_mm"]]
          .agg({"chuva_mm": ["count", "mean"], "limiar_evento_mm": "first"}))

    if ARQ_CHAMADOS:
        ch = ler_chamados()
        grupos = [("Todas as corretivas", ch, MIN_CHAMADOS_CAMPUS)]
        if COL_CATEGORIA:
            for cat, g in ch.groupby(COL_CATEGORIA):
                grupos.append((cat, g, MIN_CHAMADOS_CATEGORIA))
        res = {"correlacao_cruzada": [], "efeito_defasagem_chuva": [], "avaliacao_modelos": []}
        for rotulo, g, minimo in grupos:
            cont = serie_diaria(g, minimo)
            if cont is None:
                continue
            print("Analisando:", rotulo)
            cc, curva, aval = analisar(cont, var, rotulo)
            res["correlacao_cruzada"].append(cc)
            res["efeito_defasagem_chuva"].append(curva)
            res["avaliacao_modelos"].append(aval)
        for nome, partes in res.items():
            pd.concat(partes, ignore_index=True).to_csv(os.path.join(SAIDA, nome + ".csv"), index=False)
        aval = pd.concat(res["avaliacao_modelos"], ignore_index=True)
        resumo = aval[aval["modelo"] == "com_chuva"][
            ["categoria", "campus", "RR_acumulado_10mm", "RR_acum_ic95", "DM_p"]]
        cc = pd.concat(res["correlacao_cruzada"], ignore_index=True)
        pico = cc.loc[cc.groupby(["categoria", "campus"])["r"].idxmax(),
                      ["categoria", "campus", "defasagem_dias", "r"]].rename(
            columns={"defasagem_dias": "defasagem_pico_dias", "r": "r_pico"})
        resumo = resumo.merge(pico, on=["categoria", "campus"], how="left")
        resumo.to_csv(os.path.join(SAIDA, "resumo_sensibilidade_categoria.csv"), index=False)
        print(resumo.round(3).to_string(index=False))
    print("Arquivos em", os.path.abspath(SAIDA))


if __name__ == "__main__":
    main()

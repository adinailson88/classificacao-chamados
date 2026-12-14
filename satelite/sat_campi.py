"""Prédios, vegetação, copa arbórea, temperatura de superfície e área construída anual dos campi da UFSB.
Fontes abertas: Overture Maps (prédios), Sentinel-2 L2A, Landsat 8/9 C2 L2, ESA WorldCover e
Impact Observatory LULC anual, via Microsoft Planetary Computer."""
import json, os, subprocess, warnings, concurrent.futures as cf
import numpy as np, pandas as pd, rasterio, pystac_client, planetary_computer
from rasterio.vrt import WarpedVRT
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.features import geometry_mask
from shapely.geometry import shape, mapping
from shapely.ops import unary_union, transform as shp_transform
from pyproj import Transformer
warnings.filterwarnings("ignore")
OUT = "satelite/saida"; os.makedirs(OUT, exist_ok=True)
UTM = "EPSG:32724"; RES = 10.0
to_utm = Transformer.from_crs("EPSG:4326", UTM, always_xy=True).transform
to_geo = Transformer.from_crs(UTM, "EPSG:4326", always_xy=True).transform
CAT = pystac_client.Client.open("https://planetarycomputer.microsoft.com/api/stac/v1", modifier=planetary_computer.sign_inplace)

# 1. polígonos dos campi
cand = json.load(open(f"{OUT}/campi_candidatos.geojson"))["features"]
NOMES = {"Reitoria": ["Universidade Federal do Sul da Bahia - Reitoria"],
         "Campus Jorge Amado": ["Universidade Federal do Sul da Bahia - Campus Jorge Amado"],
         "Campus Sosígenes Costa": ["Campus Sosígenes Costa"],
         "Campus Paulo Freire": ["Campus Paulo Freire Setor Um", "Campus Paulo Freire Setor Dois"]}
CAMPI = {}
for k, nomes in NOMES.items():
    gs = [shape(f["geometry"]) for f in cand if f["properties"]["tipo"] == "land_use" and f["properties"]["nome"] in nomes]
    CAMPI[k] = shp_transform(to_utm, unary_union(gs))
    print(k, "área do lote (ha):", round(CAMPI[k].area / 1e4, 2))

# 2. prédios (Overture Maps)
pred = []
for k, poly in CAMPI.items():
    g = shp_transform(to_geo, poly.buffer(150)); bb = ",".join(f"{v:.6f}" for v in g.bounds)
    arq = f"/tmp/pred_{k.replace(' ', '_')}.geojson"
    import time
    for tent in range(6):
        if subprocess.run(["overturemaps", "download", f"--bbox={bb}", "-f", "geojson", "--type=building", "-o", arq]).returncode == 0: break
        print("overture indisponível, nova tentativa"); time.sleep(60 * (tent + 1))
    else: raise SystemExit("Overture indisponível")
    for f in json.load(open(arq))["features"]:
        s = shp_transform(to_utm, shape(f["geometry"]))
        if s.is_empty or s.area < 15 or s.centroid.distance(poly) > 0: continue
        p = f["properties"]; src = p.get("sources")
        try: src = ",".join(sorted({x["dataset"] for x in (json.loads(src) if isinstance(src, str) else src)}))
        except Exception: src = str(src)[:40]
        pred.append({"campus": k, "id": p.get("id"), "area_m2": s.area, "altura_m": p.get("height"), "pavimentos": p.get("num_floors"),
                     "fonte": src, "geom": s})
print("prédios por campus:", pd.Series([p["campus"] for p in pred]).value_counts().to_dict())
json.dump({"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {k: (str(v) if v is not None else None) for k, v in p.items() if k != "geom"},
          "geometry": mapping(shp_transform(to_geo, p["geom"]))} for p in pred]}, open(f"{OUT}/predios_campi.geojson", "w"), ensure_ascii=False)

# 3. grade comum por campus (UTM 10 m, lote + 1,5 km de entorno)
def grade(poly, buf=1500):
    x0, y0, x1, y1 = poly.buffer(buf).bounds
    w, h = int((x1 - x0) / RES), int((y1 - y0) / RES)
    return from_origin(x0, y1, RES, RES), w, h
def ler(href, tr, w, h, res=Resampling.bilinear):
    with rasterio.open(href) as s, WarpedVRT(s, crs=UTM, transform=tr, width=w, height=h, resampling=res, src_nodata=s.nodata) as v:
        return v.read(1).astype("float32")
def busca(col, poly, datas, q=None, n=None, sort=None):
    g = shp_transform(to_geo, poly.buffer(1500))
    its = list(CAT.search(collections=[col], intersects=mapping(g), datetime=datas, query=q).items())
    if sort: its = sorted(its, key=sort)
    return its[:n] if n else its
def msk(poly, tr, w, h): return ~geometry_mask([mapping(poly)], (h, w), tr)

def s2_composto(poly, tr, w, h, datas, n=6, bandas=("B04", "B08", "B11")):
    its = busca("sentinel-2-l2a", poly, datas, {"eo:cloud_cover": {"lt": 25}}, n, lambda i: i.properties["eo:cloud_cover"])
    pilhas = {b: [] for b in bandas}
    def um(it):
        scl = ler(it.assets["SCL"].href, tr, w, h, Resampling.nearest)
        ok = np.isin(scl, [4, 5, 6, 7, 11])
        off = 1000 if str(it.properties.get("s2:processing_baseline", "0")) >= "04.00" else 0
        return {b: np.where(ok, (ler(it.assets[b].href, tr, w, h) - off) / 1e4, np.nan) for b in bandas}
    with cf.ThreadPoolExecutor(6) as ex:
        for r in ex.map(um, its):
            for b in bandas: pilhas[b].append(r[b])
    return {b: np.nanmedian(np.stack(v), 0) if v else None for b, v in pilhas.items()}, len(its)

lin_campus, lin_pred, lin_ano = [], [], []
for k, poly in CAMPI.items():
    tr, w, h = grade(poly)
    m_lote = msk(poly, tr, w, h); m_ent = msk(poly.buffer(1500), tr, w, h) & ~msk(poly.buffer(100), tr, w, h)
    # WorldCover 2021: copa arbórea (10) e área construída (50)
    wc = busca("esa-worldcover", poly, "2021-01-01/2021-12-31")
    arv = ler(wc[0].assets["map"].href, tr, w, h, Resampling.nearest) if wc else None
    # Sentinel-2, verão (dez a mar) 2024-25 e 2025-26
    s2, ns2 = s2_composto(poly, tr, w, h, "2024-12-01/2026-03-31", n=10, bandas=("B02", "B03", "B04", "B08"))
    ndvi = (s2["B08"] - s2["B04"]) / (s2["B08"] + s2["B04"])
    # Landsat 8/9, verão 2022-2026, temperatura de superfície
    ls = busca("landsat-c2-l2", poly, "2022-12-01/2026-03-31", {"eo:cloud_cover": {"lt": 40}, "platform": {"in": ["landsat-8", "landsat-9"]}})
    ls = [i for i in ls if i.datetime.month in (12, 1, 2, 3)]
    def lst1(it):
        st = ler(it.assets["lwir11"].href, tr, w, h); qa = ler(it.assets["qa_pixel"].href, tr, w, h, Resampling.nearest).astype("uint16")
        nuv = (qa & (1 << 1)) | (qa & (1 << 3)) | (qa & (1 << 4))
        t = np.where((st > 0) & (nuv == 0), st * 0.00341802 + 149.0 - 273.15, np.nan)
        return t - np.nanmedian(np.where(m_ent, t, np.nan))   # anomalia frente ao entorno urbano da mesma cena
    with cf.ThreadPoolExecutor(6) as ex: anoms = [a for a in ex.map(lst1, ls) if np.isfinite(a).sum() > 1000]
    lst_anom = np.nanmedian(np.stack(anoms), 0) if anoms else np.full((h, w), np.nan)
    def media(a, m): return float(np.nanmean(np.where(m, a, np.nan))) if a is not None and m.any() else np.nan
    lin_campus.append({"campus": k, "lote_ha": poly.area / 1e4, "n_predios": sum(p["campus"] == k for p in pred),
        "area_coberta_predios_m2": sum(p["area_m2"] for p in pred if p["campus"] == k),
        "copa_arborea_lote_pct": 100 * media((arv == 10).astype("float32"), m_lote) if arv is not None else np.nan,
        "construido_worldcover_lote_pct": 100 * media((arv == 50).astype("float32"), m_lote) if arv is not None else np.nan,
        "copa_arborea_entorno_pct": 100 * media((arv == 10).astype("float32"), m_ent) if arv is not None else np.nan,
        "ndvi_verao_lote": media(ndvi, m_lote), "ndvi_verao_entorno": media(ndvi, m_ent),
        "anomalia_lst_lote_C": media(lst_anom, m_lote), "cenas_s2": ns2, "cenas_landsat": len(anoms)})
    for p in [p for p in pred if p["campus"] == k]:
        mt = msk(p["geom"], tr, w, h); anel = msk(p["geom"].buffer(20), tr, w, h) & ~mt
        lin_pred.append({"campus": k, "id": p["id"], "area_m2": p["area_m2"], "altura_m": p["altura_m"], "fonte": p["fonte"],
            "copa_anel20m_pct": 100 * media((arv == 10).astype("float32"), anel) if arv is not None else np.nan,
            "ndvi_anel20m": media(ndvi, anel), "anomalia_lst_telhado_C": media(lst_anom, mt), "anomalia_lst_anel_C": media(lst_anom, anel)})
    # área construída ano a ano: IO LULC anual (classe 7) e proxy Sentinel-2 (superfície impermeável ou solo exposto)
    for it in busca("io-lulc-annual-v02", poly, "2017-01-01/2026-12-31"):
        a = ler(it.assets["data"].href, tr, w, h, Resampling.nearest)
        lin_ano.append({"campus": k, "ano": it.datetime.year if it.datetime else int(it.properties["start_datetime"][:4]), "fonte": "IO LULC",
                        "construido_ha": float(((a == 7) & m_lote).sum() * RES * RES / 1e4), "vegetacao_ha": float(((a == 2) & m_lote).sum() * RES * RES / 1e4)})
    for ano in range(2017, 2027):
        c, n = s2_composto(poly, tr, w, h, f"{ano}-01-01/{ano}-12-31", n=5, bandas=("B04", "B08", "B11"))
        if not n: continue
        nd = (c["B08"] - c["B04"]) / (c["B08"] + c["B04"]); nb = (c["B11"] - c["B08"]) / (c["B11"] + c["B08"])
        imp = (nb > 0) & (nd < 0.25) & m_lote
        lin_ano.append({"campus": k, "ano": ano, "fonte": "Sentinel-2 (NDBI>0 e NDVI<0,25)", "construido_ha": float(imp.sum() * RES * RES / 1e4),
                        "vegetacao_ha": float(((nd >= 0.5) & m_lote).sum() * RES * RES / 1e4), "cenas": n})
    # mapa
    try:
        import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
        rgb = np.clip(np.dstack([s2["B04"], s2["B03"], s2["B02"]]) / 0.15, 0, 1)
        x0, y0, x1, y1 = poly.buffer(250).bounds; ext = (tr.c, tr.c + w * RES, tr.f - h * RES, tr.f)
        fig, ax = plt.subplots(1, 3, figsize=(15, 5.2))
        for a_, img, tit, cm in [(ax[0], rgb, "Sentinel-2, verão (cor verdadeira)", None), (ax[1], ndvi, "NDVI de verão", "YlGn"), (ax[2], lst_anom, "Anomalia de temperatura de superfície (°C)", "RdBu_r")]:
            im = a_.imshow(img, extent=ext, cmap=cm, **({"vmin": -6, "vmax": 6} if cm == "RdBu_r" else {"vmin": 0, "vmax": 0.9} if cm else {}))
            for p in [p for p in pred if p["campus"] == k]:
                xs, ys = p["geom"].exterior.xy if p["geom"].geom_type == "Polygon" else p["geom"].convex_hull.exterior.xy
                a_.plot(xs, ys, color="k", lw=0.6)
            for g_ in getattr(poly, "geoms", [poly]): a_.plot(*g_.exterior.xy, color="m", lw=1)
            a_.set_xlim(x0, x1); a_.set_ylim(y0, y1); a_.set_title(tit, fontsize=9); a_.set_xticks([]); a_.set_yticks([])
            if cm: fig.colorbar(im, ax=a_, fraction=0.046)
        fig.suptitle(k); fig.tight_layout(); fig.savefig(f"{OUT}/mapa_{k.replace(' ', '_')}.png", dpi=130); plt.close(fig)
    except Exception as e: print("mapa falhou", k, e)
    print(lin_campus[-1])
pd.DataFrame(lin_campus).to_csv(f"{OUT}/campi_resumo_satelite.csv", index=False)
pd.DataFrame(lin_pred).to_csv(f"{OUT}/predios_metricas.csv", index=False)
pd.DataFrame(lin_ano).to_csv(f"{OUT}/area_construida_anual.csv", index=False)
print(pd.DataFrame(lin_ano).pivot_table(index=["campus", "fonte"], columns="ano", values="construido_ha").round(2).to_string())

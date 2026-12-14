"""Localiza os campi da UFSB no Overture Maps (dados abertos derivados do OSM e outras fontes)."""
import json, os, re, subprocess
OUT = "satelite/saida"; os.makedirs(OUT, exist_ok=True)
REC = {"itabuna_ilheus": (-39.40, -14.92, -38.98, -14.68), "porto_seguro": (-39.25, -16.55, -39.02, -16.33),
       "teixeira": (-39.85, -17.62, -39.62, -17.45)}
pad = re.compile("Sul da Bahia|UFSB|Sos[ií]genes|Paulo Freire|Jorge Amado|Reitoria", re.I)
achados = []
for nome, bb in REC.items():
    for tipo in ("land_use", "place"):
        arq = f"/tmp/{nome}_{tipo}.geojson"
        subprocess.run(["overturemaps", "download", f"--bbox={','.join(map(str, bb))}", "-f", "geojson", f"--type={tipo}", "-o", arq], check=True)
        fc = json.load(open(arq))
        for f in fc["features"]:
            p = f["properties"]; txt = json.dumps(p, ensure_ascii=False)
            cls = str(p.get("class")) + " " + str(p.get("categories"))
            if pad.search(txt) or re.search("universit|college", cls, re.I):
                nm = (p.get("names") or {}).get("primary") if isinstance(p.get("names"), dict) else p.get("names")
                achados.append({"recorte": nome, "tipo": tipo, "nome": nm, "classe": p.get("class") or p.get("categories"), "geometry": f["geometry"]})
                print(nome, tipo, nm, "|", p.get("class") or p.get("categories"), "|", f["geometry"]["type"])
json.dump({"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {k: str(v) for k, v in a.items() if k != "geometry"}, "geometry": a["geometry"]} for a in achados]},
          open(f"{OUT}/campi_candidatos.geojson", "w"), ensure_ascii=False)

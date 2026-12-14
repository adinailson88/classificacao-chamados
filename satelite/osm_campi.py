"""Localiza os campi da UFSB no OpenStreetMap e extrai os contornos dos prédios."""
import json, time, urllib.request, urllib.parse, os
OUT = "satelite/saida"; os.makedirs(OUT, exist_ok=True)
URLS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]
def overpass(q):
    for u in URLS:
        for _ in range(3):
            try:
                r = urllib.request.urlopen(u, data=urllib.parse.urlencode({"data": q}).encode(), timeout=180)
                j = json.load(r)
                if "elements" in j: return j
                print("resposta sem elements:", str(j)[:300]); time.sleep(10)
            except Exception as e:
                print("falha", u, e); time.sleep(10)
    raise SystemExit("Overpass indisponível")
BB = "(-18.6,-41.6,-13.0,-38.6)"
q1 = f"""[out:json][timeout:120];
(nwr["amenity"~"university|college"]{BB};nwr["office"="educational_institution"]{BB};);
out tags center bb;"""
cand = overpass(q1)["elements"]
import re
pad = re.compile("Sul da Bahia|UFSB|Sos[ií]genes|Paulo Freire|Jorge Amado|Maria Felipa|Reitoria", re.I)
print("universidades no recorte:", len(cand))
for e in cand: print("  ", e["type"], e["id"], e.get("tags", {}).get("name"))
cand = [e for e in cand if pad.search(" ".join(str(v) for v in e.get("tags", {}).values()))]
json.dump(cand, open(f"{OUT}/candidatos_osm.json", "w"), ensure_ascii=False, indent=1)
for e in cand:
    t = e["tags"]; c = e.get("center", {"lat": e.get("lat"), "lon": e.get("lon")})
    print(e["type"], e["id"], t.get("name"), t.get("amenity"), t.get("building"), t.get("landuse"), c)
# prédios dentro das áreas universitárias encontradas
areas = [e for e in cand if e["type"] in ("way", "relation") and (e["tags"].get("amenity") in ("university", "college") or e["tags"].get("landuse") == "education")]
res = {}
for a in areas:
    aid = a["id"] + (3600000000 if a["type"] == "relation" else 2400000000)
    q2 = f"""[out:json][timeout:120];area({aid})->.c;(way["building"](area.c);relation["building"](area.c););out tags geom;"""
    b = overpass(q2)["elements"]; res[f'{a["type"]}/{a["id"]}'] = {"nome": a["tags"].get("name"), "bounds": a.get("bounds"), "predios": b}
    print(a["tags"].get("name"), "->", len(b), "prédios"); time.sleep(5)
json.dump(res, open(f"{OUT}/predios_osm.json", "w"), ensure_ascii=False)

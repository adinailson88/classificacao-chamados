"""Baixa chuva e temperatura diárias (2015 até hoje) dos campi da UFSB.
Grava clima/clima_diario_campi.csv (ERA5 via Open-Meteo) e clima/clima_diario_campi_nasa.csv (NASA POWER, para comparação).
Só dados públicos de reanálise."""
import os, sys
AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
import clima_campi_ufsb as M
c = None
for modelo in ["era5", "era5_land", "best_match"]:
    M.MODELO_OM = modelo
    try:
        c = M.baixar_todos("open-meteo")
    except Exception as e:
        print("Open-Meteo", modelo, "falhou:", e); c = None; continue
    frac = c["chuva_mm"].notna().mean()
    print("Modelo", modelo, "fração com chuva:", round(frac, 3))
    if frac > 0.95:
        break
if c is not None:
    c.to_csv(os.path.join(AQUI, "clima_diario_campi.csv"), index=False)
    print(c.groupby("campus")["chuva_mm"].describe())
try:
    n = M.baixar_todos("nasa-power")
    n.to_csv(os.path.join(AQUI, "clima_diario_campi_nasa.csv"), index=False)
    print(n.groupby("campus")["chuva_mm"].describe())
except Exception as e:
    print("NASA POWER falhou:", e)

"""Baixa chuva e temperatura diárias (2015 até hoje) dos campi da UFSB e grava clima/clima_diario_campi.csv.
Só dados públicos de reanálise (ERA5-Land via Open-Meteo; NASA POWER como segunda fonte)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import clima_campi_ufsb as M
saida = os.path.join(os.path.dirname(os.path.abspath(__file__)), "clima_diario_campi.csv")
try:
    c = M.baixar_todos("open-meteo")
except Exception as e:
    print("Open-Meteo falhou:", e, "- tentando NASA POWER")
    c = M.baixar_todos("nasa-power")
c.to_csv(saida, index=False)
print("Linhas:", len(c)); print(c.groupby("campus")["chuva_mm"].describe())

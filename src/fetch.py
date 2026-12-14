"""Pull NYC Local Law 84 benchmarking rows (NYC Open Data dataset 5zyy-y8am).

Only the columns the peer bands need are pulled. The raw file is written to
data/ll84_raw.csv, which is gitignored: anyone can regenerate it, and the repo
only ships aggregate peer bands, never per-building results.
"""
import csv
import json
import ssl
import sys
import urllib.parse
import urllib.request
from pathlib import Path

DATASET = "https://data.cityofnewyork.us/resource/5zyy-y8am.json"
COLS = [
    "report_year", "property_id", "primary_property_type", "property_gfa_self_reported",
    "year_built", "borough", "occupancy", "number_of_buildings",
    "electricity_use_grid_purchase_1",  # kWh bought from the grid
    "natural_gas_use_kbtu", "fuel_oil_2_use_kbtu", "district_steam_use_kbtu",
    "water_use_all_water_sources",  # kgal
    "site_eui_kbtu_ft", "metered_areas_energy", "metered_areas_water",
    "default_values", "estimated_values_energy", "estimated_values_water",
]
PAGE = 50000

try:
    import certifi
    CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:  # fall back to system store
    CTX = ssl.create_default_context()


def fetch_year(year: int):
    rows, offset = [], 0
    while True:
        q = {"$select": ",".join(COLS), "report_year": str(year),
             "$limit": PAGE, "$offset": offset, "$order": "property_id"}
        url = DATASET + "?" + urllib.parse.urlencode(q)
        with urllib.request.urlopen(url, timeout=120, context=CTX) as r:
            batch = json.load(r)
        rows += batch
        if len(batch) < PAGE:
            return rows
        offset += PAGE


def main(years=(2024, 2025)):
    out = Path(__file__).resolve().parent.parent / "data" / "ll84_raw.csv"
    out.parent.mkdir(exist_ok=True)
    allrows = []
    for y in years:
        rows = fetch_year(y)
        print(f"report_year {y}: {len(rows)} rows")
        allrows += rows
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        for r in allrows:
            w.writerow({c: r.get(c, "") for c in COLS})
    print("wrote", out)


if __name__ == "__main__":
    main(tuple(int(a) for a in sys.argv[1:]) or (2024, 2025))

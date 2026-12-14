"""Build peer bands for utility use per square foot from NYC LL84 data.

Peer group = property type x size bucket x construction era. Thin groups
fall back to type x size, then type alone. Each band row carries the
percentiles (p10, p25, p50, p75, p90) and the number of buildings behind it.

Only aggregates leave this module. Per-building percentiles are computed in
memory for the findings and are never written to disk.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
MIN_N = 30
QS = [0.10, 0.25, 0.50, 0.75, 0.90]

# Plausibility bounds per square foot. Rows outside are counted as data
# quality problems and kept out of the bands.
BOUNDS = {
    "elec_kwh_sf": (0.5, 150.0),
    "fossil_kbtu_sf": (0.0, 500.0),
    "water_gal_sf": (1.0, 1000.0),
}
METRIC_LABEL = {
    "elec_kwh_sf": "grid electricity, kWh per sq ft per year",
    "fossil_kbtu_sf": "gas + #2 oil + district steam, kBtu per sq ft per year",
    "water_gal_sf": "water, gallons per sq ft per year",
}


def size_bucket(gfa: float) -> str:
    if gfa < 50_000:
        return "25-50k"
    if gfa < 100_000:
        return "50-100k"
    if gfa < 250_000:
        return "100-250k"
    return "250k+"


def era_bucket(year: float) -> str:
    if pd.isna(year) or year < 1800:
        return "unknown"
    if year < 1940:
        return "pre-1940"
    if year < 1980:
        return "1940-1979"
    if year < 2005:
        return "1980-2004"
    return "2005+"


def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s, errors="coerce")


def prepare(raw: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Return one tidy row per (report_year, property_id) with intensities and
    a per-metric 'ok_<metric>' flag, plus counts of why rows were dropped."""
    d = raw.copy()
    d["gfa"] = _num(d["property_gfa_self_reported"])
    d["year_built"] = _num(d["year_built"])
    kwh = _num(d["electricity_use_grid_purchase_1"])
    fossil = (_num(d["natural_gas_use_kbtu"]).fillna(0)
              + _num(d["fuel_oil_2_use_kbtu"]).fillna(0)
              + _num(d["district_steam_use_kbtu"]).fillna(0))
    any_fossil = (_num(d["natural_gas_use_kbtu"]).notna()
                  | _num(d["fuel_oil_2_use_kbtu"]).notna()
                  | _num(d["district_steam_use_kbtu"]).notna())
    kgal = _num(d["water_use_all_water_sources"])

    d["elec_kwh_sf"] = kwh / d["gfa"]
    d["fossil_kbtu_sf"] = fossil.where(any_fossil) / d["gfa"]
    d["water_gal_sf"] = kgal * 1000 / d["gfa"]
    d["size"] = d["gfa"].map(lambda g: size_bucket(g) if pd.notna(g) else "unknown")
    d["era"] = d["year_built"].map(era_bucket)
    d["ptype"] = d["primary_property_type"].fillna("unknown")

    base_ok = (d["gfa"] >= 25_000) & (d["default_values"] != "Yes")
    stats = {"rows": int(len(d)),
             "gfa_under_25k_or_missing": int((~(d["gfa"] >= 25_000)).sum()),
             "default_values_yes": int((d["default_values"] == "Yes").sum())}

    est_col = {"elec_kwh_sf": "estimated_values_energy",
               "fossil_kbtu_sf": "estimated_values_energy",
               "water_gal_sf": "estimated_values_water"}
    for m, (lo, hi) in BOUNDS.items():
        v = d[m]
        present = v.notna()
        not_est = d[est_col[m]] == "No"
        in_bounds = (v >= lo) & (v <= hi)
        ok = base_ok & present & not_est & in_bounds
        if m == "water_gal_sf":
            ok &= d["metered_areas_water"] == "Whole Property"
        d["ok_" + m] = ok
        stats[m] = {
            "reported": int(present.sum()),
            "estimated_or_unchecked": int((present & ~not_est).sum()),
            "out_of_bounds": int((present & ~in_bounds).sum()),
            "clean": int(ok.sum()),
        }
    return d, stats


def build_bands(d: pd.DataFrame, year: int) -> pd.DataFrame:
    rows = []
    y = d[d["report_year"] == year]
    for m in BOUNDS:
        c = y[y["ok_" + m]]
        for keys, level in ((["ptype", "size", "era"], "type+size+era"),
                            (["ptype", "size"], "type+size"),
                            (["ptype"], "type")):
            for k, g in c.groupby(keys):
                if len(g) < MIN_N:
                    continue
                k = k if isinstance(k, tuple) else (k,)
                q = g[m].quantile(QS).to_numpy()
                row = {"metric": m, "level": level, "n": len(g),
                       "ptype": k[0],
                       "size": k[1] if len(k) > 1 else "*",
                       "era": k[2] if len(k) > 2 else "*"}
                row.update({f"p{int(qq*100)}": round(float(x), 3) for qq, x in zip(QS, q)})
                rows.append(row)
    return pd.DataFrame(rows)


def lookup(bands: pd.DataFrame, metric: str, ptype: str, gfa: float, year_built: float):
    """Most specific band with enough buildings, or None."""
    s, e = size_bucket(gfa), era_bucket(year_built)
    b = bands[bands["metric"] == metric]
    for level, cond in (("type+size+era", (b.ptype == ptype) & (b["size"] == s) & (b.era == e)),
                        ("type+size", (b.ptype == ptype) & (b["size"] == s) & (b.era == "*")),
                        ("type", (b.ptype == ptype) & (b["size"] == "*"))):
        hit = b[cond & (b.level == level)]
        if len(hit):
            return hit.iloc[0].to_dict()
    return None


def peer_rank(d: pd.DataFrame, metric: str, year: int) -> pd.Series:
    """Percentile rank of each clean building within its type+size+era group
    (falls back to type+size when the group is thin). In memory only."""
    y = d[(d["report_year"] == year) & d["ok_" + metric]].copy()
    fine = y.groupby(["ptype", "size", "era"])[metric]
    coarse = y.groupby(["ptype", "size"])[metric]
    n_fine = fine.transform("size")
    r = fine.rank(pct=True).where(n_fine >= MIN_N, coarse.rank(pct=True))
    n_coarse = coarse.transform("size")
    r = r.where((n_fine >= MIN_N) | (n_coarse >= MIN_N))
    return pd.Series(r.values, index=y["property_id"].values).dropna()


def main():
    raw = pd.read_csv(ROOT / "data" / "ll84_raw.csv", low_memory=False)
    d, stats = prepare(raw)
    years = sorted(d["report_year"].unique())
    latest = int(years[-1])
    bands = build_bands(d, latest)
    out = ROOT / "out"
    out.mkdir(exist_ok=True)
    bands.to_csv(out / f"peer_bands_{latest}.csv", index=False)
    (out / "data_quality.json").write_text(json.dumps(
        {str(y): prepare(raw[raw.report_year == y])[1] for y in years}, indent=2))
    print(f"wrote {len(bands)} band rows for report_year {latest}")


if __name__ == "__main__":
    main()

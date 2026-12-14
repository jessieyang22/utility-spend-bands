"""Aggregate findings from the LL84 peer bands. Writes out/findings.json.

Everything written here is an aggregate across many buildings. No building
IDs, addresses, or per-building scores are written.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from bands import BOUNDS, MIN_N, peer_rank, prepare

ROOT = Path(__file__).resolve().parent.parent

# NYC DEP, FY2027 (from July 1, 2026): water $5.35 per 100 cu ft and sewer
# billed at 159% of water, so 5.35 * 2.59 = $13.86 per 100 cu ft (748 gal).
WATER_SEWER_PER_CCF = 5.35 * 2.59
GAL_PER_CCF = 748.0
WATER_SEWER_PER_KGAL = WATER_SEWER_PER_CCF / GAL_PER_CCF * 1000


def dispersion(d: pd.DataFrame, year: int, ptype: str) -> dict:
    out = {}
    y = d[(d.report_year == year) & (d.ptype == ptype)]
    for m in BOUNDS:
        v = y.loc[y["ok_" + m], m]
        q = v.quantile([0.1, 0.5, 0.9])
        # within-cell spread: median p90/p10 across type+size+era cells
        cells = y[y["ok_" + m]].groupby(["size", "era"])[m]
        ratios = [g.quantile(0.9) / g.quantile(0.1) for _, g in cells if len(g) >= MIN_N and g.quantile(0.1) > 0]
        out[m] = {"n": int(len(v)), "p10": round(q[0.1], 2), "p50": round(q[0.5], 2),
                  "p90": round(q[0.9], 2), "p90_over_p10": round(q[0.9] / q[0.1], 2),
                  "median_cell_p90_over_p10": round(float(np.median(ratios)), 2) if ratios else None,
                  "cells": len(ratios)}
    return out


def persistence(d: pd.DataFrame, metric: str, y0: int, y1: int, ptype: str | None = None) -> dict:
    dd = d if ptype is None else d[d.ptype == ptype]
    r0, r1 = peer_rank(dd, metric, y0), peer_rank(dd, metric, y1)
    r0 = r0[~r0.index.duplicated()]
    r1 = r1[~r1.index.duplicated()]
    both = pd.concat([r0.rename("r0"), r1.rename("r1")], axis=1, join="inner")
    top0 = both[both.r0 > 0.9]
    bot0 = both[both.r0 <= 0.5]
    return {
        "buildings_in_both_years": int(len(both)),
        "spearman_rank_corr": round(float(both.r0.corr(both.r1, method="spearman")), 3),
        "top_decile_y0": int(len(top0)),
        "top_decile_still_top_decile_y1": round(float((top0.r1 > 0.9).mean()), 3),
        "top_decile_still_above_p75_y1": round(float((top0.r1 > 0.75).mean()), 3),
        "below_median_y0_jump_to_top_decile_y1": round(float((bot0.r1 > 0.9).mean()), 4),
    }


def water_excess_dollars(d: pd.DataFrame, year: int, ptype: str) -> dict:
    """For buildings above p90 of their peer cell, gallons above the cell
    median, priced at the NYC water+sewer rate. Aggregates only."""
    y = d[(d.report_year == year) & (d.ptype == ptype) & d.ok_water_gal_sf].copy()
    g = y.groupby(["size", "era"])["water_gal_sf"]
    y["n"] = g.transform("size")
    y["p50"] = g.transform("median")
    y["p90"] = g.transform(lambda s: s.quantile(0.9))
    y = y[y.n >= MIN_N]
    hi = y[y.water_gal_sf > y.p90]
    excess_kgal = (hi.water_gal_sf - hi.p50) * hi.gfa / 1000
    dollars = excess_kgal * WATER_SEWER_PER_KGAL
    return {
        "rate_per_kgal": round(WATER_SEWER_PER_KGAL, 2),
        "buildings_scored": int(len(y)),
        "buildings_above_cell_p90": int(len(hi)),
        "median_excess_dollars_per_building": round(float(dollars.median()), 0),
        "p25_excess_dollars": round(float(dollars.quantile(0.25)), 0),
        "p75_excess_dollars": round(float(dollars.quantile(0.75)), 0),
        "total_excess_dollars": round(float(dollars.sum()), 0),
        "median_gfa_of_flagged": round(float(hi.gfa.median()), 0),
    }


def main():
    raw = pd.read_csv(ROOT / "data" / "ll84_raw.csv", low_memory=False)
    d, _ = prepare(raw)
    mf = "Multifamily Housing"
    res = {
        "dispersion_2025_multifamily": dispersion(d, 2025, mf),
        "dispersion_2025_office": dispersion(d, 2025, "Office"),
        "persistence_2024_to_2025_multifamily": {m: persistence(d, m, 2024, 2025, mf) for m in BOUNDS},
        "persistence_2024_to_2025_all_types": {m: persistence(d, m, 2024, 2025) for m in BOUNDS},
        "water_excess_2025_multifamily": water_excess_dollars(d, 2025, mf),
    }
    (ROOT / "out" / "findings.json").write_text(json.dumps(res, indent=2))
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()

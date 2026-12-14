"""Audit a property's utility invoices against NYC LL84 peer bands.

Usage:
    python3 src/audit.py samples/sample_property.json [out/peer_bands_2025.csv]

Input JSON:
    {"property": {"name": "...", "type": "Multifamily Housing",
                  "gfa": 60000, "year_built": 1925},
     "invoices": [{"id": "...", "utility": "water", "period": "2025-01",
                   "usage": 1830, "unit": "ccf", "amount": 25364.0}, ...]}

utility is one of electric (kWh), gas (therm), water (ccf or kgal).
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median

import numpy as np
import pandas as pd

from bands import lookup

ROOT = Path(__file__).resolve().parent.parent

UTILITY_METRIC = {"electric": "elec_kwh_sf", "gas": "fossil_kbtu_sf", "water": "water_gal_sf"}
TO_BAND_UNIT = {  # multiply usage by this to get the band's unit
    ("electric", "kwh"): 1.0,
    ("gas", "therm"): 100.0,      # 1 therm = 100 kBtu
    ("water", "kgal"): 1000.0,    # gallons
    ("water", "ccf"): 748.0,      # 100 cu ft = 748 gallons
}
SPIKE_X = 2.0       # month usage vs median of the other months
# Gas is mostly space heat in NYC, so winter months are 3-6x summer months by
# design. A flat month-vs-month spike test would flag every January.
SPIKE_UTILITIES = {"water", "electric"}
RATE_DEV = 0.25     # implied $/unit vs the property's median rate


def percentile_in_band(x: float, band: dict) -> float:
    """Piecewise-linear percentile from the band's p10..p90 knots, clamped
    to 0.05 below p10 and 0.95 above p90 (we only know it is outside)."""
    knots_q = [0.10, 0.25, 0.50, 0.75, 0.90]
    knots_v = [band[f"p{int(q*100)}"] for q in knots_q]
    if x < knots_v[0]:
        return 0.05
    if x > knots_v[-1]:
        return 0.95
    return float(np.interp(x, knots_v, knots_q))


def audit(spec: dict, bands: pd.DataFrame) -> dict:
    p = spec["property"]
    flags, by_util = [], defaultdict(list)

    # duplicate invoices: same utility, period, usage and amount
    seen = {}
    for inv in spec["invoices"]:
        key = (inv["utility"], inv["period"], inv["usage"], inv["amount"])
        if key in seen:
            flags.append({"flag": "DUPLICATE_INVOICE", "utility": inv["utility"],
                          "invoice": inv["id"], "matches": seen[key],
                          "dollars_at_risk": inv["amount"]})
            continue
        seen[key] = inv["id"]
        by_util[inv["utility"]].append(inv)

    summary = {}
    for util, invs in by_util.items():
        metric = UTILITY_METRIC[util]
        conv = [TO_BAND_UNIT[(util, i["unit"].lower())] for i in invs]
        usage = [i["usage"] * c for i, c in zip(invs, conv)]
        months = sorted({i["period"] for i in invs})
        rates = [i["amount"] / u for i, u in zip(invs, usage) if u > 0]
        med_rate = median(rates) if rates else None

        if len(months) < 12:
            flags.append({"flag": "MISSING_MONTHS", "utility": util,
                          "months_present": len(months),
                          "note": "annualized from the months present"})
        for i, u in zip(invs, usage):
            others = [x for j, x in zip(invs, usage) if j is not i]
            if util in SPIKE_UTILITIES and others and u > SPIKE_X * median(others):
                flags.append({"flag": "USAGE_SPIKE", "utility": util, "invoice": i["id"],
                              "period": i["period"],
                              "usage_vs_other_month_median": round(u / median(others), 2),
                              "dollars_above_typical_month":
                                  round((u - median(others)) * med_rate, 2)})
            if med_rate and u > 0:
                r = i["amount"] / u
                if abs(r / med_rate - 1) > RATE_DEV:
                    flags.append({"flag": "RATE_OUTLIER", "utility": util, "invoice": i["id"],
                                  "period": i["period"],
                                  "implied_rate_vs_median": round(r / med_rate, 2),
                                  "dollars_vs_median_rate": round(i["amount"] - u * med_rate, 2)})

        annual = sum(usage) * 12 / len(months)
        intensity = annual / p["gfa"]
        band = lookup(bands, metric, p["type"], p["gfa"], p.get("year_built", float("nan")))
        row = {"annualized_usage_band_unit": round(annual, 1), "per_sqft": round(intensity, 3),
               "invoices": len(invs), "median_rate_per_band_unit": med_rate}
        if band:
            pct = percentile_in_band(intensity, band)
            row.update({"peer_level": band["level"], "peer_n": int(band["n"]),
                        "peer_p50": band["p50"], "peer_p90": band["p90"],
                        "peer_percentile": round(pct, 3)})
            if intensity > band["p90"]:
                excess = (intensity - band["p50"]) * p["gfa"] * (med_rate or 0)
                flags.append({"flag": "ABOVE_PEER_P90", "utility": util,
                              "per_sqft": round(intensity, 2), "peer_p90": band["p90"],
                              "annual_dollars_above_peer_median": round(excess, 0)})
            elif intensity < band["p10"]:
                flags.append({"flag": "BELOW_PEER_P10", "utility": util,
                              "per_sqft": round(intensity, 2), "peer_p10": band["p10"],
                              "note": "check for missing meters or bills not yet received"})
        summary[util] = row
    return {"property": p, "summary": summary, "flags": flags}


def main(argv):
    spec = json.loads(Path(argv[1]).read_text())
    bpath = Path(argv[2]) if len(argv) > 2 else ROOT / "out" / "peer_bands_2025.csv"
    res = audit(spec, pd.read_csv(bpath))
    print(json.dumps(res, indent=2, default=float))
    return res


if __name__ == "__main__":
    main(sys.argv)

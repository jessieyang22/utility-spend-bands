import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from audit import audit, percentile_in_band  # noqa: E402
from bands import build_bands, era_bucket, lookup, prepare, size_bucket  # noqa: E402


def fake_raw(n=200, seed=0):
    rng = np.random.default_rng(seed)
    gfa = rng.uniform(30_000, 45_000, n)
    return pd.DataFrame({
        "report_year": 2025, "property_id": np.arange(n),
        "primary_property_type": "Multifamily Housing",
        "property_gfa_self_reported": gfa, "year_built": 1925, "borough": "BROOKLYN",
        "occupancy": 100, "number_of_buildings": 1,
        "electricity_use_grid_purchase_1": gfa * rng.uniform(3, 6, n),
        "natural_gas_use_kbtu": gfa * rng.uniform(40, 80, n),
        "fuel_oil_2_use_kbtu": np.nan, "district_steam_use_kbtu": np.nan,
        "water_use_all_water_sources": gfa * rng.uniform(30, 90, n) / 1000,
        "site_eui_kbtu_ft": 80, "metered_areas_energy": "Whole Property",
        "metered_areas_water": "Whole Property", "default_values": "No",
        "estimated_values_energy": "No", "estimated_values_water": "No",
    })


def test_buckets():
    assert size_bucket(30_000) == "25-50k"
    assert size_bucket(250_000) == "250k+"
    assert era_bucket(1925) == "pre-1940"
    assert era_bucket(float("nan")) == "unknown"


def test_prepare_drops_bad_rows():
    raw = fake_raw(50)
    raw.loc[0, "default_values"] = "Yes"
    raw.loc[1, "estimated_values_water"] = "Yes"
    raw.loc[2, "water_use_all_water_sources"] = 0
    raw.loc[3, "property_gfa_self_reported"] = 10_000
    d, stats = prepare(raw)
    assert not d.loc[0, "ok_water_gal_sf"]
    assert not d.loc[1, "ok_water_gal_sf"] and d.loc[1, "ok_elec_kwh_sf"]
    assert not d.loc[2, "ok_water_gal_sf"]
    assert not d.loc[3, "ok_elec_kwh_sf"]
    assert stats["water_gal_sf"]["clean"] == 46


def test_bands_and_lookup():
    d, _ = prepare(fake_raw())
    b = build_bands(d, 2025)
    band = lookup(b, "water_gal_sf", "Multifamily Housing", 40_000, 1925)
    assert band["level"] == "type+size+era"
    assert 30 <= band["p10"] < band["p50"] < band["p90"] <= 90
    assert lookup(b, "water_gal_sf", "Office", 40_000, 1925) is None


def test_percentile_in_band():
    band = {"p10": 10, "p25": 20, "p50": 30, "p75": 40, "p90": 50}
    assert percentile_in_band(30, band) == pytest.approx(0.5)
    assert percentile_in_band(5, band) == 0.05
    assert percentile_in_band(99, band) == 0.95


def test_audit_flags():
    d, _ = prepare(fake_raw())
    b = build_bands(d, 2025)
    gfa = 40_000
    inv = []
    for m in range(1, 13):
        kgal = gfa * 200 / 12 / 1000  # 200 gal/sf/yr, far above the fake p90
        if m == 6:
            kgal *= 3
        amt = kgal * 18.5 * (1.5 if m == 9 else 1)
        inv.append({"id": f"W{m}", "utility": "water", "period": f"2025-{m:02d}",
                    "usage": kgal, "unit": "kgal", "amount": amt})
    inv.append(dict(inv[0], id="W1-copy"))
    res = audit({"property": {"type": "Multifamily Housing", "gfa": gfa, "year_built": 1925},
                 "invoices": inv}, b)
    kinds = {f["flag"] for f in res["flags"]}
    assert {"DUPLICATE_INVOICE", "USAGE_SPIKE", "RATE_OUTLIER", "ABOVE_PEER_P90"} <= kinds
    assert res["summary"]["water"]["invoices"] == 12  # duplicate not double counted


def test_gas_seasonality_not_flagged():
    d, _ = prepare(fake_raw())
    b = build_bands(d, 2025)
    therms = [5000, 4500, 3500, 2000, 800, 500, 500, 500, 800, 2000, 3500, 4500]
    inv = [{"id": f"G{m}", "utility": "gas", "period": f"2025-{m:02d}", "usage": t,
            "unit": "therm", "amount": t * 1.4} for m, t in enumerate(therms, 1)]
    res = audit({"property": {"type": "Multifamily Housing", "gfa": 40_000, "year_built": 1925},
                 "invoices": inv}, b)
    assert not [f for f in res["flags"] if f["flag"] == "USAGE_SPIKE"]

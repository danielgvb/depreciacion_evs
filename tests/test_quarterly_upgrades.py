"""Tests for RUNT 2.0 open data sync, macro powertrain weight raking, and quarterly catalog audit."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from ev_index.clean.catalog_audit import (
    audit_unmatched_catalog_candidates,
    render_catalog_audit_markdown,
)
from ev_index.index.aggregation import build_multilayer_index
from ev_index.ingest.runt_open_data import (
    build_runt_fleet_summary,
    compute_runt_macro_shares,
    parse_runt_socrata_rows,
)
from ev_index.models import VehicleCatalog, load_yaml_config
from tests.test_index_axioms import _sample_inputs

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_runt_socrata_parsing_summary_and_macro_shares() -> None:
    payload = [
        {"a_o_registro": "2024", "combustible": "ELECTRICO", "clase": "AUTOMOVIL", "units_registered": "3000"},
        {"a_o_registro": "2024", "combustible": "GASO ELEC", "clase": "CAMIONETA", "units_registered": "7000"},
        {"a_o_registro": "2025", "combustible": "ELECTRICO", "clase": "CAMIONETA", "units_registered": "25000"},
        {"a_o_registro": "2025", "combustible": "GASO ELEC", "clase": "CAMIONETA", "units_registered": "55000"},
        {"a_o_registro": "2026", "combustible": "ELECTRICO", "clase": "AUTOMOVIL", "units_registered": "5000"},
        {"a_o_registro": "2026", "combustible": "DIES ELEC", "clase": "CAMPERO", "units_registered": "15000"},
        # Non-passenger class should be excluded
        {"a_o_registro": "2026", "combustible": "ELECTRICO", "clase": "MOTOCICLETA", "units_registered": "9999"},
    ]
    runt_df = parse_runt_socrata_rows(payload, fetched_at_utc="2026-12-23T12:00:00Z")
    assert set(runt_df["vehicle_class"]).issubset({"AUTOMOVIL", "CAMIONETA", "CAMPERO"})
    assert int(runt_df["units_registered"].sum()) == 110_000

    summary = build_runt_fleet_summary(runt_df)
    yr26 = summary[summary["registration_year"] == 2026]
    assert np.isclose(yr26["annual_share"].sum(), 1.0, atol=1e-6)
    assert np.isclose(yr26["cumulative_fleet_share"].sum(), 1.0, atol=1e-6)

    # Trailing 2 years (2025 + 2026): BEV = 30,000, HEV_PHEV = 70,000 -> 30% / 70%
    shares = compute_runt_macro_shares(runt_df, trailing_years=2)
    assert shares is not None
    assert np.isclose(shares["BEV"], 0.30, atol=1e-9)
    assert np.isclose(shares["HEV_PHEV"], 0.70, atol=1e-9)


def test_runt_macro_weight_raking_preserves_cpi_identities() -> None:
    elem, andemos, params = _sample_inputs()
    target_macro = {"BEV": 0.32, "HEV_PHEV": 0.68}
    idx, weights, _ = build_multilayer_index(
        elementary_df=elem,
        andemos_df=andemos,
        index_params=params,
        runt_macro_shares=target_macro,
    )
    assert np.isclose(weights["basket_weight"].sum(), 1.0, atol=1e-12)
    assert bool(weights["runt_macro_raked"].all()) is True

    bev_w = float(weights.loc[weights["powertrain"] == "BEV", "basket_weight"].sum())
    hev_phev_w = float(weights.loc[weights["powertrain"] != "BEV", "basket_weight"].sum())
    new_w = float(weights.loc[weights["condition"] == "NEW", "basket_weight"].sum())
    assert np.isclose(bev_w, 0.32, atol=1e-9)
    assert np.isclose(hev_phev_w, 0.68, atol=1e-9)
    assert np.isclose(new_w, 0.55, atol=1e-9)

    # Verify exact multi-layer rollup and contribution additivity still hold
    w43 = idx[idx["period"] == "2026-W43"]
    head_row = w43[w43["layer"] == "0_headline"].iloc[0]
    for layer_name in ["1_brand", "parallel_powertrain", "parallel_condition"]:
        sub = w43[w43["layer"] == layer_name]
        assert np.isclose((sub["basket_weight"] * sub["index_value"]).sum(), head_row["index_value"], atol=1e-9)
        assert np.isclose(sub["headline_contribution_pp"].sum(), head_row["pct_change_period"], atol=1e-9)


def test_catalog_audit_deduplicates_and_generates_yaml() -> None:
    catalog = VehicleCatalog.from_yaml(REPO_ROOT / "data" / "reference" / "vehicle_catalog.yml")
    params = load_yaml_config(REPO_ROOT / "config" / "index_params.yml")

    rows = []
    # 3 distinct vehicles of an uncataloged EV model ("Geely EX5"), each appearing across 2 weeks
    for wk in ("2026-W51", "2026-W52"):
        for idx_num in range(1, 4):
            rows.append(
                {
                    "iso_week": wk,
                    "item_id": f"VTN500{idx_num}",
                    "title": f"Geely EX5 Eléctrico 2026 #{idx_num}",
                    "price_cop": 125_000_000.0 + idx_num * 5_000_000.0,
                    "currency_id": "COP",
                    "brand_raw": "Geely",
                    "model_raw": "EX5",
                    "trim_raw": None,
                    "fuel_raw": "Eléctrico",
                }
            )
        # Generic placeholder must be ignored
        rows.append(
            {
                "iso_week": wk,
                "item_id": "VTN9999",
                "title": "Toyota Otros Modelos Eléctrico 2025",
                "price_cop": 140_000_000.0,
                "currency_id": "COP",
                "brand_raw": "Toyota",
                "model_raw": "Otros Modelos",
                "trim_raw": None,
                "fuel_raw": "Eléctrico",
            }
        )

    candidates = audit_unmatched_catalog_candidates(
        raw_df=pd.DataFrame(rows),
        catalog=catalog,
        index_params=params,
        trailing_weeks=12,
        min_unique_vehicles=3,
    )
    assert len(candidates) == 1
    assert candidates.iloc[0]["brand_raw"] == "Geely"
    assert candidates.iloc[0]["model_raw"] == "EX5"
    assert int(candidates.iloc[0]["unique_vehicles"]) == 3  # Deduplicated across W51 & W52!
    assert candidates.iloc[0]["suggested_powertrain"] == "BEV"

    md = render_catalog_audit_markdown(candidates)
    assert "Geely" in md and "EX5" in md and "```yaml" in md

"""End-to-end Bronze -> Silver -> Gold CPI & Depreciation orchestration pipeline."""

from __future__ import annotations

import copy
from pathlib import Path

import pandas as pd

from ev_index.clean.outliers import clean_and_filter_panel
from ev_index.index.aggregation import build_multilayer_index
from ev_index.index.depreciation import compute_depreciation_curves
from ev_index.index.elementary import (
    compute_elementary_aggregates,
    compute_matched_listing_index,
)
from ev_index.index.quality_adjust import apply_mileage_quality_adjustment
from ev_index.ingest.andemos_loader import load_andemos_registrations
from ev_index.ingest.creg_fuel import build_creg_fuel_outputs
from ev_index.ingest.runt_open_data import (
    build_runt_fleet_summary,
    compute_runt_macro_shares,
    load_runt_registrations,
)
from ev_index.ingest.storage import read_all_snapshots
from ev_index.models import VehicleCatalog, load_yaml_config


def run_full_build(
    repo_root: Path,
    exclude_synthetic_if_live_present: bool = True,
) -> dict[str, pd.DataFrame]:
    """Execute the full statistical build and write Silver Parquet + Gold public CSVs."""
    root = Path(repo_root)
    params = load_yaml_config(root / "config" / "index_params.yml")
    catalog = VehicleCatalog.from_yaml(root / "data" / "reference" / "vehicle_catalog.yml")
    andemos_df = load_andemos_registrations(
        root / "data" / "raw" / "andemos" / "registrations_monthly.csv"
    )
    runt_df = load_runt_registrations(
        root / "data" / "raw" / "runt" / "runt_ev_registrations_annual.csv"
    )
    use_runt = bool(params.get("aggregation", {}).get("enable_runt_powertrain_raking", True))
    runt_trailing_yrs = int(params.get("aggregation", {}).get("runt_trailing_years", 2))
    runt_macro_shares = (
        compute_runt_macro_shares(runt_df, trailing_years=runt_trailing_yrs)
        if use_runt
        else None
    )
    raw_df = read_all_snapshots(
        root / "data" / "raw" / "mercadolibre",
        exclude_synthetic_if_live_present=exclude_synthetic_if_live_present,
    )

    # 1. Bronze -> Silver cleaning & outlier filtering
    silver_df, audit_df = clean_and_filter_panel(
        raw_df=raw_df,
        catalog=catalog,
        index_params=params,
    )

    # 2. Intra-stratum mileage quality adjustment
    adjusted_df = apply_mileage_quality_adjustment(silver_df, index_params=params)

    processed_dir = root / "data" / "processed"
    processed_dir.mkdir(parents=True, exist_ok=True)
    adjusted_df.to_parquet(processed_dir / "listings_panel.parquet", index=False)

    # 3. Weekly & Monthly Stage 1 (Jevons) + Stage 2 (Chained Modified Laspeyres)
    elem_weekly = compute_elementary_aggregates(adjusted_df, period_col="iso_week")
    idx_weekly, weights_weekly, _ = build_multilayer_index(
        elementary_df=elem_weekly,
        andemos_df=andemos_df,
        index_params=params,
        runt_macro_shares=runt_macro_shares,
    )

    elem_monthly = compute_elementary_aggregates(adjusted_df, period_col="year_month")
    monthly_params = copy.deepcopy(params)
    monthly_params["index_metadata"]["base_period"] = str(elem_monthly["period"].min())
    idx_monthly, weights_monthly, _ = build_multilayer_index(
        elementary_df=elem_monthly,
        andemos_df=andemos_df,
        index_params=monthly_params,
        runt_macro_shares=runt_macro_shares,
    )

    index_levels = pd.concat([idx_weekly, idx_monthly], ignore_index=True)

    # Separate clean contributions view for upper/parallel layers
    contrib_layers = {
        "0_headline",
        "1_brand",
        "2_model",
        "parallel_powertrain",
        "parallel_condition",
        "parallel_hybrid_subtype",
    }
    contributions = index_levels[index_levels["layer"].isin(contrib_layers)][
        [
            "frequency",
            "period",
            "layer",
            "group_id",
            "parent_group_id",
            "basket_weight",
            "pct_change_period",
            "headline_contribution_pp",
        ]
    ].reset_index(drop=True)

    # 4. Cohort Depreciation & Age-Retention Curves
    depreciation_df = compute_depreciation_curves(
        adjusted_df=adjusted_df,
        index_levels_df=idx_weekly,
        period_col="iso_week",
    )

    # 5. Peer-Review Robustness & Sensitivity Suite (Weekly)
    matched_weekly = compute_matched_listing_index(
        adjusted_df=adjusted_df,
        period_col="iso_week",
        base_value=float(params["index_metadata"].get("base_index_value", 100.0)),
    )

    head_wk = idx_weekly[idx_weekly["layer"] == "0_headline"][
        ["period", "index_value", "pct_change_period", "n_obs", "imputed_weight_share"]
    ].rename(
        columns={
            "index_value": "headline_index",
            "pct_change_period": "headline_pct_change",
        }
    )
    diag = head_wk.merge(
        matched_weekly[["period", "matched_pairs_count", "matched_jevons_index"]],
        on="period",
        how="left",
    )

    # Ex-MHEV sensitivity series
    ex_mhev_df = adjusted_df[adjusted_df["hybrid_subtype"] != "MHEV"]
    if not ex_mhev_df.empty:
        elem_ex = compute_elementary_aggregates(ex_mhev_df, period_col="iso_week")
        idx_ex, _, _ = build_multilayer_index(
            elementary_df=elem_ex,
            andemos_df=andemos_df,
            index_params=params,
            runt_macro_shares=runt_macro_shares,
        )
        ex_head = idx_ex[idx_ex["layer"] == "0_headline"][["period", "index_value"]].rename(
            columns={"index_value": "ex_mhev_headline_index"}
        )
        diag = diag.merge(ex_head, on="period", how="left")

    # Alpha_NEW sensitivity grid
    for alpha in params["aggregation"].get("sensitivity_alpha_new_grid", [0.0, 0.5, 1.0]):
        idx_a, _, _ = build_multilayer_index(
            elementary_df=elem_weekly,
            andemos_df=andemos_df,
            index_params=params,
            alpha_new_override=float(alpha),
            runt_macro_shares=runt_macro_shares,
        )
        col_name = f"index_alpha_new_{int(round(float(alpha) * 100)):03d}"
        a_head = idx_a[idx_a["layer"] == "0_headline"][["period", "index_value"]].rename(
            columns={"index_value": col_name}
        )
        diag = diag.merge(a_head, on="period", how="left")

    # 6. Write Gold public CSV artifacts
    public_dir = root / "data" / "public"
    public_dir.mkdir(parents=True, exist_ok=True)

    index_levels.round(6).to_csv(public_dir / "index_levels.csv", index=False)
    contributions.round(6).to_csv(public_dir / "index_contributions.csv", index=False)
    weights_weekly.round(6).to_csv(public_dir / "basket_weights.csv", index=False)
    depreciation_df.to_csv(public_dir / "depreciation_curves.csv", index=False)
    diag.round(6).to_csv(public_dir / "diagnostics_summary.csv", index=False)
    audit_df.to_csv(public_dir / "cleaning_audit.csv", index=False)

    # 7. Rebuild CREG liquid fuel Gold CSVs if raw CREG dataset is present
    outputs: dict[str, pd.DataFrame] = {
        "silver_panel": adjusted_df,
        "index_levels": index_levels,
        "contributions": contributions,
        "basket_weights": weights_weekly,
        "basket_weights_monthly": weights_monthly,
        "depreciation_curves": depreciation_df,
        "diagnostics": diag,
        "cleaning_audit": audit_df,
    }
    fuel_outputs = build_creg_fuel_outputs(repo_root=root)
    if fuel_outputs is not None:
        outputs["fuel_prices_city"], outputs["fuel_price_indices"] = fuel_outputs

    if runt_df is not None and not runt_df.empty:
        runt_summary = build_runt_fleet_summary(runt_df)
        runt_summary.to_csv(public_dir / "runt_ev_fleet_summary.csv", index=False)
        outputs["runt_ev_fleet_summary"] = runt_summary

    return outputs

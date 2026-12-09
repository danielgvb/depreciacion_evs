"""Bronze-to-Silver cleaning pipeline with keyword, bound, and MAD log-price outlier filters."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from ev_index.clean.matcher import CanonicalVehicleMatcher
from ev_index.clean.normalize import (
    classify_condition_and_age_stratum,
    normalize_cop_price,
    strip_accents_lower,
)
from ev_index.models import VehicleCatalog


def flag_mad_outliers(
    log_prices: pd.Series,
    z_threshold: float = 3.5,
    min_obs: int = 5,
) -> pd.Series:
    """Compute boolean outlier mask using Modified Z-Score (MAD) on log prices."""
    if len(log_prices) < min_obs:
        return pd.Series(False, index=log_prices.index)

    med = float(log_prices.median())
    abs_dev = (log_prices - med).abs()
    mad = float(abs_dev.median())

    if mad < 1e-9:
        # When >50% of listings share an identical MSRP, fall back to a wide 35% log-band
        return abs_dev > 0.35

    mod_z = 0.6745 * abs_dev / mad
    return mod_z > z_threshold


def clean_and_filter_panel(
    raw_df: pd.DataFrame,
    catalog: VehicleCatalog,
    index_params: dict[str, Any],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Clean raw weekly snapshots into the canonical Silver panel and a peer-review audit table."""
    if raw_df.empty:
        raise ValueError("Cannot clean an empty raw listings DataFrame.")

    out_cfg = index_params["outlier_filtering"]
    scope_cfg = index_params["scope"]
    include_mhev = bool(scope_cfg.get("include_mhev_in_headline", True))
    allowed_pts = set(scope_cfg.get("allowed_powertrains", ["BEV", "PHEV", "HEV"]))
    rescale_trunc = bool(out_cfg.get("rescale_truncated_thousands", True))
    g_min = float(out_cfg.get("global_min_price_cop", 32_000_000))
    g_max = float(out_cfg.get("global_max_price_cop", 950_000_000))
    excluded_kws = [strip_accents_lower(k) for k in out_cfg.get("excluded_title_keywords", [])]

    matcher = CanonicalVehicleMatcher(catalog)

    # Deduplicate within each weekly snapshot by item_id
    df = raw_df.drop_duplicates(subset=["iso_week", "item_id"], keep="last").copy()

    records_clean: list[dict[str, Any]] = []
    audit_events: list[dict[str, Any]] = []

    for row in df.to_dict(orient="records"):
        week = str(row["iso_week"])
        item_id = str(row["item_id"])
        title_norm = strip_accents_lower(row.get("title"))

        if any(kw in title_norm for kw in excluded_kws if kw):
            audit_events.append({"iso_week": week, "item_id": item_id, "status": "dropped_excluded_keyword"})
            continue

        norm_price, was_rescaled, price_err = normalize_cop_price(
            row.get("price_cop"),
            row.get("currency_id"),
            rescale_truncated_thousands=rescale_trunc,
        )
        if price_err is not None or norm_price is None:
            audit_events.append({"iso_week": week, "item_id": item_id, "status": f"dropped_{price_err}"})
            continue

        matched = matcher.match(
            brand_raw=row.get("brand_raw"),
            model_raw=row.get("model_raw"),
            trim_raw=row.get("trim_raw"),
            title=row.get("title"),
            fuel_raw=row.get("fuel_raw"),
        )
        if matched is None:
            audit_events.append({"iso_week": week, "item_id": item_id, "status": "dropped_unmatched_model"})
            continue

        if matched.powertrain not in allowed_pts:
            audit_events.append({"iso_week": week, "item_id": item_id, "status": "dropped_out_of_scope_powertrain"})
            continue

        if not include_mhev and matched.hybrid_subtype == "MHEV":
            audit_events.append({"iso_week": week, "item_id": item_id, "status": "dropped_mhev_excluded"})
            continue

        low_bound = max(g_min, matched.min_price_cop)
        high_bound = min(g_max, matched.max_price_cop)
        if not (low_bound <= norm_price <= high_bound):
            audit_events.append({"iso_week": week, "item_id": item_id, "status": "dropped_price_bounds"})
            continue

        cond, veh_age, age_stratum, ref_km = classify_condition_and_age_stratum(
            iso_week=week,
            model_year=row.get("model_year"),
            kilometers=row.get("kilometers"),
            condition_raw=row.get("condition_raw"),
            index_params=index_params,
        )
        if cond is None or age_stratum is None or veh_age is None or ref_km is None:
            audit_events.append({"iso_week": week, "item_id": item_id, "status": "dropped_invalid_age_or_km"})
            continue

        km_clean = 0.0 if cond == "NEW" else float(row["kilometers"])
        stratum_id = f"{matched.brand}|{matched.model}|{matched.powertrain}|{cond}|{age_stratum}"

        records_clean.append(
            {
                "iso_week": week,
                "year_month": f"{week[:4]}-{_iso_week_to_month(week):02d}",
                "item_id": item_id,
                "scrape_ts": row.get("scrape_ts"),
                "source_adapter": row.get("source_adapter"),
                "brand": matched.brand,
                "model": matched.model,
                "powertrain": matched.powertrain,
                "hybrid_subtype": matched.hybrid_subtype or matched.powertrain,
                "segment": matched.segment,
                "condition": cond,
                "model_year": int(row["model_year"]),
                "vehicle_age": int(veh_age),
                "age_stratum": age_stratum,
                "reference_km": float(ref_km),
                "kilometers": km_clean,
                "price_cop": float(norm_price),
                "log_price_cop": float(np.log(norm_price)),
                "price_was_rescaled": bool(was_rescaled),
                "seller_type": row.get("seller_type") or "unknown",
                "department": row.get("department"),
                "city": row.get("city"),
                "stratum_id": stratum_id,
            }
        )

    if not records_clean:
        raise ValueError("No valid vehicle records remained after entity matching and bounds filtering.")

    silver = pd.DataFrame(records_clean)

    # Cell-level MAD log-price outlier trimming
    mad_z = float(out_cfg.get("mad_z_threshold", 3.5))
    min_cell_trim = int(out_cfg.get("min_cell_obs_for_trimming", 5))
    outlier_mask = silver.groupby(["iso_week", "stratum_id"], group_keys=False)["log_price_cop"].transform(
        lambda s: flag_mad_outliers(s, z_threshold=mad_z, min_obs=min_cell_trim)
    )

    if outlier_mask.any():
        for dropped_row in silver.loc[outlier_mask, ["iso_week", "item_id"]].to_dict(orient="records"):
            audit_events.append(
                {
                    "iso_week": dropped_row["iso_week"],
                    "item_id": dropped_row["item_id"],
                    "status": "dropped_mad_outlier",
                }
            )

    silver_kept = silver.loc[~outlier_mask].sort_values(["iso_week", "stratum_id", "item_id"]).reset_index(drop=True)
    for kept_row in silver_kept[["iso_week", "item_id"]].to_dict(orient="records"):
        audit_events.append(
            {"iso_week": kept_row["iso_week"], "item_id": kept_row["item_id"], "status": "kept_valid"}
        )

    audit_summary = (
        pd.DataFrame(audit_events)
        .groupby(["iso_week", "status"], as_index=False)
        .size()
        .rename(columns={"size": "record_count"})
        .sort_values(["iso_week", "status"])
        .reset_index(drop=True)
    )
    return silver_kept, audit_summary


def _iso_week_to_month(iso_week: str) -> int:
    """Map 'YYYY-Www' to its ISO Thursday calendar month (1..12)."""
    from datetime import date

    yr_str, wk_str = iso_week.split("-W")
    thursday = date.fromisocalendar(int(yr_str), int(wk_str), 4)
    return thursday.month

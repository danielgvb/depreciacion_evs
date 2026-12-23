"""Intra-stratum Frisch-Waugh-Lovell log-linear mileage quality adjustment."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd


def estimate_mileage_slopes(
    silver_df: pd.DataFrame,
    index_params: dict[str, Any],
) -> dict[tuple[str, str], float]:
    """Estimate log-price semi-elasticity per 1,000 km within `(iso_week, stratum_id)` cells.

    Uses within-cell demeaning (Frisch-Waugh-Lovell fixed effects) on USED vehicle cells
    so week, model, and age effects are purged before estimating kilometer sensitivity.
    """
    qa_cfg = index_params["quality_adjustment"]
    min_obs = int(qa_cfg.get("min_obs_for_model_slope", 15))
    defaults: dict[str, float] = {
        k: float(v) for k, v in qa_cfg.get("default_beta_per_1000km", {}).items()
    }
    low_b, high_b = [float(x) for x in qa_cfg.get("beta_bounds_per_1000km", [-0.012, -0.0005])]

    used = silver_df[silver_df["condition"] == "USED"].copy()
    slopes: dict[tuple[str, str], float] = {}

    if not used.empty:
        used["km_1000"] = used["kilometers"] / 1000.0
        cell_grp = used.groupby(["iso_week", "stratum_id"])
        used["dx"] = used["km_1000"] - cell_grp["km_1000"].transform("mean")
        used["dy"] = used["log_price_cop"] - cell_grp["log_price_cop"].transform("mean")

        # Powertrain-level pooled fallback slopes
        pt_slopes: dict[str, float] = {}
        for pt, grp in used.groupby("powertrain"):
            denom = float((grp["dx"] ** 2).sum())
            if len(grp) >= min_obs and denom > 1.0:
                raw_beta = float((grp["dx"] * grp["dy"]).sum() / denom)
                pt_slopes[str(pt)] = float(np.clip(raw_beta, low_b, high_b))
            else:
                pt_slopes[str(pt)] = defaults.get(str(pt), -0.0035)

        for (brand, model, pt), grp in used.groupby(["brand", "model", "powertrain"]):
            denom = float((grp["dx"] ** 2).sum())
            if len(grp) >= min_obs and denom > 1.0:
                raw_beta = float((grp["dx"] * grp["dy"]).sum() / denom)
                beta = float(np.clip(raw_beta, low_b, high_b))
            else:
                beta = pt_slopes.get(str(pt), defaults.get(str(pt), -0.0035))
            slopes[(str(brand), str(model))] = beta

    # Ensure every model present in silver_df (even NEW-only models) has a defined slope record
    for (brand, model, pt), _ in silver_df.groupby(["brand", "model", "powertrain"]):
        key = (str(brand), str(model))
        if key not in slopes:
            slopes[key] = defaults.get(str(pt), -0.0035)

    return slopes


def apply_mileage_quality_adjustment(
    silver_df: pd.DataFrame,
    index_params: dict[str, Any],
) -> pd.DataFrame:
    """Normalize USED listing prices to their age-stratum reference kilometer benchmark."""
    df = silver_df.copy()
    qa_enabled = bool(index_params["quality_adjustment"].get("enable_mileage_adjustment", True))

    if not qa_enabled:
        df["beta_per_1000km"] = 0.0
        df["adj_log_price_cop"] = df["log_price_cop"]
        df["adj_price_cop"] = df["price_cop"]
        return df

    slopes = estimate_mileage_slopes(df, index_params=index_params)
    df["beta_per_1000km"] = [
        slopes.get((str(b), str(m)), -0.0035) for b, m in zip(df["brand"], df["model"])
    ]

    is_used = df["condition"] == "USED"
    km_diff_1000 = np.where(is_used, (df["kilometers"] - df["reference_km"]) / 1000.0, 0.0)
    km_diff_1000 = np.clip(km_diff_1000, -80.0, 150.0)
    df["adj_log_price_cop"] = df["log_price_cop"] - (df["beta_per_1000km"] * km_diff_1000)
    df["adj_price_cop"] = np.exp(df["adj_log_price_cop"])
    return df

"""Cross-sectional age-retention curves and longitudinal fixed model-year cohort depreciation."""

from __future__ import annotations

import numpy as np
import pandas as pd


def compute_depreciation_curves(
    adjusted_df: pd.DataFrame,
    index_levels_df: pd.DataFrame | None = None,
    period_col: str = "iso_week",
) -> pd.DataFrame:
    """Compute cross-sectional retention ratios and longitudinal fixed-cohort trajectories.

    Outputs a unified tidy DataFrame with two `curve_type` slices:
    1. `age_retention`: Cross-sectional ratio `P_adj(age=a, t) / P_adj(NEW, t)` by model & powertrain,
       isolating physical aging depreciation at constant macroeconomic conditions.
    2. `cohort_trajectory`: Longitudinal index (`t_start = 100`) tracking a fixed `(brand, model, model_year)`
       cohort over calendar periods, capturing combined market inflation + aging depreciation.
    """
    rows: list[dict[str, object]] = []

    # --- 1. Cross-Sectional Age-Retention Curves (Pooled & Latest Snapshot) ---
    # Pool across the trailing 4 periods to stabilize small-cell retention estimates
    periods = sorted(adjusted_df[period_col].unique().tolist())
    recent_periods = set(periods[-4:]) if len(periods) >= 4 else set(periods)
    rec = adjusted_df[adjusted_df[period_col].isin(recent_periods)].copy()
    anchor_label = f"{min(recent_periods)}..{max(recent_periods)}"

    model_age = (
        rec.groupby(["brand", "model", "powertrain", "vehicle_age"], as_index=False)
        .agg(
            n_obs=("item_id", "count"),
            mean_adj_log_price=("adj_log_price_cop", "mean"),
            mean_km=("kilometers", "mean"),
        )
    )
    model_age["geom_adj_price_cop"] = np.exp(model_age["mean_adj_log_price"])

    new_bench = (
        model_age[model_age["vehicle_age"] == 0][["brand", "model", "geom_adj_price_cop"]]
        .rename(columns={"geom_adj_price_cop": "new_ref_price_cop"})
    )
    merged_ret = model_age.merge(new_bench, on=["brand", "model"], how="inner")
    for r in merged_ret.to_dict(orient="records"):
        age = int(r["vehicle_age"])
        ret = float(r["geom_adj_price_cop"]) / float(r["new_ref_price_cop"])
        ann_dep = (1.0 - (ret ** (1.0 / age))) * 100.0 if (age >= 1 and ret > 0) else 0.0
        rows.append(
            {
                "curve_type": "age_retention",
                "period": anchor_label,
                "brand": r["brand"],
                "model": r["model"],
                "powertrain": r["powertrain"],
                "model_year": None,
                "vehicle_age": age,
                "n_obs": int(r["n_obs"]),
                "mean_kilometers": round(float(r["mean_km"]), 1),
                "geom_price_cop": round(float(r["geom_adj_price_cop"]), 0),
                "retention_ratio": round(ret, 5),
                "cumulative_depreciation_pct": round((1.0 - ret) * 100.0, 3),
                "annualized_depreciation_pct": round(ann_dep, 3),
                "cohort_index": round(ret * 100.0, 3),
                "pure_market_inflation_pct": None,
            }
        )

    # Pooled Powertrain-level retention curves (unweighted geometric average of model retention ratios)
    if not merged_ret.empty:
        merged_ret["retention_ratio"] = (
            merged_ret["geom_adj_price_cop"] / merged_ret["new_ref_price_cop"]
        )
        merged_ret["log_ret"] = np.log(merged_ret["retention_ratio"].clip(lower=1e-6))
        pt_ret = (
            merged_ret.groupby(["powertrain", "vehicle_age"], as_index=False)
            .agg(
                n_obs=("n_obs", "sum"),
                mean_log_ret=("log_ret", "mean"),
                mean_km=("mean_km", "mean"),
                mean_price=("geom_adj_price_cop", "mean"),
            )
        )
        for r in pt_ret.to_dict(orient="records"):
            age = int(r["vehicle_age"])
            ret = float(np.exp(r["mean_log_ret"]))
            ann_dep = (1.0 - (ret ** (1.0 / age))) * 100.0 if (age >= 1 and ret > 0) else 0.0
            rows.append(
                {
                    "curve_type": "age_retention_powertrain_avg",
                    "period": anchor_label,
                    "brand": "ALL",
                    "model": f"ALL_{r['powertrain']}",
                    "powertrain": r["powertrain"],
                    "model_year": None,
                    "vehicle_age": age,
                    "n_obs": int(r["n_obs"]),
                    "mean_kilometers": round(float(r["mean_km"]), 1),
                    "geom_price_cop": round(float(r["mean_price"]), 0),
                    "retention_ratio": round(ret, 5),
                    "cumulative_depreciation_pct": round((1.0 - ret) * 100.0, 3),
                    "annualized_depreciation_pct": round(ann_dep, 3),
                    "cohort_index": round(ret * 100.0, 3),
                    "pure_market_inflation_pct": None,
                }
            )

    # --- 2. Longitudinal Fixed Model-Year Cohort Trajectories ---
    model_inf_lookup: dict[tuple[str, str], float] = {}
    if index_levels_df is not None and not index_levels_df.empty:
        freq_target = "weekly" if period_col == "iso_week" else "monthly"
        m_sub = index_levels_df[
            (index_levels_df["frequency"] == freq_target)
            & (index_levels_df["layer"] == "2_model")
        ]
        for r in m_sub.to_dict(orient="records"):
            model_inf_lookup[(str(r["period"]), str(r["group_id"]))] = float(
                r["pct_change_since_base"]
            )

    cohort_grp = (
        adjusted_df.groupby(
            [period_col, "brand", "model", "powertrain", "model_year"], as_index=False
        )
        .agg(
            n_obs=("item_id", "count"),
            mean_raw_log_price=("log_price_cop", "mean"),
            mean_km=("kilometers", "mean"),
            vehicle_age=("vehicle_age", "first"),
        )
        .sort_values(["brand", "model", "model_year", period_col])
    )
    cohort_grp["geom_raw_price_cop"] = np.exp(cohort_grp["mean_raw_log_price"])

    for (brand, model, pt, my), grp in cohort_grp.groupby(
        ["brand", "model", "powertrain", "model_year"]
    ):
        if len(grp) < 2:
            continue
        p0 = float(grp["geom_raw_price_cop"].iloc[0])
        bm_key = f"{brand} | {model}"
        for r in grp.to_dict(orient="records"):
            per = str(r[period_col])
            p_curr = float(r["geom_raw_price_cop"])
            c_idx = 100.0 * (p_curr / p0)
            mkt_inf = model_inf_lookup.get((per, bm_key))
            rows.append(
                {
                    "curve_type": "cohort_trajectory",
                    "period": per,
                    "brand": brand,
                    "model": model,
                    "powertrain": pt,
                    "model_year": int(my),
                    "vehicle_age": int(r["vehicle_age"]),
                    "n_obs": int(r["n_obs"]),
                    "mean_kilometers": round(float(r["mean_km"]), 1),
                    "geom_price_cop": round(p_curr, 0),
                    "retention_ratio": round(p_curr / p0, 5),
                    "cumulative_depreciation_pct": round((1.0 - (p_curr / p0)) * 100.0, 3),
                    "annualized_depreciation_pct": None,
                    "cohort_index": round(c_idx, 3),
                    "pure_market_inflation_pct": round(mkt_inf, 3) if mkt_inf is not None else None,
                }
            )

    return pd.DataFrame(rows)

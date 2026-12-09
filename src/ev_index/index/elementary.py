"""Stage 1 Elementary Aggregates: Quality-adjusted Jevons index & Matched-Listing diagnostic."""

from __future__ import annotations

import numpy as np
import pandas as pd


def compute_elementary_aggregates(
    adjusted_df: pd.DataFrame,
    period_col: str = "iso_week",
) -> pd.DataFrame:
    """Compute Stage 1 geometric mean (Jevons) elementary prices per `(period, stratum_id)`."""
    if period_col not in adjusted_df.columns:
        raise ValueError(f"Period column '{period_col}' not found in adjusted DataFrame.")

    group_cols = [
        period_col,
        "stratum_id",
        "brand",
        "model",
        "powertrain",
        "hybrid_subtype",
        "condition",
        "age_stratum",
        "vehicle_age",
    ]
    # Note: age_5plus_y can span ages 5..15, so aggregate over stratum_id without splitting on exact vehicle_age
    agg_group_cols = [c for c in group_cols if c != "vehicle_age"]

    elem = (
        adjusted_df.groupby(agg_group_cols, as_index=False)
        .agg(
            n_obs=("item_id", "count"),
            mean_adj_log_price=("adj_log_price_cop", "mean"),
            mean_raw_log_price=("log_price_cop", "mean"),
            median_raw_price_cop=("price_cop", "median"),
            mean_kilometers=("kilometers", "mean"),
            mean_vehicle_age=("vehicle_age", "mean"),
        )
        .rename(columns={period_col: "period"})
    )
    elem["geom_mean_adj_price_cop"] = np.exp(elem["mean_adj_log_price"])
    elem["geom_mean_raw_price_cop"] = np.exp(elem["mean_raw_log_price"])
    elem["frequency"] = "weekly" if period_col == "iso_week" else "monthly"
    return elem.sort_values(["period", "stratum_id"]).reset_index(drop=True)


def compute_matched_listing_index(
    adjusted_df: pd.DataFrame,
    period_col: str = "iso_week",
    base_value: float = 100.0,
) -> pd.DataFrame:
    """Compute a chained repeat-listing (`item_id`) Jevons index as a peer-review diagnostic.

    Measures pure asking-price revisions on identical physical listings surviving across
    adjacent periods `t-1 -> t`, completely eliminating sample-rotation effects.
    """
    periods = sorted(adjusted_df[period_col].unique().tolist())
    if not periods:
        return pd.DataFrame()

    # Deduplicate per period x item_id
    panel = (
        adjusted_df.groupby([period_col, "item_id"], as_index=False)["log_price_cop"]
        .mean()
        .sort_values([period_col, "item_id"])
    )

    level = float(base_value)
    rows: list[dict[str, object]] = [
        {
            "period": periods[0],
            "frequency": "weekly" if period_col == "iso_week" else "monthly",
            "matched_pairs_count": 0,
            "matched_jevons_index": level,
            "matched_pct_change": 0.0,
        }
    ]

    by_period = {p: grp.set_index("item_id")["log_price_cop"] for p, grp in panel.groupby(period_col)}

    for idx in range(1, len(periods)):
        p_prev, p_curr = periods[idx - 1], periods[idx]
        s_prev, s_curr = by_period[p_prev], by_period[p_curr]
        common_ids = s_prev.index.intersection(s_curr.index)
        n_pairs = len(common_ids)
        if n_pairs > 0:
            mean_dlog = float((s_curr.loc[common_ids] - s_prev.loc[common_ids]).mean())
            rel = float(np.exp(mean_dlog))
        else:
            rel = 1.0
        level *= rel
        rows.append(
            {
                "period": p_curr,
                "frequency": "weekly" if period_col == "iso_week" else "monthly",
                "matched_pairs_count": int(n_pairs),
                "matched_jevons_index": level,
                "matched_pct_change": (rel - 1.0) * 100.0,
            }
        )

    return pd.DataFrame(rows)

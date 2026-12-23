"""Expenditure basket weight construction combining ANDEMOS registrations and fleet strata."""

from __future__ import annotations

from typing import Any

import pandas as pd


def build_basket_weights(
    elementary_df: pd.DataFrame,
    andemos_df: pd.DataFrame,
    index_params: dict[str, Any],
    base_period: str | None = None,
    alpha_new_override: float | None = None,
    runt_macro_shares: dict[str, float] | None = None,
) -> pd.DataFrame:
    """Construct normalized expenditure shares `s_c` across active strata at `base_period`.

    - NEW strata (`condition == 'NEW'`): weighted by trailing ANDEMOS unit registrations
      multiplied by base-period representative price (`P_0 * Q_ANDEMOS`).
    - USED strata (`condition == 'USED'`): model total unit relevance anchored to ANDEMOS
      registrations, distributed across active age strata via smoothed unique-listing depth,
      and multiplied by base-period representative price (`P_0 * Q_fleet_cohort`).
    - When `runt_macro_shares` (e.g., `{'BEV': 0.293, 'HEV_PHEV': 0.707}` from official
      `datos.gov.co` RUNT 2.0 registrations) is provided, within-condition shares are raked
      proportionally so macro `BEV` vs `HEV+PHEV` shares match official RUNT 2.0 statistics.
    - Top-level NEW vs. USED expenditure split controlled by `alpha_new_expenditure_share`
      (automatically set to 1.0 or 0.0 if only one condition exists in the basket).
    """
    periods = sorted(elementary_df["period"].unique().tolist())
    if not periods:
        raise ValueError("Cannot build basket weights from empty elementary aggregates.")

    resolved_base = base_period if (base_period in periods) else periods[0]
    agg_cfg = index_params["aggregation"]
    alpha_new = (
        float(alpha_new_override)
        if alpha_new_override is not None
        else float(agg_cfg.get("alpha_new_expenditure_share", 0.55))
    )
    trailing_months = int(agg_cfg.get("andemos_trailing_months", 12))

    # Active strata are those observed in the base period (or across panel if imputed at base;
    # standard CPI Laspeyres anchors the basket to strata observed at the link base period).
    base_cells = elementary_df[elementary_df["period"] == resolved_base].copy()
    if base_cells.empty:
        raise ValueError(f"No elementary strata observed in base period '{resolved_base}'.")

    # Compute trailing ANDEMOS registrations per (brand, model, powertrain)
    ym_sorted = sorted(andemos_df["year_month"].unique().tolist())
    active_yms = set(ym_sorted[-trailing_months:]) if ym_sorted else set()
    and_sub = andemos_df[andemos_df["year_month"].isin(active_yms)]
    and_totals = (
        and_sub.groupby(["brand", "model", "powertrain"], as_index=False)["units_registered"]
        .sum()
        .rename(columns={"units_registered": "andemos_units"})
    )

    min_reported_units = float(and_totals["andemos_units"].min()) if not and_totals.empty else 100.0
    fallback_units = max(10.0, 0.25 * min_reported_units)

    # Panel listing liquidity across age strata per model
    liquidity = (
        elementary_df.groupby(["stratum_id", "brand", "model", "powertrain", "condition"], as_index=False)[
            "n_obs"
        ]
        .sum()
        .rename(columns={"n_obs": "panel_listing_obs"})
    )

    w_df = base_cells[
        [
            "stratum_id",
            "brand",
            "model",
            "powertrain",
            "hybrid_subtype",
            "condition",
            "age_stratum",
            "geom_mean_adj_price_cop",
        ]
    ].rename(columns={"geom_mean_adj_price_cop": "base_price_cop"})

    w_df = w_df.merge(and_totals, on=["brand", "model", "powertrain"], how="left")
    w_df["weight_source"] = w_df["andemos_units"].apply(
        lambda v: "andemos_verified" if pd.notna(v) and v > 0 else "catalog_floor_proxy"
    )
    w_df["andemos_units"] = w_df["andemos_units"].fillna(fallback_units)
    w_df = w_df.merge(
        liquidity[["stratum_id", "panel_listing_obs"]],
        on="stratum_id",
        how="left",
    )
    w_df["panel_listing_obs"] = w_df["panel_listing_obs"].fillna(1.0)

    # Distribute model-level ANDEMOS relevance across age strata within each condition
    cond_model_obs = w_df.groupby(["condition", "brand", "model", "powertrain"])[
        "panel_listing_obs"
    ].transform("sum")
    w_df["within_model_age_share"] = w_df["panel_listing_obs"] / cond_model_obs.clip(lower=1.0)
    w_df["implied_quantity_units"] = w_df["andemos_units"] * w_df["within_model_age_share"]
    w_df["raw_expenditure_cop"] = w_df["implied_quantity_units"] * w_df["base_price_cop"]

    has_new = (w_df["condition"] == "NEW").any()
    has_used = (w_df["condition"] == "USED").any()
    if has_new and not has_used:
        eff_alpha_new = 1.0
    elif has_used and not has_new:
        eff_alpha_new = 0.0
    else:
        eff_alpha_new = float(alpha_new)

    w_df["within_condition_share"] = 0.0
    w_df["basket_weight"] = 0.0
    w_df["runt_macro_raked"] = False

    use_runt_raking = (
        runt_macro_shares is not None
        and float(runt_macro_shares.get("BEV", 0.0)) > 0.0
        and float(runt_macro_shares.get("HEV_PHEV", 0.0)) > 0.0
    )

    for cond, target_top_share in [("NEW", eff_alpha_new), ("USED", 1.0 - eff_alpha_new)]:
        mask = w_df["condition"] == cond
        if mask.any():
            tot_exp = float(w_df.loc[mask, "raw_expenditure_cop"].sum())
            within_share = w_df.loc[mask, "raw_expenditure_cop"] / tot_exp

            if use_runt_raking and runt_macro_shares is not None:
                is_bev = w_df.loc[mask, "powertrain"] == "BEV"
                is_hev_phev = ~is_bev
                if is_bev.any() and is_hev_phev.any():
                    bev_sum = float(within_share[is_bev].sum())
                    hev_sum = float(within_share[is_hev_phev].sum())
                    target_bev = float(runt_macro_shares["BEV"])
                    target_hev = float(runt_macro_shares["HEV_PHEV"])
                    norm_macro = target_bev + target_hev
                    if bev_sum > 0 and hev_sum > 0 and norm_macro > 0:
                        within_share = within_share.copy()
                        within_share.loc[is_bev] = (
                            within_share.loc[is_bev] / bev_sum
                        ) * (target_bev / norm_macro)
                        within_share.loc[is_hev_phev] = (
                            within_share.loc[is_hev_phev] / hev_sum
                        ) * (target_hev / norm_macro)
                        w_df.loc[mask, "runt_macro_raked"] = True

            w_df.loc[mask, "within_condition_share"] = within_share
            w_df.loc[mask, "basket_weight"] = within_share * target_top_share

    # Renormalize to guarantee exact sum == 1.0 within floating-point precision
    total_w = float(w_df["basket_weight"].sum())
    if total_w <= 0:
        raise ValueError("Total basket weight summed to zero.")
    w_df["basket_weight"] = w_df["basket_weight"] / total_w
    w_df["base_period"] = resolved_base

    return w_df.sort_values(["basket_weight", "stratum_id"], ascending=[False, True]).reset_index(
        drop=True
    )

"""Stage 2 Multi-Layer Hierarchical Aggregation (Chained Modified Laspeyres) & Contributions."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from ev_index.index.weights import build_basket_weights


def _balance_and_impute_panel(
    elementary_df: pd.DataFrame,
    weights_df: pd.DataFrame,
    periods: list[str],
    min_cell_obs: int = 1,
) -> pd.DataFrame:
    """Create a balanced `(period x stratum_id)` panel with self-correcting class-mean imputation."""
    active_strata = weights_df[
        [
            "stratum_id",
            "brand",
            "model",
            "powertrain",
            "hybrid_subtype",
            "condition",
            "age_stratum",
            "basket_weight",
            "base_price_cop",
        ]
    ].copy()

    obs_sub = elementary_df[
        elementary_df["period"].isin(periods)
        & elementary_df["stratum_id"].isin(active_strata["stratum_id"])
    ][["period", "stratum_id", "n_obs", "geom_mean_adj_price_cop", "geom_mean_raw_price_cop"]].copy()

    obs_lookup: dict[tuple[str, str], tuple[int, float, float]] = {
        (str(r["period"]), str(r["stratum_id"])): (
            int(r["n_obs"]),
            float(r["geom_mean_adj_price_cop"]),
            float(r["geom_mean_raw_price_cop"]),
        )
        for r in obs_sub.to_dict(orient="records")
    }

    strata_records = active_strata.to_dict(orient="records")
    prev_eff_price: dict[str, float] = {
        str(r["stratum_id"]): float(r["base_price_cop"]) for r in strata_records
    }
    base_price_map: dict[str, float] = prev_eff_price.copy()

    balanced_rows: list[dict[str, Any]] = []

    for p_idx, period in enumerate(periods):
        # First pass: identify observed cells in `period`
        observed_in_period: dict[str, float] = {}
        n_obs_in_period: dict[str, int] = {}
        raw_in_period: dict[str, float] = {}

        for r in strata_records:
            sid = str(r["stratum_id"])
            hit = obs_lookup.get((period, sid))
            if hit is not None and hit[0] >= min_cell_obs:
                n_obs_in_period[sid] = hit[0]
                observed_in_period[sid] = hit[1]
                raw_in_period[sid] = hit[2]
            elif p_idx == 0:
                # Base period cell comes directly from base_price_cop
                n_obs_in_period[sid] = hit[0] if hit is not None else 0
                observed_in_period[sid] = base_price_map[sid]
                raw_in_period[sid] = hit[2] if hit is not None else base_price_map[sid]

        def _group_short_term_rel(candidate_sids: list[str]) -> float | None:
            valid = [s for s in candidate_sids if s in observed_in_period]
            if not valid:
                return None
            num = 0.0
            den = 0.0
            for s in valid:
                w = float(active_strata.loc[active_strata["stratum_id"] == s, "basket_weight"].iloc[0])
                b_p = base_price_map[s]
                num += w * (observed_in_period[s] / b_p)
                den += w * (prev_eff_price[s] / b_p)
            return (num / den) if den > 0 else None

        # Pre-index hierarchy lists for fast sibling lookup
        by_model: dict[tuple[str, str], list[str]] = {}
        by_brand_pt: dict[tuple[str, str], list[str]] = {}
        by_pt: dict[str, list[str]] = {}
        all_sids: list[str] = []
        for r in strata_records:
            sid = str(r["stratum_id"])
            all_sids.append(sid)
            by_model.setdefault((str(r["brand"]), str(r["model"])), []).append(sid)
            by_brand_pt.setdefault((str(r["brand"]), str(r["powertrain"])), []).append(sid)
            by_pt.setdefault(str(r["powertrain"]), []).append(sid)

        current_eff_price: dict[str, float] = {}
        for r in strata_records:
            sid = str(r["stratum_id"])
            if sid in observed_in_period:
                eff_p = observed_in_period[sid]
                is_imputed = False
                imp_level = "observed"
                n_cell = n_obs_in_period[sid]
                raw_p = raw_in_period[sid]
            else:
                is_imputed = True
                n_cell = 0
                raw_p = np.nan
                rel_m = _group_short_term_rel(by_model[(str(r["brand"]), str(r["model"]))])
                if rel_m is not None:
                    rel, imp_level = rel_m, "class_mean_model"
                else:
                    rel_bp = _group_short_term_rel(
                        by_brand_pt[(str(r["brand"]), str(r["powertrain"]))]
                    )
                    if rel_bp is not None:
                        rel, imp_level = rel_bp, "class_mean_brand_powertrain"
                    else:
                        rel_pt = _group_short_term_rel(by_pt[str(r["powertrain"])])
                        if rel_pt is not None:
                            rel, imp_level = rel_pt, "class_mean_powertrain"
                        else:
                            rel_all = _group_short_term_rel(all_sids)
                            rel = rel_all if rel_all is not None else 1.0
                            imp_level = "class_mean_headline"
                eff_p = prev_eff_price[sid] * rel

            current_eff_price[sid] = eff_p
            balanced_rows.append(
                {
                    "period": period,
                    "stratum_id": sid,
                    "brand": r["brand"],
                    "model": r["model"],
                    "brand_model": f"{r['brand']} | {r['model']}",
                    "powertrain": r["powertrain"],
                    "hybrid_subtype": r["hybrid_subtype"],
                    "condition": r["condition"],
                    "age_stratum": r["age_stratum"],
                    "basket_weight": float(r["basket_weight"]),
                    "base_price_cop": base_price_map[sid],
                    "effective_adj_price_cop": eff_p,
                    "raw_geom_price_cop": raw_p,
                    "elementary_relative": eff_p / base_price_map[sid],
                    "n_obs": int(n_cell),
                    "is_imputed": bool(is_imputed),
                    "imputation_method": imp_level,
                }
            )

        prev_eff_price = current_eff_price

    return pd.DataFrame(balanced_rows)


def _aggregate_single_link_window(
    balanced_df: pd.DataFrame,
    frequency: str,
    base_index_value: float = 100.0,
    initial_levels: dict[tuple[str, str], float] | None = None,
) -> pd.DataFrame:
    """Roll up atomic Modified Laspeyres cells across all hierarchical and parallel layers."""
    df = balanced_df.copy()
    df["weighted_rel"] = df["basket_weight"] * df["elementary_relative"]
    df["imputed_weight"] = np.where(df["is_imputed"], df["basket_weight"], 0.0)
    df["headline_all"] = "ALL"

    layer_specs: list[tuple[str, str, str | None]] = [
        ("0_headline", "headline_all", None),
        ("1_brand", "brand", "0_headline"),
        ("2_model", "brand_model", "1_brand"),
        ("3_stratum", "stratum_id", "2_model"),
        ("parallel_powertrain", "powertrain", "0_headline"),
        ("parallel_condition", "condition", "0_headline"),
        ("parallel_hybrid_subtype", "hybrid_subtype", "0_headline"),
    ]

    # Headline relative by period (for exact percentage-point contribution denominator)
    headline_by_period = (
        df.groupby("period", as_index=False)["weighted_rel"]
        .sum()
        .sort_values("period")
        .set_index("period")["weighted_rel"]
    )

    all_layer_frames: list[pd.DataFrame] = []

    for layer_name, group_col, parent_layer in layer_specs:
        extra_cols: list[str] = []
        if layer_name == "2_model":
            extra_cols = ["brand", "model", "powertrain"]
        elif layer_name == "3_stratum":
            extra_cols = ["brand", "model", "powertrain", "condition", "age_stratum"]

        grp = (
            df.groupby(["period", group_col, *extra_cols], as_index=False)
            .agg(
                basket_weight=("basket_weight", "sum"),
                weighted_rel_sum=("weighted_rel", "sum"),
                n_obs=("n_obs", "sum"),
                n_strata=("stratum_id", "count"),
                n_imputed_strata=("is_imputed", "sum"),
                imputed_weight_sum=("imputed_weight", "sum"),
                representative_price_cop=("effective_adj_price_cop", "mean"),
            )
            .rename(columns={group_col: "group_id"})
            .sort_values(["group_id", "period"])
            .reset_index(drop=True)
        )

        grp["layer"] = layer_name
        grp["frequency"] = frequency
        grp["unchained_relative"] = grp["weighted_rel_sum"] / grp["basket_weight"]
        grp["imputed_weight_share"] = grp["imputed_weight_sum"] / grp["basket_weight"]

        if layer_name == "0_headline":
            grp["parent_group_id"] = ""
        elif layer_name in ("1_brand", "parallel_powertrain", "parallel_condition", "parallel_hybrid_subtype"):
            grp["parent_group_id"] = "ALL"
        elif layer_name == "2_model":
            grp["parent_group_id"] = grp["brand"]
        elif layer_name == "3_stratum":
            grp["parent_group_id"] = grp["brand"] + " | " + grp["model"]

        # Chain from initial_levels if provided (multi-window chaining), else base_index_value
        def _start_level(gid: str) -> float:
            if initial_levels is not None and (layer_name, gid) in initial_levels:
                return float(initial_levels[(layer_name, gid)])
            return float(base_index_value)

        grp["link_base_index"] = [
            _start_level(str(gid)) for gid in grp["group_id"]
        ]
        grp["index_value"] = grp["link_base_index"] * grp["unchained_relative"]

        # Period-over-period % change and exact percentage-point contribution to headline inflation
        grp["prev_index_value"] = grp.groupby("group_id")["index_value"].shift(1)
        grp["prev_weighted_rel_sum"] = grp.groupby("group_id")["weighted_rel_sum"].shift(1)
        grp["pct_change_period"] = np.where(
            grp["prev_index_value"].notna(),
            ((grp["index_value"] / grp["prev_index_value"]) - 1.0) * 100.0,
            0.0,
        )
        grp["pct_change_since_base"] = ((grp["index_value"] / float(base_index_value)) - 1.0) * 100.0

        prev_periods = grp.groupby("group_id")["period"].shift(1)
        prev_headline_rel = prev_periods.map(headline_by_period)
        grp["headline_contribution_pp"] = np.where(
            prev_headline_rel.notna() & (prev_headline_rel > 0),
            100.0 * (grp["weighted_rel_sum"] - grp["prev_weighted_rel_sum"]) / prev_headline_rel,
            0.0,
        )

        keep_cols = [
            "frequency",
            "period",
            "layer",
            "group_id",
            "parent_group_id",
            "index_value",
            "pct_change_period",
            "pct_change_since_base",
            "headline_contribution_pp",
            "basket_weight",
            "n_obs",
            "n_strata",
            "n_imputed_strata",
            "imputed_weight_share",
        ]
        all_layer_frames.append(grp[keep_cols])

    out = pd.concat(all_layer_frames, ignore_index=True)
    return out.sort_values(["frequency", "period", "layer", "group_id"]).reset_index(drop=True)


def build_multilayer_index(
    elementary_df: pd.DataFrame,
    andemos_df: pd.DataFrame,
    index_params: dict[str, Any],
    link_periods: list[str] | None = None,
    alpha_new_override: float | None = None,
    runt_macro_shares: dict[str, float] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Build the full multi-layer Chained Modified Laspeyres EV & HEV Price Index.

    Returns `(index_levels_df, basket_weights_df, balanced_elementary_panel_df)`.
    """
    periods = sorted(elementary_df["period"].unique().tolist())
    if not periods:
        raise ValueError("Elementary DataFrame contains no periods.")

    frequency = str(elementary_df["frequency"].iloc[0])
    base_val = float(index_params["index_metadata"].get("base_index_value", 100.0))
    cfg_base = str(index_params["index_metadata"].get("base_period", periods[0]))
    min_obs = int(index_params["aggregation"].get("min_cell_observations", 1))

    # Resolve chain-link breakpoints
    if link_periods:
        valid_links = sorted({p for p in link_periods if p in periods})
        if not valid_links or valid_links[0] != periods[0]:
            valid_links = [periods[0], *[p for p in valid_links if p > periods[0]]]
    else:
        start_p = cfg_base if cfg_base in periods else periods[0]
        periods = [p for p in periods if p >= start_p]
        valid_links = [periods[0]]

    chained_index_frames: list[pd.DataFrame] = []
    all_weights_frames: list[pd.DataFrame] = []
    all_balanced_frames: list[pd.DataFrame] = []
    carry_levels: dict[tuple[str, str], float] | None = None

    for w_idx, link_start in enumerate(valid_links):
        if w_idx + 1 < len(valid_links):
            link_end = valid_links[w_idx + 1]
            window_periods = [p for p in periods if link_start <= p <= link_end]
        else:
            window_periods = [p for p in periods if p >= link_start]

        elem_window = elementary_df[elementary_df["period"].isin(window_periods)]
        w_df = build_basket_weights(
            elementary_df=elem_window,
            andemos_df=andemos_df,
            index_params=index_params,
            base_period=link_start,
            alpha_new_override=alpha_new_override,
            runt_macro_shares=runt_macro_shares,
        )
        bal_df = _balance_and_impute_panel(
            elementary_df=elem_window,
            weights_df=w_df,
            periods=window_periods,
            min_cell_obs=min_obs,
        )
        idx_window = _aggregate_single_link_window(
            balanced_df=bal_df,
            frequency=frequency,
            base_index_value=base_val,
            initial_levels=carry_levels,
        )

        # Record terminal levels at `link_end` to splice the next chain window seamlessly
        last_p = window_periods[-1]
        last_slice = idx_window[idx_window["period"] == last_p]
        carry_levels = {
            (str(r["layer"]), str(r["group_id"])): float(r["index_value"])
            for r in last_slice.to_dict(orient="records")
        }

        if w_idx > 0:
            # Drop the overlapping splice period `link_start` (already emitted as terminal of prior window),
            # keeping the updated period-over-period rates for `p > link_start`
            idx_window = idx_window[idx_window["period"] > link_start].copy()
            bal_df = bal_df[bal_df["period"] > link_start].copy()

        chained_index_frames.append(idx_window)
        all_weights_frames.append(w_df)
        all_balanced_frames.append(bal_df)

    full_index = pd.concat(chained_index_frames, ignore_index=True)
    full_index["pct_change_since_base"] = ((full_index["index_value"] / base_val) - 1.0) * 100.0
    full_weights = pd.concat(all_weights_frames, ignore_index=True)
    full_balanced = pd.concat(all_balanced_frames, ignore_index=True)
    return full_index, full_weights, full_balanced

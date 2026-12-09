"""Mathematical CPI index-number axiom tests (Identity, Proportionality, Additivity, Imputation)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from ev_index.index.aggregation import build_multilayer_index


def _sample_inputs() -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    andemos = pd.DataFrame(
        [
            {"year_month": "2026-09", "brand": "BYD", "model": "Seagull", "powertrain": "BEV", "units_registered": 450},
            {"year_month": "2026-09", "brand": "BYD", "model": "Song Plus DM-i", "powertrain": "PHEV", "units_registered": 260},
            {"year_month": "2026-09", "brand": "Toyota", "model": "Corolla Cross", "powertrain": "HEV", "units_registered": 720},
            {"year_month": "2026-09", "brand": "Mazda", "model": "CX-30", "powertrain": "HEV", "units_registered": 640},
        ]
    )
    params = {
        "index_metadata": {"base_index_value": 100.0, "base_period": "2026-W40"},
        "aggregation": {
            "min_cell_observations": 1,
            "alpha_new_expenditure_share": 0.55,
            "andemos_trailing_months": 12,
        },
    }

    base_rows = [
        ("BYD", "Seagull", "BEV", "BEV", "NEW", "new_0km", 86_000_000.0, 10),
        ("BYD", "Seagull", "BEV", "BEV", "USED", "age_1y", 76_000_000.0, 8),
        ("BYD", "Song Plus DM-i", "PHEV", "PHEV", "NEW", "new_0km", 188_000_000.0, 7),
        ("BYD", "Song Plus DM-i", "PHEV", "PHEV", "USED", "age_2y", 152_000_000.0, 6),
        ("Toyota", "Corolla Cross", "HEV", "FULL_HEV", "NEW", "new_0km", 145_000_000.0, 14),
        ("Toyota", "Corolla Cross", "HEV", "FULL_HEV", "USED", "age_2y", 118_000_000.0, 12),
        ("Mazda", "CX-30", "HEV", "MHEV", "NEW", "new_0km", 124_000_000.0, 11),
        ("Mazda", "CX-30", "HEV", "MHEV", "USED", "age_1y", 109_000_000.0, 9),
    ]

    rng = np.random.default_rng(12345)
    periods = ["2026-W40", "2026-W41", "2026-W42", "2026-W43"]
    elem_rows = []
    for p_idx, per in enumerate(periods):
        for brand, model, pt, hsub, cond, astrat, p0, n_obs in base_rows:
            mult = 1.0 if p_idx == 0 else float(rng.uniform(0.94, 1.08))
            price = p0 * mult
            elem_rows.append(
                {
                    "frequency": "weekly",
                    "period": per,
                    "stratum_id": f"{brand}|{model}|{pt}|{cond}|{astrat}",
                    "brand": brand,
                    "model": model,
                    "powertrain": pt,
                    "hybrid_subtype": hsub,
                    "condition": cond,
                    "age_stratum": astrat,
                    "n_obs": n_obs,
                    "geom_mean_adj_price_cop": price,
                    "geom_mean_raw_price_cop": price,
                }
            )
    return pd.DataFrame(elem_rows), andemos, params


def test_identity_axiom() -> None:
    elem, andemos, params = _sample_inputs()
    # Freeze all prices across weeks at W40 levels
    w40_prices = elem[elem["period"] == "2026-W40"].set_index("stratum_id")["geom_mean_adj_price_cop"]
    elem["geom_mean_adj_price_cop"] = elem["stratum_id"].map(w40_prices)
    elem["geom_mean_raw_price_cop"] = elem["geom_mean_adj_price_cop"]

    idx, weights, _ = build_multilayer_index(elem, andemos, params)
    assert np.isclose(weights["basket_weight"].sum(), 1.0, atol=1e-12)
    assert np.allclose(idx["index_value"], 100.0, atol=1e-10)
    assert np.allclose(idx["headline_contribution_pp"], 0.0, atol=1e-10)


@pytest.mark.parametrize("scale_factor", [0.75, 1.05, 1.42, 2.0])
def test_proportionality_axiom(scale_factor: float) -> None:
    elem, andemos, params = _sample_inputs()
    w40_prices = elem[elem["period"] == "2026-W40"].set_index("stratum_id")["geom_mean_adj_price_cop"]
    elem["geom_mean_adj_price_cop"] = np.where(
        elem["period"] == "2026-W40",
        elem["stratum_id"].map(w40_prices),
        elem["stratum_id"].map(w40_prices) * scale_factor,
    )

    idx, _, _ = build_multilayer_index(elem, andemos, params)
    later = idx[idx["period"] != "2026-W40"]
    assert np.allclose(later["index_value"], 100.0 * scale_factor, atol=1e-9)


def test_exact_multilayer_rollup_and_contribution_additivity() -> None:
    elem, andemos, params = _sample_inputs()
    idx, _, _ = build_multilayer_index(elem, andemos, params)

    for period, p_slice in idx.groupby("period"):
        headline_row = p_slice[p_slice["layer"] == "0_headline"].iloc[0]
        headline_idx = float(headline_row["index_value"])
        headline_pct = float(headline_row["pct_change_period"])

        # 1. Headline == weighted sum of Brand indices, Powertrain indices, Condition indices
        for top_partition in ["1_brand", "parallel_powertrain", "parallel_condition", "parallel_hybrid_subtype"]:
            sub = p_slice[p_slice["layer"] == top_partition]
            assert np.isclose(sub["basket_weight"].sum(), 1.0, atol=1e-11)
            rolled_idx = float((sub["basket_weight"] * sub["index_value"]).sum())
            assert np.isclose(rolled_idx, headline_idx, atol=1e-9), (
                f"Mismatch at {period} for {top_partition}: {rolled_idx} != {headline_idx}"
            )
            if period != "2026-W40":
                contrib_sum = float(sub["headline_contribution_pp"].sum())
                assert np.isclose(contrib_sum, headline_pct, atol=1e-9), (
                    f"Contribution mismatch at {period} for {top_partition}: {contrib_sum} != {headline_pct}"
                )

        # 2. Every Brand index == conditional weighted sum of its Layer 2 Model indices
        brands = p_slice[p_slice["layer"] == "1_brand"]
        models = p_slice[p_slice["layer"] == "2_model"]
        for b_row in brands.to_dict(orient="records"):
            b_id = b_row["group_id"]
            m_sub = models[models["parent_group_id"] == b_id]
            cond_weights = m_sub["basket_weight"] / float(b_row["basket_weight"])
            rolled_brand = float((cond_weights * m_sub["index_value"]).sum())
            assert np.isclose(rolled_brand, float(b_row["index_value"]), atol=1e-9)


def test_self_correcting_imputation_no_permanent_drift() -> None:
    elem, andemos, params = _sample_inputs()
    target_sid = "BYD|Seagull|BEV|USED|age_1y"
    base_p = float(
        elem[(elem["period"] == "2026-W40") & (elem["stratum_id"] == target_sid)][
            "geom_mean_adj_price_cop"
        ].iloc[0]
    )

    # Remove target stratum completely in W41, then re-observe at exact +5.0% in W42
    elem = elem[~((elem["period"] == "2026-W41") & (elem["stratum_id"] == target_sid))].copy()
    elem.loc[
        (elem["period"] == "2026-W42") & (elem["stratum_id"] == target_sid),
        "geom_mean_adj_price_cop",
    ] = base_p * 1.05

    idx, _, bal = build_multilayer_index(elem, andemos, params)
    w41_cell = bal[(bal["period"] == "2026-W41") & (bal["stratum_id"] == target_sid)].iloc[0]
    assert bool(w41_cell["is_imputed"]) is True
    assert w41_cell["imputation_method"] == "class_mean_model"

    w42_stratum_idx = float(
        idx[
            (idx["period"] == "2026-W42")
            & (idx["layer"] == "3_stratum")
            & (idx["group_id"] == target_sid)
        ]["index_value"].iloc[0]
    )
    assert np.isclose(w42_stratum_idx, 105.0, atol=1e-9)


def test_hypothesis_random_shocks_preserve_exact_layer_identities() -> None:
    from hypothesis import given, settings
    from hypothesis import strategies as st

    @settings(max_examples=25, deadline=None)
    @given(
        alpha_new=st.floats(min_value=0.05, max_value=0.95),
        shocks=st.lists(st.floats(min_value=0.70, max_value=1.40), min_size=8, max_size=8),
    )
    def _check(alpha_new: float, shocks: list[float]) -> None:
        elem, andemos, params = _sample_inputs()
        sids = sorted(elem["stratum_id"].unique().tolist())
        shock_map = dict(zip(sids, shocks))

        mask_w43 = elem["period"] == "2026-W43"
        elem.loc[mask_w43, "geom_mean_adj_price_cop"] = elem.loc[mask_w43].apply(
            lambda r: float(r["geom_mean_adj_price_cop"]) * shock_map[str(r["stratum_id"])],
            axis=1,
        )

        idx, _, _ = build_multilayer_index(
            elem, andemos, params, alpha_new_override=alpha_new
        )
        w43 = idx[idx["period"] == "2026-W43"]
        h_idx = float(w43[w43["layer"] == "0_headline"]["index_value"].iloc[0])
        h_pct = float(w43[w43["layer"] == "0_headline"]["pct_change_period"].iloc[0])

        for layer_name in ["1_brand", "2_model", "parallel_powertrain", "parallel_condition"]:
            sub = w43[w43["layer"] == layer_name]
            assert np.isclose(float((sub["basket_weight"] * sub["index_value"]).sum()), h_idx, atol=1e-8)
            assert np.isclose(float(sub["headline_contribution_pp"].sum()), h_pct, atol=1e-8)

    _check()


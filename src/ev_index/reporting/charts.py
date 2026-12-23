"""Generate interactive HTML Plotly charts from Gold CSV tables for GitHub Pages."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import plotly.graph_objects as go

from ev_index.reporting.fuel_charts import (
    generate_fuel_explorer_html,
    generate_fuel_overview_chart,
)

_PALETTE = [
    "#0f766e",  # Teal
    "#1d4ed8",  # Royal Blue
    "#d97706",  # Amber
    "#be123c",  # Crimson
    "#7c3aed",  # Violet
    "#047857",  # Emerald
    "#334155",  # Slate
    "#b45309",  # Rust
]


def _write_plotly_fragment(fig: go.Figure, out_path: Path, include_js: bool = True) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.update_layout(
        template="plotly_white",
        font={"family": "Inter, -apple-system, Segoe UI, Roboto, sans-serif", "size": 13},
        margin={"l": 55, "r": 25, "t": 55, "b": 50},
        hovermode="x unified",
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "xanchor": "left", "x": 0},
    )
    html_str = fig.to_html(
        full_html=True,
        include_plotlyjs="cdn" if include_js else False,
        config={"displaylogo": False, "responsive": True},
    )
    out_path.write_text(html_str, encoding="utf-8")


def generate_site_charts(repo_root: Path) -> list[Path]:
    """Read `data/public/*.csv` and render standalone interactive chart embeds under `docs/assets/charts/`."""
    root = Path(repo_root)
    pub = root / "data" / "public"
    charts_dir = root / "docs" / "assets" / "charts"
    charts_dir.mkdir(parents=True, exist_ok=True)

    idx = pd.read_csv(pub / "index_levels.csv")
    dep = pd.read_csv(pub / "depreciation_curves.csv")
    diag = pd.read_csv(pub / "diagnostics_summary.csv")

    wk = idx[idx["frequency"] == "weekly"].copy()
    written: list[Path] = []

    # 1. Headline vs Powertrain Sub-Indices
    fig_pt = go.Figure()
    head = wk[wk["layer"] == "0_headline"].sort_values("period")
    fig_pt.add_trace(
        go.Scatter(
            x=head["period"],
            y=head["index_value"],
            mode="lines+markers",
            name="Headline EV & HEV (ALL)",
            line={"width": 3.5, "color": "#0f172a"},
        )
    )
    pt_colors = {"BEV": "#0f766e", "PHEV": "#7c3aed", "HEV": "#d97706"}
    for pt_name, grp in wk[wk["layer"] == "parallel_powertrain"].groupby("group_id"):
        g = grp.sort_values("period")
        fig_pt.add_trace(
            go.Scatter(
                x=g["period"],
                y=g["index_value"],
                mode="lines+markers",
                name=f"{pt_name} Sub-Index",
                line={"width": 2.2, "color": pt_colors.get(str(pt_name), "#1d4ed8")},
            )
        )
    fig_pt.update_layout(
        title="Colombia EV & HEV Price Index — Headline vs. Powertrain (Base = 100)",
        yaxis_title="Index Level (Base = 100)",
        xaxis_title="ISO Week",
    )
    p1 = charts_dir / "headline_powertrain.html"
    _write_plotly_fragment(fig_pt, p1)
    written.append(p1)

    # 2. New vs Used Parallel Sub-Indices
    fig_cond = go.Figure()
    fig_cond.add_trace(
        go.Scatter(
            x=head["period"],
            y=head["index_value"],
            mode="lines",
            name="Composite Headline",
            line={"width": 3, "color": "#0f172a", "dash": "dot"},
        )
    )
    cond_colors = {"NEW": "#1d4ed8", "USED": "#be123c"}
    for c_name, grp in wk[wk["layer"] == "parallel_condition"].groupby("group_id"):
        g = grp.sort_values("period")
        fig_cond.add_trace(
            go.Scatter(
                x=g["period"],
                y=g["index_value"],
                mode="lines+markers",
                name=f"{c_name} Vehicles",
                line={"width": 2.5, "color": cond_colors.get(str(c_name), "#047857")},
            )
        )
    fig_cond.update_layout(
        title="Constant-Quality Price Index: New (0 km) vs. Used Vehicles",
        yaxis_title="Index Level (Base = 100)",
        xaxis_title="ISO Week",
    )
    p2 = charts_dir / "condition_new_vs_used.html"
    _write_plotly_fragment(fig_cond, p2)
    written.append(p2)

    # 3. Layer 1: Top Brands Index Explorer
    brands = wk[wk["layer"] == "1_brand"].copy()
    top_brands = (
        brands.groupby("group_id")["basket_weight"]
        .mean()
        .sort_values(ascending=False)
        .head(8)
        .index.tolist()
    )
    fig_br = go.Figure()
    for i, b_name in enumerate(top_brands):
        g = brands[brands["group_id"] == b_name].sort_values("period")
        w_pct = float(g["basket_weight"].iloc[0]) * 100.0
        fig_br.add_trace(
            go.Scatter(
                x=g["period"],
                y=g["index_value"],
                mode="lines+markers",
                name=f"{b_name} ({w_pct:.1f}%)",
                line={"width": 2.2, "color": _PALETTE[i % len(_PALETTE)]},
            )
        )
    fig_br.update_layout(
        title="Layer 1 — Price Index by Brand (Basket Share in Legend)",
        yaxis_title="Index Level (Base = 100)",
        xaxis_title="ISO Week",
    )
    p3 = charts_dir / "layer1_brands.html"
    _write_plotly_fragment(fig_br, p3)
    written.append(p3)

    # 4. Brand Percentage-Point Contributions ("Incidencia")
    fig_inc = go.Figure()
    all_brand_periods = sorted(brands["period"].unique().tolist())
    periods_after_base = all_brand_periods[1:]
    for i, b_name in enumerate(top_brands):
        g = brands[(brands["group_id"] == b_name) & (brands["period"].isin(periods_after_base))].sort_values("period")
        fig_inc.add_trace(
            go.Bar(
                x=g["period"],
                y=g["headline_contribution_pp"],
                name=str(b_name),
                marker_color=_PALETTE[i % len(_PALETTE)],
            )
        )
    if not periods_after_base and all_brand_periods:
        fig_inc.add_annotation(
            text=f"Base period ({all_brand_periods[0]} = 100.0) established — weekly contributions begin on Week 2.",
            xref="paper",
            yref="paper",
            x=0.5,
            y=0.5,
            showarrow=False,
            font={"size": 14, "color": "#475569"},
        )
    fig_inc.update_layout(
        barmode="relative",
        title="Weekly Inflation Contribution ('Incidencia' in Percentage Points) by Brand",
        yaxis_title="Contribution (pp)",
        xaxis_title="ISO Week",
    )
    p4 = charts_dir / "brand_contributions_pp.html"
    _write_plotly_fragment(fig_inc, p4)
    written.append(p4)

    # 5. Layer 2: Top Models Index Explorer
    models = wk[wk["layer"] == "2_model"].copy()
    top_models = (
        models.groupby("group_id")["basket_weight"]
        .mean()
        .sort_values(ascending=False)
        .head(8)
        .index.tolist()
    )
    fig_mod = go.Figure()
    for i, m_name in enumerate(top_models):
        g = models[models["group_id"] == m_name].sort_values("period")
        fig_mod.add_trace(
            go.Scatter(
                x=g["period"],
                y=g["index_value"],
                mode="lines+markers",
                name=str(m_name),
                line={"width": 2.1, "color": _PALETTE[i % len(_PALETTE)]},
            )
        )
    fig_mod.update_layout(
        title="Layer 2 — Top 8 Vehicle Models by ANDEMOS Expenditure Weight",
        yaxis_title="Index Level (Base = 100)",
        xaxis_title="ISO Week",
    )
    p5 = charts_dir / "layer2_top_models.html"
    _write_plotly_fragment(fig_mod, p5)
    written.append(p5)

    # 6. Cross-Sectional Age-Retention Depreciation Curves by Powertrain
    pt_dep = dep[dep["curve_type"] == "age_retention_powertrain_avg"].sort_values("vehicle_age")
    fig_dep = go.Figure()
    for pt_name, grp in pt_dep.groupby("powertrain"):
        fig_dep.add_trace(
            go.Scatter(
                x=grp["vehicle_age"],
                y=grp["retention_ratio"] * 100.0,
                mode="lines+markers",
                name=f"{pt_name} Retention %",
                line={"width": 3, "color": pt_colors.get(str(pt_name), "#1d4ed8")},
            )
        )
    fig_dep.update_layout(
        title="Cross-Sectional Value Retention Curve (% of 0-km Asking Price by Age)",
        xaxis_title="Vehicle Age (Years, Mileage-Normalized)",
        yaxis_title="Retained Value (% of New)",
    )
    p6 = charts_dir / "depreciation_retention.html"
    _write_plotly_fragment(fig_dep, p6)
    written.append(p6)

    # 7. Peer-Review Methodological Robustness Chart
    fig_rob = go.Figure()
    d_sorted = diag.sort_values("period")
    fig_rob.add_trace(
        go.Scatter(
            x=d_sorted["period"],
            y=d_sorted["headline_index"],
            mode="lines+markers",
            name="Headline (Stratified Quality-Adjusted Laspeyres/Jevons)",
            line={"width": 3.2, "color": "#0f172a"},
        )
    )
    if "matched_jevons_index" in d_sorted.columns:
        fig_rob.add_trace(
            go.Scatter(
                x=d_sorted["period"],
                y=d_sorted["matched_jevons_index"],
                mode="lines+markers",
                name="Matched-Listing (Repeat Item-ID Jevons)",
                line={"width": 2.2, "color": "#0f766e", "dash": "dash"},
            )
        )
    if "ex_mhev_headline_index" in d_sorted.columns:
        fig_rob.add_trace(
            go.Scatter(
                x=d_sorted["period"],
                y=d_sorted["ex_mhev_headline_index"],
                mode="lines+markers",
                name="Headline Ex-MHEV (BEV + PHEV + Full HEV Only)",
                line={"width": 2.2, "color": "#be123c", "dash": "dot"},
            )
        )
    fig_rob.update_layout(
        title="Peer-Review Robustness: Headline vs. Matched-Listing & Ex-MHEV Series",
        yaxis_title="Index Level (Base = 100)",
        xaxis_title="ISO Week",
    )
    p7 = charts_dir / "robustness_comparison.html"
    _write_plotly_fragment(fig_rob, p7)
    written.append(p7)

    # 8. Optional CREG Liquid Fuel Prices Explorer & Homepage Overview (Gasolina MC & ACPM)
    fuel_explorer = generate_fuel_explorer_html(repo_root=root)
    if fuel_explorer is not None:
        written.append(fuel_explorer)
    fuel_overview = generate_fuel_overview_chart(repo_root=root)
    if fuel_overview is not None:
        written.append(fuel_overview)

    return written

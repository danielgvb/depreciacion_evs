"""Quarterly catalog discovery auditor for newly active Colombian EV & HEV models."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pandas as pd

from ev_index.clean.matcher import CanonicalVehicleMatcher
from ev_index.clean.normalize import normalize_cop_price, strip_accents_lower
from ev_index.models import VehicleCatalog

_GENERIC_PLACEHOLDERS = {
    "",
    "otros",
    "otros modelos",
    "otras marcas",
    "otro",
    "otra",
    "none",
    "nan",
    "n/a",
}


def audit_unmatched_catalog_candidates(
    raw_df: pd.DataFrame,
    catalog: VehicleCatalog,
    index_params: dict[str, Any],
    trailing_weeks: int = 12,
    min_unique_vehicles: int = 5,
) -> pd.DataFrame:
    """Identify high-volume unmatched EV/HEV `(brand, model, fuel)` pairs from recent snapshots."""
    if raw_df.empty:
        return pd.DataFrame()

    weeks_sorted = sorted(raw_df["iso_week"].astype(str).unique().tolist())
    active_weeks = set(weeks_sorted[-max(1, int(trailing_weeks)) :])
    window = raw_df[raw_df["iso_week"].astype(str).isin(active_weeks)].copy()

    # Deduplicate by item_id so persistent listings count once across the trailing window
    window = window.drop_duplicates(subset=["item_id"], keep="last").reset_index(drop=True)

    out_cfg = index_params.get("outlier_filtering", {})
    g_min = float(out_cfg.get("global_min_price_cop", 32_000_000))
    g_max = float(out_cfg.get("global_max_price_cop", 950_000_000))
    rescale = bool(out_cfg.get("rescale_truncated_thousands", True))
    excluded_kws = [strip_accents_lower(k) for k in out_cfg.get("excluded_title_keywords", [])]

    matcher = CanonicalVehicleMatcher(catalog)
    unmatched_rows: list[dict[str, Any]] = []

    for row in window.to_dict(orient="records"):
        title_norm = strip_accents_lower(row.get("title"))
        if any(kw in title_norm for kw in excluded_kws if kw):
            continue

        norm_price, _, price_err = normalize_cop_price(
            row.get("price_cop"),
            row.get("currency_id"),
            rescale_truncated_thousands=rescale,
        )
        if price_err is not None or norm_price is None or not (g_min <= norm_price <= g_max):
            continue

        matched = matcher.match(
            brand_raw=row.get("brand_raw"),
            model_raw=row.get("model_raw"),
            trim_raw=row.get("trim_raw"),
            title=row.get("title"),
            fuel_raw=row.get("fuel_raw"),
        )
        if matched is not None:
            continue

        brand_clean = str(row.get("brand_raw") or "").strip()
        model_clean = str(row.get("model_raw") or "").strip()
        fuel_clean = str(row.get("fuel_raw") or "").strip()

        if strip_accents_lower(brand_clean) in _GENERIC_PLACEHOLDERS:
            continue
        if strip_accents_lower(model_clean) in _GENERIC_PLACEHOLDERS:
            continue

        fuel_norm = strip_accents_lower(fuel_clean)
        suggested_pt = "BEV" if "elec" in fuel_norm else "HEV"

        unmatched_rows.append(
            {
                "item_id": str(row["item_id"]),
                "brand_raw": brand_clean,
                "model_raw": model_clean,
                "fuel_raw": fuel_clean,
                "suggested_powertrain": suggested_pt,
                "price_cop": float(norm_price),
                "title": str(row.get("title") or "").strip(),
            }
        )

    if not unmatched_rows:
        return pd.DataFrame(
            columns=[
                "brand_raw",
                "model_raw",
                "fuel_raw",
                "suggested_powertrain",
                "unique_vehicles",
                "min_price_cop",
                "median_price_cop",
                "max_price_cop",
                "sample_title",
                "weeks_scanned",
            ]
        )

    udf = pd.DataFrame(unmatched_rows)
    grouped = (
        udf.groupby(["brand_raw", "model_raw", "fuel_raw", "suggested_powertrain"], as_index=False)
        .agg(
            unique_vehicles=("item_id", "nunique"),
            min_price_cop=("price_cop", "min"),
            median_price_cop=("price_cop", "median"),
            max_price_cop=("price_cop", "max"),
            sample_title=("title", "first"),
        )
        .sort_values(["unique_vehicles", "brand_raw", "model_raw"], ascending=[False, True, True])
        .reset_index(drop=True)
    )
    grouped = grouped[grouped["unique_vehicles"] >= int(min_unique_vehicles)].reset_index(drop=True)
    grouped["weeks_scanned"] = f"{min(active_weeks)}..{max(active_weeks)}"
    return grouped


def render_catalog_audit_markdown(
    candidates_df: pd.DataFrame,
    top_yaml_snippets: int = 10,
) -> str:
    """Render a peer-reviewable GitHub Issue body with candidate table & starter YAML snippets."""
    if candidates_df.empty:
        return (
            "## Quarterly EV & HEV Catalog Discovery Audit\n\n"
            "No unmatched EV/HEV models met the minimum listing threshold in the trailing window.\n"
        )

    window_label = str(candidates_df["weeks_scanned"].iloc[0])
    lines = [
        "## Quarterly EV & HEV Catalog Discovery Audit",
        "",
        f"Scanned unique live listings across **`{window_label}`** and detected "
        f"**{len(candidates_df)}** unmatched `(brand, model, fuel)` candidates not currently "
        "in `data/reference/vehicle_catalog.yml`.",
        "",
        "| Brand | Model | Fuel | Suggested Powertrain | Unique Listings | Min Price (COP) | Median Price (COP) | Max Price (COP) |",
        "| :--- | :--- | :--- | :---: | ---: | ---: | ---: | ---: |",
    ]
    for r in candidates_df.head(25).to_dict(orient="records"):
        lines.append(
            f"| {r['brand_raw']} | {r['model_raw']} | {r['fuel_raw']} | `{r['suggested_powertrain']}` | "
            f"{int(r['unique_vehicles'])} | {int(r['min_price_cop']):,} | "
            f"{int(r['median_price_cop']):,} | {int(r['max_price_cop']):,} |"
        )

    lines.extend(
        [
            "",
            "### Draft YAML Snippets for Top Candidates (`data/reference/vehicle_catalog.yml`)",
            "",
            "> Review each candidate to confirm electrified trim disambiguation (`FULL_HEV` vs. `MHEV` vs. `PHEV` vs. `BEV`) before adding.",
            "",
            "```yaml",
        ]
    )

    for r in candidates_df.head(top_yaml_snippets).to_dict(orient="records"):
        brand = str(r["brand_raw"])
        model = str(r["model_raw"])
        pt = str(r["suggested_powertrain"])
        hsub = "null" if pt == "BEV" else '"FULL_HEV"'
        req_sig = "false" if pt == "BEV" else "true"
        low_b = max(35_000_000, int(round(float(r["min_price_cop"]) * 0.75, -6)))
        high_b = min(900_000_000, int(round(float(r["max_price_cop"]) * 1.25, -6)))
        pat = re.sub(r"\s+", r"\\s*", re.escape(strip_accents_lower(model)))
        lines.extend(
            [
                f'  - brand: "{brand}"',
                f'    model: "{model}"',
                f'    powertrain: "{pt}"',
                f"    hybrid_subtype: {hsub}",
                '    segment: "SUV"',
                f'    match_patterns: ["\\\\b{pat}\\\\b"]',
                "    exclude_patterns: []",
                f"    requires_electrified_signal: {req_sig}",
                f"    min_price_cop: {low_b}",
                f"    max_price_cop: {high_b}",
                "",
            ]
        )

    lines.append("```")
    return "\n".join(lines) + "\n"

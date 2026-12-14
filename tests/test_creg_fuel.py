"""Tests for the CREG Gasolina MC & ACPM city price scraper, index builder, and explorer."""

from __future__ import annotations

from pathlib import Path

import pytest

from ev_index.ingest.creg_fuel import (
    TOP_13_CITIES,
    build_creg_fuel_outputs,
    collect_and_build_creg_fuel,
    compute_city_subset_average,
    is_summary_row,
    normalize_city_name,
    parse_cop_price,
    parse_creg_fuel_html,
    parse_spanish_effective_date,
    upsert_creg_fuel_raw,
)
from ev_index.reporting.fuel_charts import (
    generate_fuel_explorer_html,
    generate_fuel_overview_chart,
)

REPO_ROOT = Path(__file__).resolve().parents[1]

SAMPLE_CREG_HTML = """
<html><body>
<table>
  <caption><h3><strong>Precios vigentes a partir del 1 de diciembre del 2026 (13 ciudades principales)</strong></h3></caption>
  <tbody>
    <tr><th>No.</th><th>Ciudad</th><th>Gasolina MC ($/gal)</th><th>ACPM ($/gal)</th></tr>
    <tr><td>1</td><td><strong>Bogot&aacute;</strong></td><td>16.331</td><td>11.616</td></tr>
    <tr><td>2</td><td><strong>Medell&iacute;n</strong></td><td>16.251</td><td>11.640</td></tr>
    <tr><td>3</td><td><strong>Cali</strong></td><td>16.340</td><td>11.760</td></tr>
    <tr><td>4</td><td><strong>Cartagena</strong></td><td>15.481</td><td>11/.016</td></tr>
    <tr><td>5</td><td><strong>C&uacute;cuta</strong></td><td>14.281</td><td>9.486</td></tr>
    <tr><td></td><td><strong>Promedio PVP precio (13 ciudades principales)</strong></td><td>15.737</td><td>11.104</td></tr>
  </tbody>
</table>
<table>
  <caption>Precios de referencia por ciudades - Vigencia de julio de 2022</caption>
  <tbody>
    <tr><th>No.</th><th>Ciudad</th><th>Gasolina MC ($/gal)</th><th>ACPM ($/gal)</th></tr>
    <tr><td>1</td><td>Bogot&aacute; D.C.</td><td>9.523</td><td>9.302</td></tr>
    <tr><td>2</td><td>Medell&iacute;n</td><td>9464</td><td>9319</td></tr>
    <tr><td>3</td><td>Manizalez</td><td>9.514</td><td>9.286</td></tr>
    <tr><td>4</td><td>Manizales</td><td>9514</td><td>9286</td></tr>
    <tr><td>5</td><td>Neiva</td><td>9.580</td><td>9.390</td></tr>
  </tbody>
</table>
</body></html>
"""


@pytest.mark.parametrize(
    ("caption", "expected"),
    [
        (
            "Precios vigentes a partir del 1 de diciembre del 2026 (13 ciudades principales)",
            "2026-12-01",
        ),
        (
            "Precios de referencia por ciudades - Vigencia de 5 de agosto de 2023",
            "2023-08-05",
        ),
        ("Precios de referencia por ciudades - Vigencia de julio de 2022", "2022-07-01"),
        ("Precios de referencia por ciudades - Vigencia 01 Febrero de 2022", "2022-02-01"),
        ("Precios de referencia por ciudades - Vigencia 12 de Marzo de 2022", "2022-03-12"),
        ("Unrelated table caption", None),
    ],
)
def test_parse_spanish_effective_date(caption: str, expected: str | None) -> None:
    assert parse_spanish_effective_date(caption) == expected


@pytest.mark.parametrize(
    ("raw_val", "expected"),
    [
        ("16.331", 16331.0),
        ("13973", 13973.0),
        ("11/.016", 11016.0),
        ("$ 15.886", 15886.0),
        ("15.886,50", 15886.5),
        ("-", None),
        ("", None),
    ],
)
def test_parse_cop_price(raw_val: str, expected: float | None) -> None:
    assert parse_cop_price(raw_val) == expected


def test_city_normalization_and_summary_detection() -> None:
    assert normalize_city_name("Bogotá D.C.") == "Bogotá"
    assert normalize_city_name("Manizalez") == "Manizales"
    assert normalize_city_name("Medellin") == "Medellín"
    assert is_summary_row("Promedio PVP precio (13 ciudades principales)")
    assert is_summary_row("Promedio PVP precio - 18 Ciudades")
    assert not is_summary_row("Bogotá D.C.")


def test_parse_creg_html_dedups_and_sanitizes() -> None:
    city_df, pub_avg = parse_creg_fuel_html(SAMPLE_CREG_HTML)

    # Summary row excluded from city_df and captured separately
    assert len(pub_avg) == 1
    assert not city_df["city"].str.contains("Promedio", case=False).any()

    # Duplicate Manizales/Manizalez in 2022-07-01 collapsed to a single row
    jul_2022 = city_df[city_df["effective_date"] == "2022-07-01"]
    assert list(jul_2022["city"]).count("Manizales") == 1
    assert set(jul_2022["city"]) == {"Bogotá", "Medellín", "Manizales", "Neiva"}

    # Stray slash typo '11/.016' parsed cleanly for Cartagena
    cartagena = city_df[
        (city_df["effective_date"] == "2026-12-01") & (city_df["city"] == "Cartagena")
    ].iloc[0]
    assert cartagena["acpm_cop_gal"] == 11016.0


def test_custom_subset_average_and_end_to_end_explorer(tmp_path: Path) -> None:
    html_file = tmp_path / "creg_sample.html"
    html_file.write_text(SAMPLE_CREG_HTML, encoding="utf-8")

    city_df, indices_df = collect_and_build_creg_fuel(
        repo_root=tmp_path,
        from_html=html_file,
    )
    assert set(indices_df["group_id"]) == {"13_cities_avg", "all_cities_avg"}

    assert (tmp_path / "data" / "raw" / "creg" / "fuel_prices_city.csv").is_file()
    assert (tmp_path / "data" / "public" / "fuel_prices_city.csv").is_file()
    assert (tmp_path / "data" / "public" / "fuel_price_indices.csv").is_file()

    # Check top13 vs extra city flags
    neiva_flag = city_df.loc[city_df["city"] == "Neiva", "is_top13_city"].iloc[0]
    bogota_flag = city_df.loc[city_df["city"] == "Bogotá", "is_top13_city"].iloc[0]
    assert bool(neiva_flag) is False
    assert bool(bogota_flag) is True

    # Custom 2-city subset average equals exact arithmetic mean
    subset = compute_city_subset_average(
        city_df, cities=["Bogotá", "Medellín"], group_id="bog_med"
    )
    dec_row = subset[subset["effective_date"] == "2026-12-01"].iloc[0]
    assert dec_row["n_cities"] == 2
    assert dec_row["gasolina_avg_cop_gal"] == pytest.approx((16331.0 + 16251.0) / 2.0)
    assert dec_row["acpm_avg_cop_gal"] == pytest.approx((11616.0 + 11640.0) / 2.0)

    # First period of index equals 100.0
    assert subset.iloc[0]["gasolina_index_base100"] == pytest.approx(100.0)
    assert subset.iloc[0]["acpm_index_base100"] == pytest.approx(100.0)

    # Upsert preserves historical dates even if a later scrape only has newer rows
    newer_only = city_df[city_df["effective_date"] == "2026-12-01"].copy()
    newer_only["scraped_at_utc"] = "2026-12-15T12:00:00Z"
    newer_only["source_url"] = "https://creg.gov.co/test"
    merged = upsert_creg_fuel_raw(
        newer_only, tmp_path / "data" / "raw" / "creg" / "fuel_prices_city.csv"
    )
    assert set(merged["effective_date"]) == {"2022-07-01", "2026-12-01"}

    # Generate interactive HTML explorer & homepage overview chart
    out_html = generate_fuel_explorer_html(repo_root=tmp_path)
    assert out_html is not None and out_html.is_file()
    html_text = out_html.read_text(encoding="utf-8")
    assert "FUEL_DATA" in html_text
    assert "Bogotá" in html_text
    assert "13 Main Cities (CREG)" in html_text

    overview_html = generate_fuel_overview_chart(repo_root=tmp_path)
    assert overview_html is not None and overview_html.is_file()
    assert overview_html.stat().st_size > 1000


def test_committed_creg_dataset_integrity_if_present() -> None:
    """Validate the committed live CREG dataset in the repository."""
    raw_csv = REPO_ROOT / "data" / "raw" / "creg" / "fuel_prices_city.csv"
    if not raw_csv.is_file():
        pytest.skip("Committed CREG raw CSV not present yet.")

    result = build_creg_fuel_outputs(repo_root=REPO_ROOT)
    assert result is not None
    city_df, idx_df = result

    # No duplicate (effective_date, city) rows
    assert not city_df.duplicated(subset=["effective_date", "city"]).any()
    # All 13 main cities present
    assert set(TOP_13_CITIES).issubset(set(city_df["city"]))
    # Plausible price range (COP/gallon)
    assert (city_df["gasolina_cop_gal"].dropna() >= 5_000).all()
    assert (city_df["acpm_cop_gal"].dropna() >= 5_000).all()
    assert (city_df["gasolina_cop_gal"].dropna() <= 50_000).all()
    assert (city_df["acpm_cop_gal"].dropna() <= 50_000).all()
    # Both aggregate baskets present
    assert set(idx_df["group_id"]) == {"13_cities_avg", "all_cities_avg"}

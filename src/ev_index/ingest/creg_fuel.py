"""CREG Colombia liquid fuel price (Gasolina Motor Corriente & ACPM) scraper and index builder.

Scrapes the official CREG publication:
    https://creg.gov.co/publicaciones/15565/precios-de-combustibles-liquidos/

Handles all historical HTML tables (2022-present), normalizes city names and Colombian
thousands-separator formatting, deduplicates repeated rows in historical tables, computes
13-city / custom-subset averages and Base=100 fuel price indices, and exports Gold CSVs.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
from bs4 import BeautifulSoup, Tag

logger = logging.getLogger(__name__)

DEFAULT_CREG_FUEL_URL = (
    "https://creg.gov.co/publicaciones/15565/precios-de-combustibles-liquidos/"
)

# Official CREG 13 main cities ("13 ciudades principales") in standard publication order.
TOP_13_CITIES: tuple[str, ...] = (
    "Bogotá",
    "Medellín",
    "Cali",
    "Barranquilla",
    "Cartagena",
    "Montería",
    "Bucaramanga",
    "Villavicencio",
    "Pereira",
    "Manizales",
    "Ibagué",
    "Pasto",
    "Cúcuta",
)

# Canonical city metadata (department, geographic coordinates, official 13-city flag).
CITY_METADATA: dict[str, dict[str, Any]] = {
    "Bogotá": {"department": "Bogotá D.C.", "lat": 4.7110, "lon": -74.0721, "is_top13_city": True, "order": 1},
    "Medellín": {"department": "Antioquia", "lat": 6.2442, "lon": -75.5812, "is_top13_city": True, "order": 2},
    "Cali": {"department": "Valle del Cauca", "lat": 3.4516, "lon": -76.5320, "is_top13_city": True, "order": 3},
    "Barranquilla": {"department": "Atlántico", "lat": 10.9685, "lon": -74.7813, "is_top13_city": True, "order": 4},
    "Cartagena": {"department": "Bolívar", "lat": 10.3910, "lon": -75.4794, "is_top13_city": True, "order": 5},
    "Montería": {"department": "Córdoba", "lat": 8.7479, "lon": -75.8814, "is_top13_city": True, "order": 6},
    "Bucaramanga": {"department": "Santander", "lat": 7.1193, "lon": -73.1227, "is_top13_city": True, "order": 7},
    "Villavicencio": {"department": "Meta", "lat": 4.1420, "lon": -73.6266, "is_top13_city": True, "order": 8},
    "Pereira": {"department": "Risaralda", "lat": 4.8133, "lon": -75.6961, "is_top13_city": True, "order": 9},
    "Manizales": {"department": "Caldas", "lat": 5.0703, "lon": -75.5138, "is_top13_city": True, "order": 10},
    "Ibagué": {"department": "Tolima", "lat": 4.4389, "lon": -75.2322, "is_top13_city": True, "order": 11},
    "Pasto": {"department": "Nariño", "lat": 1.2136, "lon": -77.2811, "is_top13_city": True, "order": 12},
    "Cúcuta": {"department": "Norte de Santander", "lat": 7.8939, "lon": -72.5078, "is_top13_city": True, "order": 13},
    "Santa Marta": {"department": "Magdalena", "lat": 11.2408, "lon": -74.1990, "is_top13_city": False, "order": 14},
    "Sincelejo": {"department": "Sucre", "lat": 9.3047, "lon": -75.3978, "is_top13_city": False, "order": 15},
    "Tunja": {"department": "Boyacá", "lat": 5.5353, "lon": -73.3678, "is_top13_city": False, "order": 16},
    "Armenia": {"department": "Quindío", "lat": 4.5339, "lon": -75.6811, "is_top13_city": False, "order": 17},
    "Neiva": {"department": "Huila", "lat": 2.9273, "lon": -75.2819, "is_top13_city": False, "order": 18},
}

_CITY_ALIASES: dict[str, str] = {
    "bogota": "Bogotá",
    "bogota d.c.": "Bogotá",
    "bogota dc": "Bogotá",
    "bogota d.c": "Bogotá",
    "medellin": "Medellín",
    "cali": "Cali",
    "barranquilla": "Barranquilla",
    "cartagena": "Cartagena",
    "cartagena de indias": "Cartagena",
    "monteria": "Montería",
    "bucaramanga": "Bucaramanga",
    "villavicencio": "Villavicencio",
    "pereira": "Pereira",
    "manizales": "Manizales",
    "manizalez": "Manizales",  # Known typo in historical CREG HTML tables
    "ibague": "Ibagué",
    "pasto": "Pasto",
    "san juan de pasto": "Pasto",
    "cucuta": "Cúcuta",
    "santa marta": "Santa Marta",
    "sincelejo": "Sincelejo",
    "tunja": "Tunja",
    "armenia": "Armenia",
    "neiva": "Neiva",
}

_SPANISH_MONTHS: dict[str, int] = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}

_DATE_PATTERN = re.compile(
    r"(?:(\d{1,2})\s*(?:de\s+)?)?"
    r"(enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|octubre|noviembre|diciembre)"
    r"\s*(?:de|del)?\s*(20\d{2})",
    re.IGNORECASE,
)


def _clean_text(text: str) -> str:
    cleaned = text.replace("\xa0", " ")
    return re.sub(r"\s+", " ", cleaned).strip()


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def normalize_city_name(raw_city: str) -> str:
    """Normalize CREG city strings (accents, 'D.C.' suffix, known typos)."""
    cleaned = _clean_text(raw_city)
    key = _strip_accents(cleaned).lower().strip(" .,-")
    if key in _CITY_ALIASES:
        return _CITY_ALIASES[key]
    return cleaned


def is_summary_row(raw_city: str) -> bool:
    """Return True if a table row is an aggregate/average row rather than a city."""
    key = _strip_accents(_clean_text(raw_city)).lower()
    return any(
        token in key
        for token in ("promedio", "total", "media", "ciudades principales", "nacional")
    )


def parse_spanish_effective_date(caption: str) -> str | None:
    """Parse Spanish CREG vigencia captions into ISO `YYYY-MM-DD` date strings.

    Handles variants such as:
    - 'Precios vigentes a partir del 1 de diciembre del 2026 (13 ciudades principales)'
    - 'Precios de referencia por ciudades - Vigencia de 5 de agosto de 2023'
    - 'Precios de referencia por ciudades - Vigencia de julio de 2022' (defaults to day 01)
    - 'Precios de referencia por ciudades - Vigencia 01 Febrero de 2022'
    """
    cleaned = _clean_text(caption)
    m = _DATE_PATTERN.search(cleaned)
    if not m:
        return None
    day = int(m.group(1)) if m.group(1) else 1
    month = _SPANISH_MONTHS[m.group(2).lower()]
    year = int(m.group(3))
    try:
        dt = datetime(year, month, day)
    except ValueError:
        return None
    return dt.strftime("%Y-%m-%d")


def parse_cop_price(raw_val: str) -> float | None:
    """Parse Colombian COP/gallon price strings, tolerating CREG formatting quirks.

    Examples handled:
    - '16.331' -> 16331.0
    - '13973' -> 13973.0
    - '11/.016' -> 11016.0  (observed typo in CREG 2026-04-01 Cartagena ACPM cell)
    - '$ 15.886' -> 15886.0
    - '15.886,50' -> 15886.5
    """
    s = _clean_text(raw_val)
    if not s or s in ("-", "—", "N/A", "n/a", "ND", "nd"):
        return None
    # Strip currency symbols, whitespace, and stray slash typos like '11/.016'
    s = re.sub(r"[$COPcop/\s]", "", s)
    if not s:
        return None

    val: float | None = None
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", s):
        val = float(s.replace(".", ""))
    elif re.fullmatch(r"\d+", s):
        val = float(s)
    elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+,\d+", s):
        val = float(s.replace(".", "").replace(",", "."))
    elif re.fullmatch(r"\d{1,3}(?:,\d{3})+", s):
        val = float(s.replace(",", ""))
    elif re.fullmatch(r"\d+,\d+", s):
        val = float(s.replace(",", "."))
    elif re.fullmatch(r"\d+\.\d+", s):
        # Plain decimal number (e.g. '16331.5'); note 3-digit fractional with <=2 leading digits
        # is already matched as dot-thousands above.
        val = float(s)

    if val is None or not (1_000.0 <= val <= 200_000.0):
        return None
    return round(val, 2)


def _find_table_caption(table: Tag) -> str:
    caption_tag = table.find("caption")
    if caption_tag is not None:
        txt = _clean_text(caption_tag.get_text(" "))
        if txt:
            return txt
    # Fallback: scan immediate preceding headings/paragraphs
    prev = table.find_previous_sibling(["h1", "h2", "h3", "h4", "p", "div"])
    if prev is not None:
        return _clean_text(prev.get_text(" "))
    return ""


def _locate_columns(header_cells: list[str]) -> tuple[int, int, int] | None:
    """Locate (city_idx, gasolina_idx, acpm_idx) in a table header row."""
    norm = [_strip_accents(c).lower() for c in header_cells]
    city_idx = next((i for i, h in enumerate(norm) if "ciudad" in h), None)
    gas_idx = next((i for i, h in enumerate(norm) if "gasolina" in h), None)
    acpm_idx = next(
        (i for i, h in enumerate(norm) if "acpm" in h or "diesel" in h), None
    )
    if city_idx is None or gas_idx is None or acpm_idx is None:
        return None
    return city_idx, gas_idx, acpm_idx


def parse_creg_fuel_html(
    html_content: str,
    source_url: str = DEFAULT_CREG_FUEL_URL,
    scraped_at_utc: str | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Parse all CREG city-level Gasolina & ACPM tables from the publication HTML.

    Returns:
        (city_df, published_averages_df)
    """
    ts = scraped_at_utc or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    soup = BeautifulSoup(html_content, "html.parser")

    city_rows: list[dict[str, Any]] = []
    published_avg_rows: list[dict[str, Any]] = []

    for table in soup.find_all("table"):
        tr_list = table.find_all("tr")
        if len(tr_list) < 2:
            continue

        # Find header row within first 2 rows
        col_map = None
        data_start_idx = 1
        for r_i, tr in enumerate(tr_list[:2]):
            hdr_cells = [_clean_text(c.get_text(" ")) for c in tr.find_all(["th", "td"])]
            col_map = _locate_columns(hdr_cells)
            if col_map is not None:
                data_start_idx = r_i + 1
                break
        if col_map is None:
            continue

        caption = _find_table_caption(table)
        effective_date = parse_spanish_effective_date(caption)
        if effective_date is None:
            logger.warning("Skipping CREG fuel table with unparseable caption: %r", caption)
            continue

        city_idx, gas_idx, acpm_idx = col_map
        min_cols = max(city_idx, gas_idx, acpm_idx) + 1

        for tr in tr_list[data_start_idx:]:
            cells = [_clean_text(c.get_text(" ")) for c in tr.find_all(["td", "th"])]
            if len(cells) < min_cols:
                continue

            raw_city = cells[city_idx]
            if not raw_city:
                continue

            gas_val = parse_cop_price(cells[gas_idx])
            acpm_val = parse_cop_price(cells[acpm_idx])
            if gas_val is None and acpm_val is None:
                continue

            if is_summary_row(raw_city):
                published_avg_rows.append(
                    {
                        "effective_date": effective_date,
                        "label": raw_city,
                        "gasolina_cop_gal": gas_val,
                        "acpm_cop_gal": acpm_val,
                        "source_caption": caption,
                    }
                )
                continue

            city = normalize_city_name(raw_city)
            city_rows.append(
                {
                    "effective_date": effective_date,
                    "city": city,
                    "gasolina_cop_gal": gas_val,
                    "acpm_cop_gal": acpm_val,
                    "source_caption": caption,
                    "scraped_at_utc": ts,
                    "source_url": source_url,
                }
            )

    if not city_rows:
        raise ValueError(
            f"No CREG liquid fuel price tables could be parsed from {source_url}."
        )

    city_df = pd.DataFrame(city_rows)
    # Deduplicate (effective_date, city), preserving first occurrence (handles CREG Table 45 dups)
    city_df = (
        city_df.drop_duplicates(subset=["effective_date", "city"], keep="first")
        .sort_values(
            by=["effective_date", "city"],
            ascending=[True, True],
        )
        .reset_index(drop=True)
    )

    pub_avg_df = (
        pd.DataFrame(published_avg_rows)
        .drop_duplicates(subset=["effective_date", "label"], keep="first")
        .sort_values("effective_date")
        .reset_index(drop=True)
        if published_avg_rows
        else pd.DataFrame(
            columns=["effective_date", "label", "gasolina_cop_gal", "acpm_cop_gal", "source_caption"]
        )
    )
    return city_df, pub_avg_df


def fetch_creg_fuel_html(
    url: str = DEFAULT_CREG_FUEL_URL,
    timeout_seconds: float = 30.0,
    user_agent: str = "ColombiaEVIndexResearchBot/0.1 (+https://github.com/danielgvb/depreciacion_evs)",
) -> str:
    """Download the live CREG liquid fuel prices HTML publication."""
    headers = {
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "es-CO,es;q=0.9,en;q=0.8",
    }
    with httpx.Client(
        timeout=timeout_seconds,
        follow_redirects=True,
        headers=headers,
    ) as client:
        response = client.get(url)
        response.raise_for_status()
        return response.text


def upsert_creg_fuel_raw(
    incoming_df: pd.DataFrame,
    raw_csv_path: Path,
) -> pd.DataFrame:
    """Idempotently merge newly scraped CREG fuel prices into `data/raw/creg/fuel_prices_city.csv`.

    Preserves historical records even if CREG archives older tables from its webpage,
    while updating any date/city pair whose values were corrected upstream.
    """
    raw_csv_path = Path(raw_csv_path)
    raw_csv_path.parent.mkdir(parents=True, exist_ok=True)

    cols = [
        "effective_date",
        "city",
        "gasolina_cop_gal",
        "acpm_cop_gal",
        "source_caption",
        "scraped_at_utc",
        "source_url",
    ]
    incoming = incoming_df[cols].copy()

    if raw_csv_path.is_file() and raw_csv_path.stat().st_size > 0:
        existing = pd.read_csv(raw_csv_path)
        for col in cols:
            if col not in existing.columns:
                existing[col] = np.nan
        merged = pd.concat([existing[cols], incoming], ignore_index=True)
        # Keep the latest scraped version for each (effective_date, city)
        merged = merged.drop_duplicates(subset=["effective_date", "city"], keep="last")
    else:
        merged = incoming.drop_duplicates(subset=["effective_date", "city"], keep="last")

    merged["city_order"] = merged["city"].map(
        lambda c: CITY_METADATA.get(str(c), {}).get("order", 999)
    )
    merged = (
        merged.sort_values(["effective_date", "city_order", "city"])
        .drop(columns=["city_order"])
        .reset_index(drop=True)
    )
    merged.to_csv(raw_csv_path, index=False)
    return merged


def compute_city_subset_average(
    city_df: pd.DataFrame,
    cities: Iterable[str] | None = None,
    group_id: str = "custom_selection",
    base_value: float = 100.0,
) -> pd.DataFrame:
    """Compute equal-weighted time series and Base=100 index for any chosen subset of cities.

    Args:
        city_df: Clean city-level fuel prices DataFrame with `effective_date`, `city`,
                 `gasolina_cop_gal`, `acpm_cop_gal`.
        cities: Iterable of canonical city names to include. If None, uses all cities.
        group_id: Label for the aggregate series (e.g., `'13_cities_avg'`, `'all_cities_avg'`).
        base_value: Reference index value at the earliest period (default 100.0).
    """
    sub = city_df.copy()
    if cities is not None:
        city_set = {normalize_city_name(c) for c in cities}
        sub = sub[sub["city"].isin(city_set)]

    if sub.empty:
        return pd.DataFrame(
            columns=[
                "effective_date",
                "year_month",
                "group_id",
                "n_cities",
                "gasolina_avg_cop_gal",
                "acpm_avg_cop_gal",
                "spread_avg_cop_gal",
                "gasolina_index_base100",
                "acpm_index_base100",
                "gasolina_pct_change_prev",
                "acpm_pct_change_prev",
                "gasolina_yoy_pct",
                "acpm_yoy_pct",
            ]
        )

    agg = (
        sub.groupby("effective_date", as_index=False)
        .agg(
            n_cities=("city", "nunique"),
            gasolina_avg_cop_gal=("gasolina_cop_gal", "mean"),
            acpm_avg_cop_gal=("acpm_cop_gal", "mean"),
        )
        .sort_values("effective_date")
        .reset_index(drop=True)
    )
    agg["year_month"] = agg["effective_date"].str.slice(0, 7)
    agg["group_id"] = group_id
    agg["spread_avg_cop_gal"] = agg["gasolina_avg_cop_gal"] - agg["acpm_avg_cop_gal"]

    base_gas = float(agg["gasolina_avg_cop_gal"].dropna().iloc[0])
    base_acpm = float(agg["acpm_avg_cop_gal"].dropna().iloc[0])
    agg["gasolina_index_base100"] = (agg["gasolina_avg_cop_gal"] / base_gas) * base_value
    agg["acpm_index_base100"] = (agg["acpm_avg_cop_gal"] / base_acpm) * base_value

    agg["gasolina_pct_change_prev"] = agg["gasolina_avg_cop_gal"].pct_change() * 100.0
    agg["acpm_pct_change_prev"] = agg["acpm_avg_cop_gal"].pct_change() * 100.0

    # Compute approximate YoY % change by finding the nearest observation >= 330 days earlier
    dates_dt = pd.to_datetime(agg["effective_date"])
    gas_yoy: list[float] = []
    acpm_yoy: list[float] = []
    for i, cur_dt in enumerate(dates_dt):
        target_dt = cur_dt - pd.Timedelta(days=365)
        prior_mask = dates_dt <= (cur_dt - pd.Timedelta(days=300))
        if not prior_mask.any():
            gas_yoy.append(np.nan)
            acpm_yoy.append(np.nan)
            continue
        diffs = (dates_dt[prior_mask] - target_dt).abs()
        best_idx = int(diffs.idxmin())
        if diffs.loc[best_idx] > pd.Timedelta(days=65):
            gas_yoy.append(np.nan)
            acpm_yoy.append(np.nan)
            continue
        prev_g = float(agg.loc[best_idx, "gasolina_avg_cop_gal"])
        prev_a = float(agg.loc[best_idx, "acpm_avg_cop_gal"])
        cur_g = float(agg.loc[i, "gasolina_avg_cop_gal"])
        cur_a = float(agg.loc[i, "acpm_avg_cop_gal"])
        gas_yoy.append(((cur_g / prev_g) - 1.0) * 100.0 if prev_g > 0 else np.nan)
        acpm_yoy.append(((cur_a / prev_a) - 1.0) * 100.0 if prev_a > 0 else np.nan)

    agg["gasolina_yoy_pct"] = gas_yoy
    agg["acpm_yoy_pct"] = acpm_yoy

    return agg[
        [
            "effective_date",
            "year_month",
            "group_id",
            "n_cities",
            "gasolina_avg_cop_gal",
            "acpm_avg_cop_gal",
            "spread_avg_cop_gal",
            "gasolina_index_base100",
            "acpm_index_base100",
            "gasolina_pct_change_prev",
            "acpm_pct_change_prev",
            "gasolina_yoy_pct",
            "acpm_yoy_pct",
        ]
    ]


def build_creg_fuel_outputs(
    repo_root: Path,
    base_value: float = 100.0,
) -> tuple[pd.DataFrame, pd.DataFrame] | None:
    """Read `data/raw/creg/fuel_prices_city.csv` and write Gold public fuel CSVs.

    Returns `(public_city_df, public_indices_df)` or `None` if no raw CREG CSV exists yet.
    """
    root = Path(repo_root)
    raw_csv = root / "data" / "raw" / "creg" / "fuel_prices_city.csv"
    if not raw_csv.is_file() or raw_csv.stat().st_size == 0:
        return None

    df = pd.read_csv(raw_csv)
    df["city"] = df["city"].map(normalize_city_name)
    df["effective_date"] = df["effective_date"].astype(str)
    df["year_month"] = df["effective_date"].str.slice(0, 7)
    df["gasolina_cop_gal"] = pd.to_numeric(df["gasolina_cop_gal"], errors="coerce")
    df["acpm_cop_gal"] = pd.to_numeric(df["acpm_cop_gal"], errors="coerce")
    df = df.dropna(subset=["effective_date", "city"]).copy()
    df = df.drop_duplicates(subset=["effective_date", "city"], keep="last")

    # Enrich with geographic coordinates and official 13-city membership
    df["department"] = df["city"].map(
        lambda c: CITY_METADATA.get(str(c), {}).get("department", "Colombia")
    )
    df["lat"] = df["city"].map(lambda c: CITY_METADATA.get(str(c), {}).get("lat", np.nan))
    df["lon"] = df["city"].map(lambda c: CITY_METADATA.get(str(c), {}).get("lon", np.nan))
    df["is_top13_city"] = df["city"].map(
        lambda c: bool(CITY_METADATA.get(str(c), {}).get("is_top13_city", False))
    )
    df["spread_gas_minus_acpm_cop"] = df["gasolina_cop_gal"] - df["acpm_cop_gal"]

    # Sort chronologically and compute per-city Base=100 indices anchored to each city's first date
    df["city_order"] = df["city"].map(lambda c: CITY_METADATA.get(str(c), {}).get("order", 999))
    df = df.sort_values(["city_order", "city", "effective_date"]).reset_index(drop=True)

    base_gas_by_city = df.groupby("city")["gasolina_cop_gal"].transform("first")
    base_acpm_by_city = df.groupby("city")["acpm_cop_gal"].transform("first")
    df["gasolina_index_base100"] = (df["gasolina_cop_gal"] / base_gas_by_city) * base_value
    df["acpm_index_base100"] = (df["acpm_cop_gal"] / base_acpm_by_city) * base_value

    public_city = (
        df.sort_values(["effective_date", "city_order", "city"])[
            [
                "effective_date",
                "year_month",
                "city",
                "department",
                "lat",
                "lon",
                "is_top13_city",
                "gasolina_cop_gal",
                "acpm_cop_gal",
                "spread_gas_minus_acpm_cop",
                "gasolina_index_base100",
                "acpm_index_base100",
                "source_caption",
            ]
        ]
        .reset_index(drop=True)
    )

    idx_13 = compute_city_subset_average(
        public_city,
        cities=TOP_13_CITIES,
        group_id="13_cities_avg",
        base_value=base_value,
    )
    idx_all = compute_city_subset_average(
        public_city,
        cities=None,
        group_id="all_cities_avg",
        base_value=base_value,
    )
    public_indices = (
        pd.concat([idx_13, idx_all], ignore_index=True)
        .sort_values(["group_id", "effective_date"])
        .reset_index(drop=True)
    )

    public_dir = root / "data" / "public"
    public_dir.mkdir(parents=True, exist_ok=True)
    public_city.round(4).to_csv(public_dir / "fuel_prices_city.csv", index=False)
    public_indices.round(4).to_csv(public_dir / "fuel_price_indices.csv", index=False)

    return public_city, public_indices


def collect_and_build_creg_fuel(
    repo_root: Path,
    source_url: str = DEFAULT_CREG_FUEL_URL,
    from_html: Path | None = None,
    timeout_seconds: float = 30.0,
    user_agent: str = "ColombiaEVIndexResearchBot/0.1 (+https://github.com/danielgvb/depreciacion_evs)",
    base_value: float = 100.0,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Fetch (or read local HTML), parse, upsert raw CREG fuel prices, and build Gold CSVs."""
    root = Path(repo_root)
    if from_html is not None:
        html_text = Path(from_html).read_text(encoding="utf-8", errors="replace")
    else:
        html_text = fetch_creg_fuel_html(
            url=source_url,
            timeout_seconds=timeout_seconds,
            user_agent=user_agent,
        )

    parsed_city_df, _ = parse_creg_fuel_html(html_text, source_url=source_url)
    upsert_creg_fuel_raw(
        incoming_df=parsed_city_df,
        raw_csv_path=root / "data" / "raw" / "creg" / "fuel_prices_city.csv",
    )
    result = build_creg_fuel_outputs(repo_root=root, base_value=base_value)
    assert result is not None
    return result

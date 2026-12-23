"""Official Colombia RUNT 2.0 EV & HEV registration sync via `datos.gov.co` (Socrata API).

Dataset: `ntxy-q9ix` — *VEHÍCULOS ELÉCTRICOS E HÍBRIDOS MATRICULADOS EN COLOMBIA - RUNT 2.0*
Published by Ministerio de Transporte / RUNT on Colombia's Open Data portal (`datos.gov.co`).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import pandas as pd

from ev_index.ingest.mercadolibre_api import build_ssl_context

logger = logging.getLogger(__name__)

DEFAULT_RUNT_DATASET_ID = "ntxy-q9ix"
DEFAULT_RUNT_API_URL = f"https://www.datos.gov.co/resource/{DEFAULT_RUNT_DATASET_ID}.json"
PASSENGER_CLASSES = ("AUTOMOVIL", "CAMIONETA", "CAMPERO")

REQUIRED_RUNT_COLUMNS = [
    "registration_year",
    "powertrain_group",
    "vehicle_class",
    "fuel_raw",
    "units_registered",
    "fetched_at_utc",
    "source_url",
]


def _classify_runt_fuel(fuel_raw: str) -> str | None:
    norm = str(fuel_raw or "").upper().strip()
    if "ELECTR" in norm and "GAS" not in norm and "DIES" not in norm:
        return "BEV"
    if any(tok in norm for tok in ("GASO ELEC", "DIES ELEC", "GAS ELEC", "HIBRID", "HYBRID")):
        return "HEV_PHEV"
    return None


def parse_runt_socrata_rows(
    rows: list[dict[str, Any]],
    source_url: str = DEFAULT_RUNT_API_URL,
    fetched_at_utc: str | None = None,
) -> pd.DataFrame:
    """Normalize Socrata SoQL aggregation rows into the canonical annual RUNT table."""
    ts = fetched_at_utc or datetime.now(timezone.utc).isoformat()
    records: list[dict[str, Any]] = []

    for row in rows:
        yr_raw = row.get("a_o_registro") or row.get("ano_registro") or row.get("registration_year")
        fuel_raw = str(row.get("combustible") or "").strip()
        v_class = str(row.get("clase") or "").upper().strip()
        units_raw = row.get("units_registered") or row.get("total") or row.get("cantidad")

        if yr_raw is None or units_raw is None:
            continue
        try:
            reg_year = int(float(str(yr_raw).strip()))
            units = int(float(str(units_raw).strip()))
        except ValueError:
            continue

        if reg_year < 2010 or reg_year > 2035 or units <= 0:
            continue
        if v_class not in PASSENGER_CLASSES:
            continue

        pt_group = _classify_runt_fuel(fuel_raw)
        if pt_group is None:
            continue

        records.append(
            {
                "registration_year": reg_year,
                "powertrain_group": pt_group,
                "vehicle_class": v_class,
                "fuel_raw": fuel_raw,
                "units_registered": units,
                "fetched_at_utc": ts,
                "source_url": source_url,
            }
        )

    if not records:
        raise ValueError("No valid passenger EV/HEV registration rows parsed from RUNT payload.")

    df = pd.DataFrame(records)
    df = (
        df.groupby(
            ["registration_year", "powertrain_group", "vehicle_class", "fuel_raw"],
            as_index=False,
        )
        .agg(
            units_registered=("units_registered", "sum"),
            fetched_at_utc=("fetched_at_utc", "last"),
            source_url=("source_url", "last"),
        )
        .sort_values(["registration_year", "powertrain_group", "units_registered"], ascending=[True, True, False])
        .reset_index(drop=True)
    )
    return df[REQUIRED_RUNT_COLUMNS]


def fetch_runt_ev_registrations(
    api_url: str = DEFAULT_RUNT_API_URL,
    timeout_seconds: float = 30.0,
    user_agent: str = "ColombiaEVIndexResearchBot/0.1 (+https://github.com/danielgvb/depreciacion_evs)",
) -> pd.DataFrame:
    """Query Colombia's `datos.gov.co` RUNT 2.0 API for passenger EV & HEV registrations."""
    classes_sql = ",".join(f"'{c}'" for c in PASSENGER_CLASSES)
    params = {
        "$select": "a_o_registro,combustible,clase,sum(cantidad) as units_registered",
        "$where": f"clase in ({classes_sql})",
        "$group": "a_o_registro,combustible,clase",
        "$order": "a_o_registro ASC, units_registered DESC",
        "$limit": 5000,
    }
    headers = {"Accept": "application/json", "User-Agent": user_agent}
    with httpx.Client(
        timeout=timeout_seconds,
        follow_redirects=True,
        headers=headers,
        verify=build_ssl_context(),
    ) as client:
        resp = client.get(api_url, params=params)
        resp.raise_for_status()
        payload = resp.json()

    if not isinstance(payload, list):
        raise ValueError(f"Unexpected RUNT API payload type: {type(payload).__name__}")

    df = parse_runt_socrata_rows(payload, source_url=api_url)
    logger.info(
        "Fetched %d aggregated RUNT 2.0 rows (%d total passenger EV/HEV registrations, %d-%d).",
        len(df),
        int(df["units_registered"].sum()),
        int(df["registration_year"].min()),
        int(df["registration_year"].max()),
    )
    return df


def load_runt_registrations(csv_path: Path) -> pd.DataFrame | None:
    """Load the persisted canonical RUNT annual CSV if present."""
    path = Path(csv_path)
    if not path.is_file():
        return None
    df = pd.read_csv(path)
    missing = [c for c in REQUIRED_RUNT_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"RUNT registrations CSV missing required columns: {missing}")
    df["registration_year"] = pd.to_numeric(df["registration_year"], errors="raise").astype(int)
    df["units_registered"] = pd.to_numeric(df["units_registered"], errors="raise").astype(int)
    return df


def build_runt_fleet_summary(runt_df: pd.DataFrame) -> pd.DataFrame:
    """Build the Gold public annual & cumulative RUNT 2.0 EV/HEV fleet summary table."""
    annual = (
        runt_df.groupby(["registration_year", "powertrain_group"], as_index=False)["units_registered"]
        .sum()
        .sort_values(["registration_year", "powertrain_group"])
        .reset_index(drop=True)
    )
    yr_totals = annual.groupby("registration_year")["units_registered"].transform("sum")
    annual["annual_share"] = (annual["units_registered"] / yr_totals.clip(lower=1)).round(6)
    annual["cumulative_fleet_units"] = annual.groupby("powertrain_group")["units_registered"].cumsum()
    cum_totals = annual.groupby("registration_year")["cumulative_fleet_units"].transform("sum")
    annual["cumulative_fleet_share"] = (
        annual["cumulative_fleet_units"] / cum_totals.clip(lower=1)
    ).round(6)
    return annual


def compute_runt_macro_shares(
    runt_df: pd.DataFrame | None,
    trailing_years: int = 2,
) -> dict[str, float] | None:
    """Compute official trailing `BEV` vs `HEV_PHEV` passenger registration shares from RUNT 2.0."""
    if runt_df is None or runt_df.empty:
        return None

    years_sorted = sorted(runt_df["registration_year"].unique().tolist())
    active_years = set(years_sorted[-max(1, int(trailing_years)) :])
    sub = runt_df[runt_df["registration_year"].isin(active_years)]
    totals = sub.groupby("powertrain_group")["units_registered"].sum()

    bev_u = float(totals.get("BEV", 0.0))
    hev_u = float(totals.get("HEV_PHEV", 0.0))
    grand = bev_u + hev_u
    if grand <= 0 or bev_u <= 0 or hev_u <= 0:
        return None

    return {
        "BEV": bev_u / grand,
        "HEV_PHEV": hev_u / grand,
    }


def sync_runt_open_data(
    repo_root: Path,
    api_url: str = DEFAULT_RUNT_API_URL,
    timeout_seconds: float = 30.0,
    user_agent: str = "ColombiaEVIndexResearchBot/0.1 (+https://github.com/danielgvb/depreciacion_evs)",
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Fetch RUNT 2.0 EV/HEV registrations and write raw + Gold public summary CSVs."""
    root = Path(repo_root)
    runt_df = fetch_runt_ev_registrations(
        api_url=api_url,
        timeout_seconds=timeout_seconds,
        user_agent=user_agent,
    )
    raw_path = root / "data" / "raw" / "runt" / "runt_ev_registrations_annual.csv"
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    runt_df.to_csv(raw_path, index=False)

    summary_df = build_runt_fleet_summary(runt_df)
    pub_path = root / "data" / "public" / "runt_ev_fleet_summary.csv"
    pub_path.parent.mkdir(parents=True, exist_ok=True)
    summary_df.to_csv(pub_path, index=False)
    return runt_df, summary_df

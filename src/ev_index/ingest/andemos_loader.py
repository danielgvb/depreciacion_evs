"""Monthly ANDEMOS / FENALCO-ANDI (RUNT) registration loader and PDF/CSV importer."""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from ev_index.models import VehicleCatalog

REQUIRED_ANDEMOS_COLUMNS = [
    "year_month",
    "brand",
    "model",
    "powertrain",
    "units_registered",
    "source_name",
    "source_status",
    "source_url",
    "notes",
]

_YM_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def load_andemos_registrations(csv_path: Path) -> pd.DataFrame:
    """Load and validate the canonical monthly ANDEMOS registration dataset."""
    if not Path(csv_path).exists():
        raise FileNotFoundError(f"ANDEMOS registrations table not found at {csv_path}")

    df = pd.read_csv(csv_path, dtype={"year_month": str, "brand": str, "model": str})
    missing = [col for col in REQUIRED_ANDEMOS_COLUMNS if col not in df.columns]
    if missing:
        raise ValueError(f"ANDEMOS CSV missing required columns: {missing}")

    invalid_ym = df["year_month"].apply(lambda x: not bool(_YM_RE.match(str(x).strip())))
    if invalid_ym.any():
        bad_vals = df.loc[invalid_ym, "year_month"].unique().tolist()
        raise ValueError(f"Invalid year_month values (expected YYYY-MM): {bad_vals}")

    df["units_registered"] = pd.to_numeric(df["units_registered"], errors="raise")
    if (df["units_registered"] < 0).any():
        raise ValueError("units_registered cannot be negative.")

    df["powertrain"] = df["powertrain"].str.upper().str.strip()
    invalid_pt = ~df["powertrain"].isin(["BEV", "PHEV", "HEV"])
    if invalid_pt.any():
        bad_pt = df.loc[invalid_pt, "powertrain"].unique().tolist()
        raise ValueError(f"Invalid powertrain codes in ANDEMOS CSV: {bad_pt}")

    return df


def upsert_andemos_csv(
    incoming_csv: Path,
    canonical_csv: Path,
    catalog: VehicleCatalog | None = None,
    source_name: str = "ANDEMOS Interactive Report Export",
    source_url: str = "https://www.andemos.org/",
) -> pd.DataFrame:
    """Validate an incoming monthly registration CSV and upsert into `registrations_monthly.csv`."""
    incoming = pd.read_csv(incoming_csv)
    col_map = {c.lower().strip(): c for c in incoming.columns}

    # Allow common Spanish column aliases from ANDEMOS / FENALCO exports
    alias_pairs = {
        "year_month": ["year_month", "periodo", "mes", "fecha"],
        "brand": ["brand", "marca"],
        "model": ["model", "linea", "línea", "modelo"],
        "powertrain": ["powertrain", "tecnologia", "tecnología", "segmento_energia"],
        "units_registered": ["units_registered", "matriculas", "matrículas", "unidades", "cantidad"],
    }
    normalized: dict[str, pd.Series] = {}
    for target_col, candidates in alias_pairs.items():
        matched_src = next((col_map[cand] for cand in candidates if cand in col_map), None)
        if matched_src is None:
            raise ValueError(
                f"Incoming CSV missing '{target_col}' (accepted aliases: {candidates})."
            )
        normalized[target_col] = incoming[matched_src]

    out = pd.DataFrame(normalized)
    out["year_month"] = out["year_month"].astype(str).str.strip()
    out["brand"] = out["brand"].astype(str).str.strip()
    out["model"] = out["model"].astype(str).str.strip()
    out["powertrain"] = (
        out["powertrain"]
        .astype(str)
        .str.upper()
        .str.strip()
        .replace({"ELECTRICO": "BEV", "ELÉCTRICO": "BEV", "HIBRIDO": "HEV", "HÍBRIDO": "HEV"})
    )
    out["units_registered"] = pd.to_numeric(out["units_registered"], errors="raise").astype(int)
    out["source_name"] = incoming.get("source_name", source_name)
    out["source_status"] = incoming.get("source_status", "official_verified")
    out["source_url"] = incoming.get("source_url", source_url)
    out["notes"] = incoming.get("notes", "Imported via ev-index ingest-andemos")

    if catalog is not None:
        alias_lookup = {
            alias.lower(): canon
            for canon, aliases in catalog.brands_aliases.items()
            for alias in [canon, *aliases]
        }
        out["brand"] = out["brand"].apply(lambda b: alias_lookup.get(b.lower(), b))

    existing = (
        load_andemos_registrations(canonical_csv)
        if canonical_csv.exists()
        else pd.DataFrame(columns=REQUIRED_ANDEMOS_COLUMNS)
    )
    combined = pd.concat([existing, out[REQUIRED_ANDEMOS_COLUMNS]], ignore_index=True)
    combined = (
        combined.drop_duplicates(
            subset=["year_month", "brand", "model", "powertrain"], keep="last"
        )
        .sort_values(["year_month", "units_registered"], ascending=[True, False])
        .reset_index(drop=True)
    )
    canonical_csv.parent.mkdir(parents=True, exist_ok=True)
    combined.to_csv(canonical_csv, index=False)
    return load_andemos_registrations(canonical_csv)


def extract_bulletin_pdf_tables(pdf_path: Path) -> pd.DataFrame:
    """Extract raw candidate tables from a FENALCO-ANDI / ANDEMOS monthly PDF bulletin."""
    import pdfplumber

    extracted_rows: list[dict[str, str | int]] = []
    with pdfplumber.open(pdf_path) as pdf:
        for page_num, page in enumerate(pdf.pages, start=1):
            for table in page.extract_tables() or []:
                for row in table:
                    cleaned = [str(cell).strip() if cell is not None else "" for cell in row]
                    if sum(bool(c) for c in cleaned) >= 2:
                        extracted_rows.append(
                            {"page": page_num, "raw_cells": " | ".join(c for c in cleaned if c)}
                        )
    return pd.DataFrame(extracted_rows)

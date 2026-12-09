"""Bronze snapshot Parquet persistence and deterministic synthetic seed generator."""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from ev_index.models import RawListingRecord, VehicleCatalog

_SEED_BASE_PRICES_NEW_COP: dict[tuple[str, str], float] = {
    ("Toyota", "Corolla Cross"): 146_000_000.0,
    ("Mazda", "CX-30"): 124_000_000.0,
    ("BYD", "Yuan Up"): 118_000_000.0,
    ("BYD", "Seagull"): 86_900_000.0,
    ("Suzuki", "Swift"): 79_500_000.0,
    ("Suzuki", "Fronx"): 99_900_000.0,
    ("Toyota", "Yaris Cross"): 132_000_000.0,
    ("BYD", "Song Plus DM-i"): 189_900_000.0,
    ("Kia", "EV5"): 194_900_000.0,
    ("BYD", "Yuan Plus"): 164_900_000.0,
    ("Mazda", "Mazda 3"): 126_500_000.0,
    ("Kia", "Niro"): 156_000_000.0,
    ("Volvo", "EX30"): 189_900_000.0,
    ("Nissan", "X-Trail e-POWER"): 198_000_000.0,
    ("Renault", "Arkana E-Tech"): 134_900_000.0,
    ("Ford", "Escape Hybrid"): 176_000_000.0,
    ("Toyota", "Corolla"): 128_000_000.0,
    ("Renault", "Kwid E-Tech"): 76_900_000.0,
    ("Volvo", "XC60 Recharge"): 295_000_000.0,
    ("Hyundai", "Kona Hybrid"): 148_000_000.0,
}

_COLOMBIAN_LOCATIONS: list[tuple[str, str]] = [
    ("Bogotá D.C.", "Bogotá D.C."),
    ("Medellín", "Antioquia"),
    ("Envigado", "Antioquia"),
    ("Cali", "Valle del Cauca"),
    ("Chía", "Cundinamarca"),
    ("Barranquilla", "Atlántico"),
    ("Bucaramanga", "Santander"),
    ("Pereira", "Risaralda"),
]


def write_weekly_snapshot(
    records: list[RawListingRecord],
    raw_root: Path,
    iso_week: str,
) -> Path:
    """Persist a deduplicated list of `RawListingRecord` rows to a partitioned Parquet file."""
    part_dir = Path(raw_root) / f"snapshot_week={iso_week}"
    part_dir.mkdir(parents=True, exist_ok=True)
    out_path = part_dir / "listings.parquet"

    rows = [rec.model_dump() for rec in records]
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.drop_duplicates(subset=["item_id"], keep="last").sort_values("item_id")
    df.to_parquet(out_path, index=False)
    return out_path


def read_all_snapshots(
    raw_root: Path,
    exclude_synthetic_if_live_present: bool = True,
) -> pd.DataFrame:
    """Read all weekly Parquet snapshots under `raw_root` into a single DataFrame."""
    root = Path(raw_root)
    files = sorted(root.glob("snapshot_week=*/listings.parquet"))
    if not files:
        raise FileNotFoundError(f"No weekly Parquet snapshots found under {root}")

    frames = [pd.read_parquet(f) for f in files]
    df = pd.concat(frames, ignore_index=True)

    if exclude_synthetic_if_live_present and "source_adapter" in df.columns:
        has_live = (df["source_adapter"] != "synthetic_seed").any()
        if has_live:
            df = df[df["source_adapter"] != "synthetic_seed"].reset_index(drop=True)

    return df


def generate_seed_snapshots(
    raw_root: Path,
    catalog: VehicleCatalog,
    n_weeks: int = 10,
    start_year: int = 2026,
    start_week: int = 40,
    seed: int = 20261209,
) -> list[Path]:
    """Generate a realistic 10-week synthetic demonstration panel for replication & testing."""
    rng = np.random.default_rng(seed)
    cat_lookup = {(m.brand, m.model): m for m in catalog.models}
    written_paths: list[Path] = []

    # Weekly pure inflation drift by powertrain (BEV slight deflation, HEV slight appreciation)
    weekly_drift = {"BEV": -0.0018, "PHEV": 0.0006, "HEV": 0.0021}
    # Age retention factors relative to current 0-km price at reference mileage
    age_retention = {0: 1.00, 1: 0.885, 2: 0.810, 3: 0.742, 4: 0.680, 5: 0.618}

    base_monday = date.fromisocalendar(start_year, start_week, 1)
    next_id_counter = 900_100_000
    active_pool: list[dict[str, object]] = []

    for w_idx in range(n_weeks):
        obs_date = base_monday + timedelta(weeks=w_idx)
        iso_cal = obs_date.isocalendar()
        iso_week = f"{iso_cal.year}-W{iso_cal.week:02d}"
        scrape_ts = datetime(
            obs_date.year, obs_date.month, obs_date.day, 12, 0, tzinfo=timezone.utc
        ).isoformat()

        # Keep ~72% of prior week's listings to model realistic inventory persistence
        if active_pool:
            keep_mask = rng.random(len(active_pool)) < 0.72
            active_pool = [item for item, keep in zip(active_pool, keep_mask) if keep]

        records: list[RawListingRecord] = []

        # Re-emit surviving listings (occasionally with small price revisions)
        for item in active_pool:
            rev_mult = 1.0 if rng.random() < 0.82 else float(rng.normal(0.994, 0.005))
            item["price_cop"] = round(float(item["price_cop"]) * rev_mult, -4)
            records.append(
                RawListingRecord(
                    **(item | {"scrape_ts": scrape_ts, "iso_week": iso_week})  # type: ignore[arg-type]
                )
            )

        # Spawn fresh weekly listings across models and age cohorts
        for (brand, model_name), base_new_price in _SEED_BASE_PRICES_NEW_COP.items():
            entry = cat_lookup.get((brand, model_name))
            if entry is None:
                continue

            pt = entry.powertrain
            cum_macro = (1.0 + weekly_drift[pt] + float(rng.normal(0.0, 0.0012))) ** w_idx
            ages_available = [0, 1, 2] if model_name in ("Yuan Up", "EV5", "EX30", "Seagull") else [0, 1, 2, 3, 4, 5]

            for age in ages_available:
                target_new_entries = 3 if (w_idx > 0 and age > 0) else (6 if age == 0 else 4)
                for _ in range(target_new_entries):
                    next_id_counter += 1
                    item_id = f"MCO{next_id_counter}"
                    is_new = age == 0
                    model_year = obs_date.year - age

                    if is_new:
                        km = 0.0
                        km_adj = 1.0
                    else:
                        ref_km = 12_000.0 * age
                        km = max(1_200.0, round(float(rng.normal(ref_km, 4_200.0 * np.sqrt(age))), -2))
                        km_adj = float(np.exp(-0.0034 * ((km - ref_km) / 1_000.0)))

                    idiosyncratic = float(np.exp(rng.normal(0.0, 0.028)))
                    raw_price = round(
                        base_new_price * cum_macro * age_retention[age] * km_adj * idiosyncratic,
                        -5,
                    )

                    city, dept = _COLOMBIAN_LOCATIONS[int(rng.integers(0, len(_COLOMBIAN_LOCATIONS)))]
                    fuel_str = "Eléctrico" if pt == "BEV" else "Híbrido"
                    suffix = (
                        "EV Eléctrico"
                        if pt == "BEV"
                        else ("PHEV Híbrido Enchufable" if pt == "PHEV" else "HEV Híbrido")
                    )
                    title = f"{brand} {model_name} {suffix} {model_year}"
                    perm_hash = hashlib.sha256(item_id.encode("utf-8")).hexdigest()[:16]

                    item_dict: dict[str, object] = {
                        "item_id": item_id,
                        "scrape_ts": scrape_ts,
                        "iso_week": iso_week,
                        "source_adapter": "synthetic_seed",
                        "title": title,
                        "price_cop": float(raw_price),
                        "currency_id": "COP",
                        "brand_raw": brand,
                        "model_raw": model_name,
                        "trim_raw": suffix,
                        "fuel_raw": fuel_str,
                        "model_year": int(model_year),
                        "kilometers": float(km),
                        "condition_raw": "Nuevo" if is_new else "Usado",
                        "seller_type": "dealer" if (is_new or rng.random() < 0.55) else "private",
                        "department": dept,
                        "city": city,
                        "permalink_hash": perm_hash,
                    }
                    active_pool.append(item_dict)
                    records.append(RawListingRecord(**item_dict))  # type: ignore[arg-type]

        # Inject 2 deterministic marketplace anomalies per week to exercise Bronze->Silver filters
        next_id_counter += 1
        records.append(
            RawListingRecord(
                item_id=f"MCO{next_id_counter}",
                scrape_ts=scrape_ts,
                iso_week=iso_week,
                source_adapter="synthetic_seed",
                title=f"Toyota Corolla Cross HEV Híbrido {obs_date.year - 1} Unico Dueño",
                price_cop=134_500.0,  # Truncated thousands (should rescale to 134,500,000 COP)
                currency_id="COP",
                brand_raw="Toyota",
                model_raw="Corolla Cross",
                trim_raw="XEI HEV",
                fuel_raw="Híbrido",
                model_year=obs_date.year - 1,
                kilometers=11_800.0,
                condition_raw="Usado",
                seller_type="private",
                department="Antioquia",
                city="Medellín",
                permalink_hash=hashlib.sha256(f"trunc-{w_idx}".encode()).hexdigest()[:16],
            )
        )
        next_id_counter += 1
        records.append(
            RawListingRecord(
                item_id=f"MCO{next_id_counter}",
                scrape_ts=scrape_ts,
                iso_week=iso_week,
                source_adapter="synthetic_seed",
                title=f"BYD Yuan Plus EV {obs_date.year - 1} Siniestro salvamento para repuestos",
                price_cop=48_000_000.0,  # Salvage wreck (should be excluded by keyword filter)
                currency_id="COP",
                brand_raw="BYD",
                model_raw="Yuan Plus",
                trim_raw="EV",
                fuel_raw="Eléctrico",
                model_year=obs_date.year - 1,
                kilometers=19_000.0,
                condition_raw="Usado",
                seller_type="private",
                department="Bogotá D.C.",
                city="Bogotá D.C.",
                permalink_hash=hashlib.sha256(f"salvage-{w_idx}".encode()).hexdigest()[:16],
            )
        )

        written_paths.append(write_weekly_snapshot(records, raw_root=raw_root, iso_week=iso_week))

    return written_paths

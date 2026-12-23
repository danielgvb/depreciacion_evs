"""Core configuration and data schemas for the Colombia EV & HEV Price Index."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

PowertrainType = Literal["BEV", "PHEV", "HEV"]
ConditionType = Literal["NEW", "USED"]


class AgeBracketSpec(BaseModel):
    label: str
    min_age: int
    max_age: int
    reference_km: float


class CatalogModelEntry(BaseModel):
    brand: str
    model: str
    powertrain: PowertrainType
    hybrid_subtype: Literal["FULL_HEV", "MHEV", "PHEV"] | None = None
    segment: str = "SUV"
    match_patterns: list[str]
    exclude_patterns: list[str] = Field(default_factory=list)
    requires_electrified_signal: bool = False
    min_price_cop: float
    max_price_cop: float


class VehicleCatalog(BaseModel):
    version: str
    market: str = "CO"
    brands_aliases: dict[str, list[str]]
    models: list[CatalogModelEntry]

    @classmethod
    def from_yaml(cls, path: Path) -> VehicleCatalog:
        with Path(path).open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
        return cls.model_validate(data)


class RawListingRecord(BaseModel):
    """PII-stripped Bronze schema for a weekly MercadoLibre / TuCarro listing."""

    item_id: str
    scrape_ts: str
    iso_week: str
    source_adapter: Literal["meli_api", "tucarro_web", "vendetunave_web", "synthetic_seed"]
    title: str
    price_cop: float
    currency_id: str = "COP"
    brand_raw: str | None = None
    model_raw: str | None = None
    trim_raw: str | None = None
    fuel_raw: str | None = None
    model_year: int | None = None
    kilometers: float | None = None
    condition_raw: str | None = None
    seller_type: Literal["dealer", "private", "unknown"] = "unknown"
    department: str | None = None
    city: str | None = None
    permalink_hash: str


def load_yaml_config(path: Path) -> dict[str, Any]:
    """Load a YAML configuration file safely using UTF-8."""
    with Path(path).open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"Expected mapping at root of {path}")
    return data

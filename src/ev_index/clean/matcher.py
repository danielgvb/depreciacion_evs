"""Deterministic entity resolution mapping raw listings to canonical Colombian EV/HEV lines."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ev_index.clean.normalize import strip_accents_lower
from ev_index.models import CatalogModelEntry, VehicleCatalog

_ELECTRIFIED_SIGNALS_RE = re.compile(
    r"\b(hibrid[oa]?|hybrid|hev|mhev|phev|bev|ev|electric[oa]?|enchufable|"
    r"e[-\s]*power|e[-\s]*tech|dm[-\s]*i|recharge|mild\s*hybrid)\b"
)
_PURE_COMBUSTION_EXCLUSION_RE = re.compile(
    r"\b(100%\s*gasolina|solo\s*gasolina|diesel|turbodiesel)\b"
)


@dataclass(frozen=True)
class MatchedVehicle:
    brand: str
    model: str
    powertrain: str
    hybrid_subtype: str | None
    segment: str
    min_price_cop: float
    max_price_cop: float


class CanonicalVehicleMatcher:
    """Resolve raw `(brand_raw, model_raw, trim_raw, title, fuel_raw)` to catalog entries."""

    def __init__(self, catalog: VehicleCatalog) -> None:
        self.catalog = catalog
        self._brand_patterns: list[tuple[str, list[re.Pattern[str]]]] = []
        for canon_brand, aliases in catalog.brands_aliases.items():
            all_terms = sorted({strip_accents_lower(t) for t in [canon_brand, *aliases]}, key=len, reverse=True)
            pats = [re.compile(rf"\b{re.escape(term)}\b") for term in all_terms if term]
            self._brand_patterns.append((canon_brand, pats))

        self._models_by_brand: dict[str, list[tuple[CatalogModelEntry, list[re.Pattern[str]], list[re.Pattern[str]]]]] = {}
        for entry in catalog.models:
            inc = [re.compile(p, re.IGNORECASE) for p in entry.match_patterns]
            exc = [re.compile(p, re.IGNORECASE) for p in entry.exclude_patterns]
            self._models_by_brand.setdefault(entry.brand, []).append((entry, inc, exc))

    def _resolve_brand(self, brand_raw: str | None, combined_text: str) -> str | None:
        norm_brand = strip_accents_lower(brand_raw)
        if norm_brand:
            for canon_brand, pats in self._brand_patterns:
                if any(p.search(norm_brand) for p in pats):
                    return canon_brand
        for canon_brand, pats in self._brand_patterns:
            if any(p.search(combined_text) for p in pats):
                return canon_brand
        return None

    def match(
        self,
        brand_raw: str | None,
        model_raw: str | None,
        trim_raw: str | None,
        title: str | None,
        fuel_raw: str | None,
    ) -> MatchedVehicle | None:
        model_trim_title = strip_accents_lower(
            " ".join(part for part in [model_raw, trim_raw, title] if part)
        )
        full_signal_text = strip_accents_lower(
            " ".join(part for part in [fuel_raw, model_raw, trim_raw, title] if part)
        )
        if not model_trim_title:
            return None

        canon_brand = self._resolve_brand(brand_raw, model_trim_title)
        if canon_brand is None:
            return None

        has_electrified_signal = bool(_ELECTRIFIED_SIGNALS_RE.search(full_signal_text))
        has_pure_gas_exclusion = bool(_PURE_COMBUSTION_EXCLUSION_RE.search(full_signal_text))
        fuel_norm = strip_accents_lower(fuel_raw)
        explicit_gas_only_attr = fuel_norm in ("gasolina", "diesel") and not bool(
            _ELECTRIFIED_SIGNALS_RE.search(model_trim_title)
        )

        for entry, inc_pats, exc_pats in self._models_by_brand.get(canon_brand, []):
            if any(p.search(model_trim_title) for p in exc_pats):
                continue
            if not any(p.search(model_trim_title) for p in inc_pats):
                continue

            if entry.requires_electrified_signal:
                if has_pure_gas_exclusion or explicit_gas_only_attr or not has_electrified_signal:
                    continue

            return MatchedVehicle(
                brand=entry.brand,
                model=entry.model,
                powertrain=entry.powertrain,
                hybrid_subtype=entry.hybrid_subtype,
                segment=entry.segment,
                min_price_cop=entry.min_price_cop,
                max_price_cop=entry.max_price_cop,
            )

        return None

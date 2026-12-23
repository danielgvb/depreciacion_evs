"""Price scaling, text normalization, and constant-age stratum assignment."""

from __future__ import annotations

import unicodedata
from typing import Any


def strip_accents_lower(text: str | None) -> str:
    """Normalize Spanish text to lowercase ASCII without diacritics."""
    if not text:
        return ""
    norm = unicodedata.normalize("NFKD", str(text))
    no_accents = "".join(ch for ch in norm if not unicodedata.combining(ch))
    return no_accents.lower().strip()


def normalize_cop_price(
    price_cop: float | int | None,
    currency_id: str | None,
    rescale_truncated_thousands: bool = True,
) -> tuple[float | None, bool, str | None]:
    """Validate and rescale Colombian Peso vehicle asking prices.

    Returns `(normalized_price_cop, was_rescaled, error_reason)`.
    """
    curr = (currency_id or "COP").upper().strip()
    if curr != "COP":
        return None, False, "non_cop_currency"
    if price_cop is None or price_cop <= 0:
        return None, False, "non_positive_price"

    val = float(price_cop)
    was_rescaled = False
    if rescale_truncated_thousands and 32_000.0 <= val <= 950_000.0:
        val *= 1_000.0
        was_rescaled = True

    return val, was_rescaled, None


def classify_condition_and_age_stratum(
    iso_week: str,
    model_year: int | float | None,
    kilometers: float | int | None,
    condition_raw: str | None,
    index_params: dict[str, Any],
) -> tuple[str | None, int | None, str | None, float | None]:
    """Assign `(condition, vehicle_age, age_stratum, reference_km)` for CPI stratification."""
    if model_year is None or int(model_year) < 2010:
        return None, None, None, None

    obs_year = int(str(iso_week)[:4])
    raw_age = obs_year - int(model_year)
    if raw_age < -1 or raw_age > 15:
        return None, None, None, None

    strat_cfg = index_params["stratification"]
    new_max_km = float(strat_cfg.get("new_max_km", 500))
    cond_norm = strip_accents_lower(condition_raw)

    km_val = float(kilometers) if kilometers is not None else None
    is_new_by_km = km_val is not None and km_val <= new_max_km and raw_age <= 1
    is_new_by_flag = cond_norm in ("new", "nuevo") and (km_val is None or km_val <= new_max_km) and raw_age <= 1

    if is_new_by_km or is_new_by_flag:
        return "NEW", 0, "new_0km", 0.0

    # Used vehicles require valid, plausible kilometer readings for constant-quality normalization
    max_used_km = float(
        index_params.get("outlier_filtering", {}).get("global_max_used_km", 350_000.0)
    )
    if km_val is None or km_val < 0 or km_val > max_used_km:
        return None, None, None, None

    effective_age = max(1, raw_age)
    for bracket in strat_cfg["used_age_brackets"]:
        b_min = max(1, int(bracket["min_age"]))
        b_max = int(bracket["max_age"])
        if b_min <= effective_age <= b_max:
            return "USED", effective_age, str(bracket["label"]), float(bracket["reference_km"])

    return None, None, None, None

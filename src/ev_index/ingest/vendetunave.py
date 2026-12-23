"""Polite public collector for VendeTuNave Colombia (`vendetunave.co`).

VendeTuNave explicitly allows crawling in `robots.txt` (`User-agent: * / Allow: /`) and
embeds structured vehicle listing JSON inside `#__NEXT_DATA__` with persistent listing IDs,
brand, model, fuel type, model year, odometer kilometers, asking price in COP, condition,
and location. All PII (license plates, phone numbers, seller IDs) is stripped prior to
returning `RawListingRecord` rows.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import time
from datetime import datetime, timezone
from typing import Any

import httpx
from bs4 import BeautifulSoup

from ev_index.ingest.mercadolibre_api import (
    build_ssl_context,
    current_iso_week,
    parse_numeric,
    sanitize_title,
)
from ev_index.ingest.tucarro_web import BlockedByChallengeError
from ev_index.models import RawListingRecord

logger = logging.getLogger(__name__)

_CHALLENGE_MARKERS = (
    "cf-turnstile",
    "cf-challenge",
    "verify you are human",
    "verifica que eres humano",
    "just a moment...",
    "attention required! | cloudflare",
)


class VendeTuNaveClient:
    """Polite structured JSON (`#__NEXT_DATA__`) collector for `vendetunave.co`."""

    def __init__(self, scraper_cfg: dict[str, Any]) -> None:
        self.vtn_cfg = scraper_cfg["vendetunave"]

    @staticmethod
    def _detect_challenge(status_code: int, html: str) -> None:
        if status_code in (401, 403, 429):
            raise BlockedByChallengeError(
                f"VendeTuNave returned HTTP {status_code}. Stopping immediately per polite policy."
            )
        lowered = html[:15000].lower()
        for marker in _CHALLENGE_MARKERS:
            if marker in lowered:
                raise BlockedByChallengeError(
                    f"Detected verification challenge ('{marker}') on VendeTuNave. Stopping immediately."
                )

    @staticmethod
    def _clean_text(val: Any) -> str | None:
        if val is None:
            return None
        text = str(val).strip()
        return text if text else None

    @classmethod
    def parse_next_data_page(
        cls,
        html: str,
        fuel_hint: str,
        scrape_ts: str,
        iso_week: str,
    ) -> tuple[list[RawListingRecord], int]:
        """Parse a VendeTuNave listing page HTML into `(records, total_records)`."""
        soup = BeautifulSoup(html, "html.parser")
        next_script = soup.select_one("script#__NEXT_DATA__")
        if next_script is None or not next_script.string:
            return [], 0

        payload = json.loads(next_script.string)
        data = ((payload.get("props") or {}).get("pageProps") or {}).get("data") or {}
        total_records = int(data.get("total_records") or 0)
        vehicles = data.get("vehicles") or []

        deduped: dict[str, RawListingRecord] = {}
        for item in vehicles:
            raw_id = item.get("id")
            price_val = parse_numeric(item.get("precio"))
            raw_title = cls._clean_text(item.get("title"))
            if raw_id is None or not price_val or price_val <= 0 or not raw_title:
                continue

            item_id = f"VTN{int(raw_id)}"
            title = sanitize_title(raw_title)

            # Flag explicitly armored vehicles so Silver outlier filter audits and excludes them
            is_armored = str(item.get("blindado") or "0").strip() in ("1", "true", "True", "si", "sí")
            if is_armored and "blindado nivel" not in title.lower():
                title = f"{title} [blindado nivel]"

            brand_raw = cls._clean_text(item.get("marca"))
            model_raw = cls._clean_text(item.get("modelo"))
            fuel_raw = cls._clean_text(item.get("combustible")) or (
                "Eléctrico" if fuel_hint == "BEV" else "Híbrido"
            )

            year_num = parse_numeric(item.get("ano"))
            model_year = int(year_num) if year_num and 1995 <= year_num <= 2030 else None

            km_raw = item.get("kilometraje")
            km_num = parse_numeric(km_raw) if km_raw is not None else None

            cond_raw = cls._clean_text(item.get("condicion"))
            if cond_raw is None and km_num is not None and km_num == 0:
                cond_raw = "nuevo"

            plan = str(item.get("vehicle_plan") or "").strip().upper()
            confiable = str(item.get("confiable") or "0").strip() == "1"
            seller_type = "dealer" if (confiable or plan not in ("", "GRATIS", "NONE")) else "private"

            dept_raw = cls._clean_text(item.get("labelDep"))
            city_raw = cls._clean_text(item.get("labelCiudad"))
            department = dept_raw.title() if dept_raw else None
            city = city_raw.title() if city_raw else None

            canonical_url = f"https://www.vendetunave.co/vehiculo/{int(raw_id)}"
            permalink_hash = hashlib.sha256(canonical_url.encode("utf-8")).hexdigest()[:16]

            rec = RawListingRecord(
                item_id=item_id,
                scrape_ts=scrape_ts,
                iso_week=iso_week,
                source_adapter="vendetunave_web",
                title=title,
                price_cop=float(price_val),
                currency_id="COP",
                brand_raw=brand_raw,
                model_raw=model_raw,
                trim_raw=None,
                fuel_raw=fuel_raw,
                model_year=model_year,
                kilometers=km_num,
                condition_raw=cond_raw,
                seller_type=seller_type,  # type: ignore[arg-type]
                department=department,
                city=city,
                permalink_hash=permalink_hash,
            )
            deduped[rec.item_id] = rec

        return list(deduped.values()), total_records

    def collect_weekly_snapshot(self, iso_week: str | None = None) -> list[RawListingRecord]:
        """Paginate politely over VendeTuNave electric and hybrid vehicle shards."""
        now = datetime.now(timezone.utc)
        scrape_ts = now.isoformat()
        target_week = iso_week or current_iso_week(now)

        base_url = str(self.vtn_cfg["base_url"])
        items_per_page = int(self.vtn_cfg.get("items_per_page", 20))
        max_pages = int(self.vtn_cfg.get("max_pages_per_shard", 160))
        delay_s = float(self.vtn_cfg.get("request_delay_seconds", 0.35))
        timeout_s = float(self.vtn_cfg.get("timeout_seconds", 25.0))
        fuel_queries = list(self.vtn_cfg.get("fuel_queries") or [])

        headers = {
            "User-Agent": str(self.vtn_cfg["user_agent"]),
            "Accept-Language": "es-CO,es;q=0.9,en;q=0.8",
        }
        deduped: dict[str, RawListingRecord] = {}

        with httpx.Client(
            timeout=timeout_s,
            follow_redirects=True,
            headers=headers,
            verify=build_ssl_context(),
        ) as client:
            for shard in fuel_queries:
                label = str(shard["label"])
                combustible = str(shard["combustible"])
                total_pages = max_pages

                for page in range(1, max_pages + 1):
                    if page > total_pages:
                        break

                    resp: httpx.Response | None = None
                    for attempt in range(3):
                        try:
                            resp = client.get(
                                base_url,
                                params={"combustible": combustible, "page": page},
                            )
                            if resp.status_code >= 500 and attempt < 2:
                                time.sleep(1.5 * (attempt + 1))
                                continue
                            break
                        except httpx.TimeoutException:
                            if attempt < 2:
                                time.sleep(1.5 * (attempt + 1))
                                continue
                            raise

                    assert resp is not None
                    self._detect_challenge(resp.status_code, resp.text)
                    if resp.status_code == 404:
                        break
                    resp.raise_for_status()

                    page_records, total_records = self.parse_next_data_page(
                        resp.text,
                        fuel_hint=label,
                        scrape_ts=scrape_ts,
                        iso_week=target_week,
                    )
                    if page == 1 and total_records > 0:
                        computed_pages = math.ceil(total_records / max(1, items_per_page))
                        total_pages = min(max_pages, computed_pages)
                        logger.info(
                            "VendeTuNave shard '%s' (%s): %d listings across %d pages.",
                            label,
                            combustible,
                            total_records,
                            total_pages,
                        )

                    if not page_records:
                        break

                    before_count = len(deduped)
                    for rec in page_records:
                        deduped[rec.item_id] = rec
                    if len(deduped) == before_count and page > 1:
                        # Server repeated an identical page (past end of pagination)
                        break

                    if page < total_pages:
                        time.sleep(delay_s)

        logger.info("Collected %d unique listings from VendeTuNave.", len(deduped))
        return list(deduped.values())

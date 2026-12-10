"""Polite public category extractor for TuCarro / MercadoLibre Colombia (local fallback).

Note: TuCarro.com.co and MercadoLibre Colombia share the exact same backend inventory
(category `MCO1744`). This collector is intended for local residential runs when OAuth API
tokens are not configured. It strictly halts upon encountering HTTP 403/429 or any
anti-bot challenge without attempting any bypass.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any

import httpx
from bs4 import BeautifulSoup

from ev_index.ingest.mercadolibre_api import (
    build_ssl_context,
    canonicalize_item_id,
    current_iso_week,
    parse_numeric,
    sanitize_title,
)
from ev_index.models import RawListingRecord

logger = logging.getLogger(__name__)

_ITEM_ID_RE = re.compile(r"(MCO-?\d{6,14})", re.IGNORECASE)
_CHALLENGE_MARKERS = (
    "g-recaptcha",
    "hcaptcha",
    "cf-turnstile",
    "verify you are human",
    "verifica que eres humano",
    "account-verification",
)


class BlockedByChallengeError(RuntimeError):
    """Raised when the target web host returns an HTTP block or anti-bot gate."""


class TuCarroWebClient:
    """Polite HTML listing card parser for `carros.tucarro.com.co`."""

    def __init__(self, scraper_cfg: dict[str, Any]) -> None:
        self.web_cfg = scraper_cfg["web_fallback"]

    @staticmethod
    def _detect_challenge(status_code: int, html: str) -> None:
        if status_code in (401, 403, 429):
            raise BlockedByChallengeError(
                f"TuCarro returned HTTP {status_code}. Stopping immediately per anti-bot policy. "
                "Use MercadoLibre OAuth API credentials instead."
            )
        lowered = html[:15000].lower()
        for marker in _CHALLENGE_MARKERS:
            if marker in lowered:
                raise BlockedByChallengeError(
                    f"Detected verification challenge ('{marker}'). Stopping immediately."
                )

    @staticmethod
    def parse_listing_cards(
        html: str,
        fuel_hint: str,
        scrape_ts: str,
        iso_week: str,
    ) -> list[RawListingRecord]:
        """Extract vehicle listing cards from TuCarro / MercadoLibre search HTML."""
        soup = BeautifulSoup(html, "html.parser")
        cards = (
            soup.select("li.ui-search-layout__item")
            or soup.select("div.poly-card")
            or soup.select("div.ui-search-result__wrapper")
        )
        deduped_records: dict[str, RawListingRecord] = {}

        for card in cards:
            link_el = card.select_one("a[href]")
            title_el = card.select_one(
                "h2.poly-box, h2.ui-search-item__title, a.poly-component__title"
            ) or link_el
            price_el = card.select_one(
                "span.andes-money-amount__fraction, span.price-tag-fraction"
            )
            if not link_el or not title_el or not price_el:
                continue

            href = str(link_el.get("href") or "")
            id_match = _ITEM_ID_RE.search(href)
            raw_id = (
                id_match.group(1)
                if id_match
                else hashlib.sha256(href.encode("utf-8")).hexdigest()[:12]
            )

            price_val = parse_numeric(price_el.get_text(" ", strip=True))
            if not price_val:
                continue

            attr_els = card.select(
                "li.ui-search-card-attributes__attribute, ul.poly-attributes_list li, "
                "ul.poly-attributes-list li"
            )
            model_year: int | None = None
            kilometers: float | None = None
            for attr_el in attr_els:
                txt = attr_el.get_text(" ", strip=True).lower()
                num = parse_numeric(txt)
                if num is None:
                    continue
                if "km" in txt:
                    kilometers = num
                elif 1995 <= num <= 2030 and model_year is None:
                    model_year = int(num)

            loc_el = card.select_one(
                "span.ui-search-item__group__element.ui-search-item__location, "
                "span.poly-component__location"
            )
            loc_text = loc_el.get_text(" ", strip=True) if loc_el else None
            city: str | None = None
            dept: str | None = None
            if loc_text and "-" in loc_text:
                parts = [p.strip() for p in loc_text.split("-", 1)]
                city, dept = parts[0], parts[1]
            elif loc_text:
                city = loc_text

            seller_el = card.select_one("span.poly-component__seller")
            seller_type = "dealer" if (seller_el and seller_el.get_text(strip=True)) else "unknown"

            permalink_hash = hashlib.sha256(href.split("?")[0].encode("utf-8")).hexdigest()[:16]
            condition_raw = "new" if (kilometers is not None and kilometers == 0) else None

            rec = RawListingRecord(
                item_id=canonicalize_item_id(raw_id),
                scrape_ts=scrape_ts,
                iso_week=iso_week,
                source_adapter="tucarro_web",
                title=sanitize_title(title_el.get_text(" ", strip=True)),
                price_cop=price_val,
                currency_id="COP",
                fuel_raw="Eléctrico" if fuel_hint == "BEV" else "Híbrido",
                model_year=model_year,
                kilometers=kilometers,
                condition_raw=condition_raw,
                seller_type=seller_type,  # type: ignore[arg-type]
                department=dept,
                city=city,
                permalink_hash=permalink_hash,
            )
            deduped_records[rec.item_id] = rec
        return list(deduped_records.values())

    def collect_weekly_snapshot(self, iso_week: str | None = None) -> list[RawListingRecord]:
        """Paginate politely over TuCarro electric and hybrid category directories."""
        now = datetime.now(timezone.utc)
        scrape_ts = now.isoformat()
        target_week = iso_week or current_iso_week(now)
        step = int(self.web_cfg.get("items_per_page", 48))
        max_pages = int(self.web_cfg.get("max_pages_per_shard", 42))
        delay_s = float(self.web_cfg.get("request_delay_seconds", 1.5))

        headers = {
            "User-Agent": str(self.web_cfg["user_agent"]),
            "Accept-Language": "es-CO,es;q=0.9,en;q=0.8",
        }
        deduped: dict[str, RawListingRecord] = {}

        with httpx.Client(
            timeout=float(self.web_cfg.get("timeout_seconds", 25.0)),
            follow_redirects=True,
            headers=headers,
            verify=build_ssl_context(),
        ) as client:
            for fuel_key, base_url in (self.web_cfg.get("base_urls") or {}).items():
                for page_idx in range(max_pages):
                    offset_suffix = f"_Desde_{page_idx * step + 1}" if page_idx > 0 else ""
                    url = f"{base_url.rstrip('/')}/{offset_suffix}" if offset_suffix else base_url
                    resp = client.get(url)
                    self._detect_challenge(resp.status_code, resp.text)
                    if resp.status_code == 404:
                        break

                    cards = self.parse_listing_cards(
                        resp.text,
                        fuel_hint=str(fuel_key),
                        scrape_ts=scrape_ts,
                        iso_week=target_week,
                    )
                    if not cards:
                        break
                    for rec in cards:
                        deduped[rec.item_id] = rec

                    time.sleep(delay_s)

        logger.info("Collected %d unique listings from TuCarro web directory.", len(deduped))
        return list(deduped.values())

"""Official MercadoLibre Colombia (MCO1744) REST API collector with OAuth 2.0 support."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import ssl
import time
from datetime import datetime, timezone
from typing import Any

import httpx

from ev_index.models import RawListingRecord, VehicleCatalog

logger = logging.getLogger(__name__)


def build_ssl_context() -> ssl.SSLContext:
    """Build a strict TLS context trusting both the OS certificate store and certifi."""
    ctx = ssl.create_default_context()
    try:
        import certifi

        ctx.load_verify_locations(cafile=certifi.where())
    except Exception:
        pass
    return ctx

_PII_PATTERNS = [
    re.compile(r"\b3\d{2}[\s.-]?\d{3}[\s.-]?\d{4}\b"),  # Colombian mobile numbers
    re.compile(r"\b[A-Za-z]{3}[-\s]?\d{2}[0-9A-Za-z]\b"),  # License plate patterns
]


class MeliAuthError(RuntimeError):
    """Raised when MercadoLibre API rejects authentication or policy checks."""


def sanitize_title(text: str) -> str:
    """Strip phone numbers or license plates accidentally placed in listing titles."""
    cleaned = text.strip()
    for pat in _PII_PATTERNS:
        cleaned = pat.sub("[REDACTED]", cleaned)
    return re.sub(r"\s+", " ", cleaned)


def canonicalize_item_id(raw_id: str) -> str:
    """Normalize 'MCO-123456789' and 'MCO123456789' to 'MCO123456789'."""
    cleaned = re.sub(r"[^A-Za-z0-9]", "", raw_id.upper())
    if not cleaned.startswith("MCO"):
        cleaned = f"MCO{cleaned}"
    return cleaned


def parse_numeric(val: str | int | float | None) -> float | None:
    """Extract numeric float value from attribute strings such as '24.500 km' or '2024'."""
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    digits = re.sub(r"[^\d]", "", str(val))
    return float(digits) if digits else None


def current_iso_week(dt: datetime | None = None) -> str:
    now = dt or datetime.now(timezone.utc)
    iso = now.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


class MeliApiClient:
    """Partitioned collector for MercadoLibre Motors Colombia (`MCO1744`)."""

    def __init__(
        self,
        scraper_cfg: dict[str, Any],
        access_token: str | None = None,
        app_id: str | None = None,
        client_secret: str | None = None,
        refresh_token: str | None = None,
    ) -> None:
        self.cfg = scraper_cfg
        self.api_cfg = scraper_cfg["api"]
        self.site_id = scraper_cfg.get("site_id", "MCO")
        self.category_id = scraper_cfg.get("category_id", "MCO1744")
        self.access_token = access_token or os.environ.get("MELI_ACCESS_TOKEN") or None
        self.app_id = app_id or os.environ.get("MELI_APP_ID") or None
        self.client_secret = client_secret or os.environ.get("MELI_CLIENT_SECRET") or None
        self.refresh_token = refresh_token or os.environ.get("MELI_REFRESH_TOKEN") or None

    def _ensure_token(self, client: httpx.Client) -> str | None:
        """Obtain or refresh OAuth 2.0 access token when credentials are provided."""
        if self.access_token:
            return self.access_token
        if not (self.app_id and self.client_secret):
            return None

        payload: dict[str, str] = {
            "client_id": self.app_id,
            "client_secret": self.client_secret,
        }
        if self.refresh_token:
            payload["grant_type"] = "refresh_token"
            payload["refresh_token"] = self.refresh_token
        else:
            payload["grant_type"] = "client_credentials"

        resp = client.post(self.api_cfg["oauth_token_url"], data=payload)
        if resp.status_code >= 400:
            raise MeliAuthError(
                f"MercadoLibre OAuth token exchange failed with HTTP {resp.status_code}."
            )
        token = resp.json().get("access_token")
        if not token:
            raise MeliAuthError("MercadoLibre OAuth response did not contain an access_token.")
        self.access_token = str(token)
        return self.access_token

    def _headers(self, token: str | None) -> dict[str, str]:
        app_tag = self.app_id or "public-research"
        headers = {
            "Accept": "application/json",
            "User-Agent": f"ColombiaEVIndex/0.1 (App-ID: {app_tag})",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    @staticmethod
    def parse_item(
        item: dict[str, Any],
        scrape_ts: str,
        iso_week: str,
    ) -> RawListingRecord | None:
        """Transform a single MercadoLibre `/search` result JSON dict into `RawListingRecord`."""
        raw_id = item.get("id")
        price = item.get("price")
        title = item.get("title")
        if not raw_id or price is None or not title:
            return None

        attrs: dict[str, str] = {}
        for attr in item.get("attributes") or []:
            attr_id = attr.get("id")
            val_name = attr.get("value_name")
            if attr_id and val_name:
                attrs[str(attr_id).upper()] = str(val_name)

        year_num = parse_numeric(attrs.get("VEHICLE_YEAR"))
        km_num = parse_numeric(attrs.get("KILOMETERS"))

        seller = item.get("seller") or {}
        seller_tags = [str(t).lower() for t in (seller.get("tags") or [])]
        if item.get("official_store_id") or any("dealer" in t or "eshop" in t for t in seller_tags):
            seller_type = "dealer"
        elif seller:
            seller_type = "private"
        else:
            seller_type = "unknown"

        address = item.get("address") or {}
        location = item.get("location") or {}
        city = address.get("city_name") or (location.get("city") or {}).get("name")
        dept = address.get("state_name") or (location.get("state") or {}).get("name")

        permalink = str(item.get("permalink") or raw_id)
        permalink_hash = hashlib.sha256(permalink.encode("utf-8")).hexdigest()[:16]

        return RawListingRecord(
            item_id=canonicalize_item_id(str(raw_id)),
            scrape_ts=scrape_ts,
            iso_week=iso_week,
            source_adapter="meli_api",
            title=sanitize_title(str(title)),
            price_cop=float(price),
            currency_id=str(item.get("currency_id") or "COP"),
            brand_raw=attrs.get("BRAND"),
            model_raw=attrs.get("MODEL"),
            trim_raw=attrs.get("TRIM") or attrs.get("SHORT_VERSION"),
            fuel_raw=attrs.get("FUEL_TYPE"),
            model_year=int(year_num) if year_num and 1995 <= year_num <= 2030 else None,
            kilometers=km_num,
            condition_raw=attrs.get("ITEM_CONDITION") or item.get("condition"),
            seller_type=seller_type,  # type: ignore[arg-type]
            department=str(dept) if dept else None,
            city=str(city) if city else None,
            permalink_hash=permalink_hash,
        )

    def collect_weekly_snapshot(
        self,
        catalog: VehicleCatalog,
        iso_week: str | None = None,
    ) -> list[RawListingRecord]:
        """Query MercadoLibre search shards by brand and electrified keywords."""
        now = datetime.now(timezone.utc)
        scrape_ts = now.isoformat()
        target_week = iso_week or current_iso_week(now)
        limit = int(self.api_cfg.get("page_limit", 50))
        max_offset = int(self.api_cfg.get("max_offset", 950))
        delay_s = float(self.api_cfg.get("request_delay_seconds", 0.45))

        # Build concise brand x powertrain query shards so every query stays <1,000 items
        shards: list[str] = []
        seen_queries: set[str] = set()
        for entry in catalog.models:
            q = f"{entry.brand} {entry.model}".strip()
            if q.lower() not in seen_queries:
                seen_queries.add(q.lower())
                shards.append(q)

        deduped: dict[str, RawListingRecord] = {}
        url = f"{self.api_cfg['base_url']}/sites/{self.site_id}/search"

        with httpx.Client(
            timeout=float(self.api_cfg.get("timeout_seconds", 25.0)),
            verify=build_ssl_context(),
        ) as client:
            token = self._ensure_token(client)
            headers = self._headers(token)

            for query in shards:
                offset = 0
                while offset <= max_offset:
                    params = {
                        "category": self.category_id,
                        "q": query,
                        "limit": limit,
                        "offset": offset,
                    }
                    resp = client.get(url, params=params, headers=headers)
                    if resp.status_code in (401, 403):
                        raise MeliAuthError(
                            f"MercadoLibre API returned HTTP {resp.status_code} on '{query}'. "
                            "Configure MELI_APP_ID / MELI_CLIENT_SECRET / MELI_ACCESS_TOKEN or "
                            "run the local polite web collector fallback."
                        )
                    resp.raise_for_status()
                    payload = resp.json()
                    results = payload.get("results") or []
                    if not results:
                        break

                    for raw_item in results:
                        parsed = self.parse_item(raw_item, scrape_ts=scrape_ts, iso_week=target_week)
                        if parsed is not None:
                            deduped[parsed.item_id] = parsed

                    total = int((payload.get("paging") or {}).get("total", 0))
                    offset += limit
                    if offset >= total:
                        break
                    time.sleep(delay_s)

                time.sleep(delay_s)

        logger.info("Collected %d unique listings from MercadoLibre API.", len(deduped))
        return list(deduped.values())

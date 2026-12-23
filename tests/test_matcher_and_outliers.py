"""Tests for Colombian vehicle entity resolution, COP rescaling, PII hygiene, and WAF halts."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from ev_index.clean.matcher import CanonicalVehicleMatcher
from ev_index.clean.normalize import normalize_cop_price
from ev_index.clean.outliers import clean_and_filter_panel
from ev_index.ingest.mercadolibre_api import sanitize_title
from ev_index.ingest.tucarro_web import BlockedByChallengeError, TuCarroWebClient
from ev_index.ingest.vendetunave import VendeTuNaveClient
from ev_index.models import VehicleCatalog, load_yaml_config

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def catalog() -> VehicleCatalog:
    return VehicleCatalog.from_yaml(REPO_ROOT / "data" / "reference" / "vehicle_catalog.yml")


@pytest.fixture(scope="module")
def index_params() -> dict:
    return load_yaml_config(REPO_ROOT / "config" / "index_params.yml")


def test_electrified_vs_combustion_disambiguation(catalog: VehicleCatalog) -> None:
    matcher = CanonicalVehicleMatcher(catalog)

    # Hybrid Corolla Cross matches FULL_HEV
    hit_hev = matcher.match(
        brand_raw="Toyota",
        model_raw="Corolla Cross",
        trim_raw="XEI HEV",
        title="Toyota Corolla Cross 1.8 XEI Híbrida",
        fuel_raw="Híbrido",
    )
    assert hit_hev is not None
    assert (hit_hev.brand, hit_hev.model, hit_hev.powertrain, hit_hev.hybrid_subtype) == (
        "Toyota",
        "Corolla Cross",
        "HEV",
        "FULL_HEV",
    )

    # Pure gasoline Corolla Cross MUST be rejected
    miss_gas = matcher.match(
        brand_raw="Toyota",
        model_raw="Corolla Cross",
        trim_raw="XLI 2.0",
        title="Toyota Corolla Cross 2.0 XLI Automática",
        fuel_raw="Gasolina",
    )
    assert miss_gas is None

    # BYD Dolphin Mini resolves to Seagull without colliding with Dolphin
    seagull = matcher.match(
        brand_raw="BYD",
        model_raw="Dolphin Mini",
        trim_raw="EV",
        title="BYD Seagull / Dolphin Mini 380km Eléctrico",
        fuel_raw="Eléctrico",
    )
    assert seagull is not None
    assert (seagull.brand, seagull.model, seagull.powertrain) == ("BYD", "Seagull", "BEV")

    # Hyundai Kona Electric vs Kona Hybrid
    kona_ev = matcher.match("Hyundai", "Kona", "EV", "Hyundai Kona Eléctrica Limited", "Eléctrico")
    kona_hev = matcher.match("Hyundai", "Kona", "HEV", "Hyundai Kona Híbrida 1.6", "Híbrido")
    assert kona_ev is not None and kona_ev.model == "Kona Electric" and kona_ev.powertrain == "BEV"
    assert kona_hev is not None and kona_hev.model == "Kona Hybrid" and kona_hev.powertrain == "HEV"


def test_truncated_cop_rescaling_and_salvage_filtering(
    catalog: VehicleCatalog, index_params: dict
) -> None:
    price, rescaled, err = normalize_cop_price(138_900.0, "COP", rescale_truncated_thousands=True)
    assert err is None and rescaled is True and price == 138_900_000.0

    _, _, usd_err = normalize_cop_price(35_000.0, "USD", rescale_truncated_thousands=True)
    assert usd_err == "non_cop_currency"

    raw = pd.DataFrame(
        [
            {
                "iso_week": "2026-W45",
                "item_id": "MCO1",
                "scrape_ts": "2026-11-02T12:00:00Z",
                "source_adapter": "meli_api",
                "title": "Toyota Corolla Cross XEI HEV Híbrida 2025",
                "price_cop": 136_500.0,  # Truncated thousands -> 136.5M
                "currency_id": "COP",
                "brand_raw": "Toyota",
                "model_raw": "Corolla Cross",
                "trim_raw": "XEI HEV",
                "fuel_raw": "Híbrido",
                "model_year": 2025,
                "kilometers": 11_000.0,
                "condition_raw": "Usado",
                "seller_type": "private",
                "department": "Bogotá D.C.",
                "city": "Bogotá D.C.",
            },
            {
                "iso_week": "2026-W45",
                "item_id": "MCO2",
                "scrape_ts": "2026-11-02T12:00:00Z",
                "source_adapter": "meli_api",
                "title": "BYD Yuan Plus EV 2025 Siniestro para repuestos",
                "price_cop": 55_000_000.0,
                "currency_id": "COP",
                "brand_raw": "BYD",
                "model_raw": "Yuan Plus",
                "trim_raw": "EV",
                "fuel_raw": "Eléctrico",
                "model_year": 2025,
                "kilometers": 8_000.0,
                "condition_raw": "Usado",
                "seller_type": "private",
                "department": "Antioquia",
                "city": "Medellín",
            },
            {
                "iso_week": "2026-W45",
                "item_id": "MCO3",
                "scrape_ts": "2026-11-02T12:00:00Z",
                "source_adapter": "vendetunave_web",
                "title": "Toyota Corolla Cross XEI HEV Híbrida 2024",
                "price_cop": 128_000_000.0,
                "currency_id": "COP",
                "brand_raw": "Toyota",
                "model_raw": "Corolla Cross",
                "trim_raw": "XEI HEV",
                "fuel_raw": "Híbrido",
                "model_year": 2024,
                "kilometers": 53_000_000.0,  # Corrupted odometer typo (should be dropped)
                "condition_raw": "Usado",
                "seller_type": "private",
                "department": "Antioquia",
                "city": "Medellín",
            },
        ]
    )
    silver, audit = clean_and_filter_panel(raw, catalog=catalog, index_params=index_params)
    assert len(silver) == 1
    assert silver.iloc[0]["item_id"] == "MCO1"
    assert silver.iloc[0]["price_cop"] == 136_500_000.0
    assert bool(silver.iloc[0]["price_was_rescaled"]) is True
    assert "dropped_excluded_keyword" in set(audit["status"])
    assert "dropped_invalid_age_or_km" in set(audit["status"])


def test_pii_redaction_and_tucarro_html_card_parser() -> None:
    redacted = sanitize_title("BYD Seagull 2026 placa KLM-987 cel 315 222 3344 impecable")
    assert "315" not in redacted
    assert "KLM-987" not in redacted

    sample_html = """
    <ul>
      <li class="ui-search-layout__item">
        <div class="poly-card">
          <a class="poly-component__title" href="https://carro.tucarro.com.co/MCO-2468135790-byd-yuan-up-_JM">
            BYD Yuan Up GS Eléctrica
          </a>
          <span class="andes-money-amount__fraction">114.900.000</span>
          <ul class="poly-attributes_list">
            <li>2026</li>
            <li>4.500 Km</li>
          </ul>
          <span class="poly-component__location">Envigado - Antioquia</span>
        </div>
      </li>
    </ul>
    """
    parsed = TuCarroWebClient.parse_listing_cards(
        sample_html, fuel_hint="BEV", scrape_ts="2026-12-09T12:00:00Z", iso_week="2026-W50"
    )
    assert len(parsed) == 1
    assert parsed[0].item_id == "MCO2468135790"
    assert parsed[0].price_cop == 114_900_000.0
    assert parsed[0].model_year == 2026
    assert parsed[0].kilometers == 4_500.0

    # Verify strict anti-bot challenge halt
    with pytest.raises(BlockedByChallengeError):
        TuCarroWebClient._detect_challenge(403, "<html>Forbidden</html>")
    with pytest.raises(BlockedByChallengeError):
        TuCarroWebClient._detect_challenge(200, '<div class="g-recaptcha"></div>')


def test_vendetunave_next_data_parser_and_challenge_halt() -> None:
    sample_vtn_html = """
    <html><body>
      <script id="__NEXT_DATA__" type="application/json">
      {
        "props": {
          "pageProps": {
            "data": {
              "total_records": 386,
              "vehicles": [
                {
                  "id": 196444,
                  "title": "BYD YUAN UP GS 2025 placa KLM-987 cel 315 222 3344",
                  "precio": 112500000,
                  "condicion": "usado",
                  "ano": 2025,
                  "kilometraje": 8500,
                  "labelDep": "ANTIOQUIA",
                  "labelCiudad": "ENVIGADO",
                  "marca": "BYD",
                  "modelo": "Yuan Up",
                  "combustible": "Eléctrico",
                  "blindado": 0,
                  "confiable": 1,
                  "vehicle_plan": "PRO"
                },
                {
                  "id": 196445,
                  "title": "Toyota Corolla Cross XEI Híbrida 2024",
                  "precio": 165000000,
                  "condicion": "usado",
                  "ano": 2024,
                  "kilometraje": 18000,
                  "labelDep": "CUNDINAMARCA",
                  "labelCiudad": "BOGOTÁ",
                  "marca": "Toyota",
                  "modelo": "Corolla Cross",
                  "combustible": "Híbrido",
                  "blindado": 1,
                  "confiable": 0,
                  "vehicle_plan": "GRATIS"
                }
              ]
            }
          }
        }
      }
      </script>
    </body></html>
    """
    recs, total = VendeTuNaveClient.parse_next_data_page(
        sample_vtn_html,
        fuel_hint="BEV",
        scrape_ts="2026-12-23T19:00:00Z",
        iso_week="2026-W52",
    )
    assert total == 386
    assert len(recs) == 2
    by_id = {r.item_id: r for r in recs}

    r1 = by_id["VTN196444"]
    assert r1.source_adapter == "vendetunave_web"
    assert r1.price_cop == 112_500_000.0
    assert r1.brand_raw == "BYD"
    assert r1.model_raw == "Yuan Up"
    assert r1.model_year == 2025
    assert r1.kilometers == 8_500.0
    assert r1.seller_type == "dealer"
    assert "315" not in r1.title and "KLM-987" not in r1.title

    r2 = by_id["VTN196445"]
    assert "blindado nivel" in r2.title.lower()
    assert r2.seller_type == "private"

    with pytest.raises(BlockedByChallengeError):
        VendeTuNaveClient._detect_challenge(403, "<html>Forbidden</html>")
    with pytest.raises(BlockedByChallengeError):
        VendeTuNaveClient._detect_challenge(200, "<html>Just a moment... cf-turnstile</html>")

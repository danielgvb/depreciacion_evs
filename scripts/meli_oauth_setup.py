"""Interactive helper to exchange a MercadoLibre OAuth 2.0 `TG-...` code and save `.env`."""

from __future__ import annotations

import getpass
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx

from ev_index.ingest.mercadolibre_api import build_ssl_context

DEFAULT_REDIRECT_URI = "https://danielgvb.github.io/depreciacion_evs/"
TOKEN_URL = "https://api.mercadolibre.com/oauth/token"
SEARCH_PROBE_URL = "https://api.mercadolibre.com/sites/MCO/search"


def _extract_code(raw_input: str) -> str:
    cleaned = raw_input.strip()
    if "code=" in cleaned:
        parsed = urlparse(cleaned)
        qs = parse_qs(parsed.query)
        if qs.get("code"):
            return qs["code"][0].strip()
        return cleaned.split("code=", 1)[1].split("&", 1)[0].strip()
    return cleaned


def main() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    env_path = repo_root / ".env"

    print("=== MercadoLibre OAuth 2.0 Token Exchange ===")
    app_id = input("MELI_APP_ID (App ID): ").strip()
    client_secret = getpass.getpass("MELI_CLIENT_SECRET (hidden): ").strip()
    raw_code = input("Authorization code (TG-... or full redirected URL): ").strip()
    redirect_uri = (
        input(f"Redirect URI [Enter for {DEFAULT_REDIRECT_URI}]: ").strip() or DEFAULT_REDIRECT_URI
    )

    code = _extract_code(raw_code)
    if not app_id or not client_secret or not code:
        raise SystemExit("ERROR: MELI_APP_ID, MELI_CLIENT_SECRET, and code are all required.")

    payload = {
        "grant_type": "authorization_code",
        "client_id": app_id,
        "client_secret": client_secret,
        "code": code,
        "redirect_uri": redirect_uri,
    }

    with httpx.Client(timeout=25.0, verify=build_ssl_context()) as client:
        resp = client.post(
            TOKEN_URL,
            data=payload,
            headers={"Accept": "application/json"},
        )
        if resp.status_code >= 400:
            print(f"\nToken exchange FAILED (HTTP {resp.status_code}):")
            print(resp.text)
            if "invalid_grant" in resp.text or "expired" in resp.text.lower():
                print(
                    "\nThe TG-... code likely expired (~10 min TTL) or was already used.\n"
                    "Re-open this URL in your browser to get a fresh code:\n"
                    f"  https://auth.mercadolibre.com.co/authorization?response_type=code"
                    f"&client_id={app_id}&redirect_uri={redirect_uri}"
                )
            raise SystemExit(1)

        token_data = resp.json()
        access_token = str(token_data.get("access_token") or "")
        refresh_token = str(token_data.get("refresh_token") or "")
        expires_in = token_data.get("expires_in")
        scope = token_data.get("scope")

        if not access_token:
            raise SystemExit(f"ERROR: No access_token in response: {token_data}")

        env_lines = [
            "# MercadoLibre OAuth 2.0 Credentials (local only — gitignored)",
            f"MELI_APP_ID={app_id}",
            f"MELI_CLIENT_SECRET={client_secret}",
            f"MELI_REFRESH_TOKEN={refresh_token}",
            f"MELI_ACCESS_TOKEN={access_token}",
            "",
        ]
        env_path.write_text("\n".join(env_lines), encoding="utf-8")
        print(f"\nSaved credentials to {env_path}")
        print(f"  - access_token obtained (expires_in={expires_in}s, scope={scope})")
        print(f"  - refresh_token obtained: {'YES' if refresh_token else 'NO (enable Offline Access in DevCenter)'}")

        # Immediately probe /sites/MCO/search with the new user token
        probe = client.get(
            SEARCH_PROBE_URL,
            params={"category": "MCO1744", "q": "BYD Seagull", "limit": 3, "offset": 0},
            headers={
                "Accept": "application/json",
                "Authorization": f"Bearer {access_token}",
                "User-Agent": f"ColombiaEVIndex/0.1 (App-ID: {app_id})",
            },
        )
        print(f"\nProbe GET /sites/MCO/search -> HTTP {probe.status_code}")
        if probe.status_code == 200:
            body = probe.json()
            total = (body.get("paging") or {}).get("total", 0)
            titles = [r.get("title") for r in (body.get("results") or [])[:3]]
            print(f"SUCCESS! Found {total} listings for 'BYD Seagull'. Sample titles:")
            for t in titles:
                print(f"  * {t}")
            print(
                "\nNext steps:\n"
                "  1. Run: .\\.venv\\Scripts\\ev-index.exe collect --mode api\n"
                "  2. Copy MELI_REFRESH_TOKEN from .env into GitHub Actions Secrets."
            )
        else:
            print("Search probe was rejected. Response body:")
            print(probe.text[:600])


if __name__ == "__main__":
    main()

"""Command-line interface (`ev-index`) for collection, cleaning, index building, and reporting."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import typer

from ev_index.clean.catalog_audit import (
    audit_unmatched_catalog_candidates,
    render_catalog_audit_markdown,
)
from ev_index.ingest.andemos_loader import extract_bulletin_pdf_tables, upsert_andemos_csv
from ev_index.ingest.creg_fuel import DEFAULT_CREG_FUEL_URL, collect_and_build_creg_fuel
from ev_index.ingest.mercadolibre_api import MeliApiClient, MeliAuthError, current_iso_week
from ev_index.ingest.runt_open_data import (
    DEFAULT_RUNT_API_URL,
    compute_runt_macro_shares,
    sync_runt_open_data,
)
from ev_index.ingest.storage import (
    generate_seed_snapshots,
    read_all_snapshots,
    write_weekly_snapshot,
)
from ev_index.ingest.tucarro_web import BlockedByChallengeError, TuCarroWebClient
from ev_index.ingest.vendetunave import VendeTuNaveClient
from ev_index.models import VehicleCatalog, load_yaml_config
from ev_index.pipeline import run_full_build
from ev_index.reporting.charts import generate_site_charts
from ev_index.reporting.fuel_charts import (
    generate_fuel_explorer_html,
    generate_fuel_overview_chart,
)

app = typer.Typer(
    name="ev-index",
    help="Colombia EV & HEV Price Inflation and Depreciation Index (IPC-VEH) CLI.",
    no_args_is_help=True,
)
logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(message)s")


def _load_dotenv_if_present(dotenv_path: Path) -> None:
    """Load simple KEY=VALUE pairs from `.env` if present without overriding existing env vars."""
    if not dotenv_path.is_file():
        return
    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        clean_key = key.strip()
        clean_val = val.strip().strip("'").strip('"')
        if clean_key and clean_val and clean_key not in os.environ:
            os.environ[clean_key] = clean_val


@app.command("seed")
def seed_command(
    repo_root: Path = typer.Option(Path("."), "--root", help="Repository root directory."),
    weeks: int = typer.Option(10, "--weeks", help="Number of synthetic demonstration weeks."),
) -> None:
    """Generate deterministic multi-week demonstration snapshots for testing & peer review."""
    catalog = VehicleCatalog.from_yaml(repo_root / "data" / "reference" / "vehicle_catalog.yml")
    raw_root = repo_root / "data" / "raw" / "mercadolibre"
    paths = generate_seed_snapshots(raw_root=raw_root, catalog=catalog, n_weeks=weeks)
    typer.echo(f"Generated {len(paths)} weekly demonstration Parquet snapshots under {raw_root}.")


@app.command("collect")
def collect_command(
    repo_root: Path = typer.Option(Path("."), "--root", help="Repository root directory."),
    mode: str = typer.Option(
        "auto",
        "--mode",
        help="Collection adapter: 'auto' (VendeTuNave, then API/web fallback), 'vendetunave', 'api', or 'web'.",
    ),
    iso_week: str | None = typer.Option(None, "--week", help="Target ISO week (YYYY-Www)."),
) -> None:
    """Collect a weekly anonymized EV/HEV price snapshot from Colombian classifieds."""
    _load_dotenv_if_present(repo_root / ".env")
    scraper_cfg = load_yaml_config(repo_root / "config" / "scraper_config.yml")
    catalog = VehicleCatalog.from_yaml(repo_root / "data" / "reference" / "vehicle_catalog.yml")
    target_week = iso_week or current_iso_week()

    records = []
    if mode in ("auto", "vendetunave"):
        try:
            vtn_client = VendeTuNaveClient(scraper_cfg)
            records = vtn_client.collect_weekly_snapshot(iso_week=target_week)
        except BlockedByChallengeError as exc:
            if mode == "vendetunave":
                typer.secho(str(exc), fg=typer.colors.RED, err=True)
                raise typer.Exit(code=2) from exc
            typer.secho(
                f"VendeTuNave collection blocked ({exc}); trying MercadoLibre fallbacks...",
                fg=typer.colors.YELLOW,
            )

    if not records and mode in ("auto", "api"):
        try:
            api_client = MeliApiClient(scraper_cfg)
            records = api_client.collect_weekly_snapshot(catalog=catalog, iso_week=target_week)
        except MeliAuthError as exc:
            if mode == "api":
                typer.secho(f"API collection failed: {exc}", fg=typer.colors.RED, err=True)
                raise typer.Exit(code=1) from exc
            typer.secho(
                f"API credentials unavailable or rejected ({exc}); trying polite TuCarro web fallback...",
                fg=typer.colors.YELLOW,
            )

    if not records and mode in ("auto", "web"):
        try:
            web_client = TuCarroWebClient(scraper_cfg)
            records = web_client.collect_weekly_snapshot(iso_week=target_week)
        except BlockedByChallengeError as exc:
            typer.secho(str(exc), fg=typer.colors.RED, err=True)
            raise typer.Exit(code=2) from exc

    if not records:
        typer.secho("No listings collected.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)

    out_path = write_weekly_snapshot(
        records=records,
        raw_root=repo_root / "data" / "raw" / "mercadolibre",
        iso_week=target_week,
    )
    typer.secho(f"Saved {len(records)} unique listings to {out_path}", fg=typer.colors.GREEN)


@app.command("ingest-andemos")
def ingest_andemos_command(
    repo_root: Path = typer.Option(Path("."), "--root", help="Repository root directory."),
    from_csv: Path | None = typer.Option(None, "--from-csv", help="CSV export to upsert."),
    from_pdf: Path | None = typer.Option(
        None, "--from-pdf", help="FENALCO-ANDI / ANDEMOS bulletin PDF to inspect."
    ),
    pdf_preview_out: Path | None = typer.Option(
        None, "--pdf-out", help="Output CSV for extracted PDF table rows."
    ),
) -> None:
    """Import monthly ANDEMOS / RUNT registration tables from CSV or inspect PDF bulletins."""
    canonical_csv = repo_root / "data" / "raw" / "andemos" / "registrations_monthly.csv"
    catalog = VehicleCatalog.from_yaml(repo_root / "data" / "reference" / "vehicle_catalog.yml")

    if from_csv is not None:
        merged = upsert_andemos_csv(
            incoming_csv=from_csv,
            canonical_csv=canonical_csv,
            catalog=catalog,
        )
        typer.secho(
            f"Upserted registrations into {canonical_csv} ({len(merged)} total rows).",
            fg=typer.colors.GREEN,
        )
    elif from_pdf is not None:
        extracted = extract_bulletin_pdf_tables(from_pdf)
        target = pdf_preview_out or Path("andemos_pdf_extracted_preview.csv")
        extracted.to_csv(target, index=False)
        typer.secho(
            f"Extracted {len(extracted)} table rows from {from_pdf} -> {target}.",
            fg=typer.colors.GREEN,
        )
    else:
        raise typer.BadParameter("Provide either --from-csv or --from-pdf.")


@app.command("collect-fuel")
def collect_fuel_command(
    repo_root: Path = typer.Option(Path("."), "--root", help="Repository root directory."),
    url: str | None = typer.Option(
        None, "--url", help="Override CREG liquid fuel prices publication URL."
    ),
    from_html: Path | None = typer.Option(
        None, "--from-html", help="Parse from a local HTML snapshot instead of fetching live."
    ),
    render_site: bool = typer.Option(
        True,
        "--site/--no-site",
        help="Also regenerate `docs/assets/charts/fuel_prices_explorer.html`.",
    ),
) -> None:
    """Scrape historic & latest CREG Gasolina MC and ACPM prices by Colombian city."""
    scraper_cfg = load_yaml_config(repo_root / "config" / "scraper_config.yml")
    creg_cfg = scraper_cfg.get("creg_fuel", {})
    source_url = url or str(creg_cfg.get("source_url", DEFAULT_CREG_FUEL_URL))
    timeout = float(creg_cfg.get("timeout_seconds", 30.0))
    user_agent = str(
        creg_cfg.get(
            "user_agent",
            "ColombiaEVIndexResearchBot/0.1 (+https://github.com/danielgvb/depreciacion_evs)",
        )
    )
    base_value = float(creg_cfg.get("index_base_value", 100.0))

    city_df, indices_df = collect_and_build_creg_fuel(
        repo_root=repo_root,
        source_url=source_url,
        from_html=from_html,
        timeout_seconds=timeout,
        user_agent=user_agent,
        base_value=base_value,
    )

    n_dates = city_df["effective_date"].nunique()
    n_cities = city_df["city"].nunique()
    idx_13 = indices_df[indices_df["group_id"] == "13_cities_avg"].sort_values("effective_date")
    latest = idx_13.iloc[-1]

    typer.secho(
        f"Collected CREG fuel prices: {len(city_df)} city-date rows across {n_dates} vigencias "
        f"({city_df['effective_date'].min()} -> {latest['effective_date']}) and {n_cities} cities.",
        fg=typer.colors.GREEN,
    )
    typer.echo(
        f"Latest 13-city average ({latest['effective_date']}): "
        f"Gasolina MC = ${latest['gasolina_avg_cop_gal']:,.0f}/gal "
        f"(Index {latest['gasolina_index_base100']:.1f}), "
        f"ACPM = ${latest['acpm_avg_cop_gal']:,.0f}/gal "
        f"(Index {latest['acpm_index_base100']:.1f})."
    )

    if render_site:
        out_html = generate_fuel_explorer_html(repo_root=repo_root)
        if out_html is not None:
            typer.secho(f"Updated interactive fuel explorer: {out_html}", fg=typer.colors.GREEN)
        overview_html = generate_fuel_overview_chart(repo_root=repo_root)
        if overview_html is not None:
            typer.secho(f"Updated homepage fuel overview chart: {overview_html}", fg=typer.colors.GREEN)


@app.command("sync-runt")
def sync_runt_command(
    repo_root: Path = typer.Option(Path("."), "--root", help="Repository root directory."),
    api_url: str | None = typer.Option(
        None, "--api-url", help="Override datos.gov.co RUNT 2.0 Socrata API endpoint."
    ),
) -> None:
    """Sync official Colombia RUNT 2.0 EV & HEV registrations from datos.gov.co (ntxy-q9ix)."""
    scraper_cfg = load_yaml_config(repo_root / "config" / "scraper_config.yml")
    runt_cfg = scraper_cfg.get("runt_open_data", {})
    url = api_url or str(runt_cfg.get("api_url", DEFAULT_RUNT_API_URL))
    timeout = float(runt_cfg.get("timeout_seconds", 30.0))
    user_agent = str(
        runt_cfg.get(
            "user_agent",
            "ColombiaEVIndexResearchBot/0.1 (+https://github.com/danielgvb/depreciacion_evs)",
        )
    )

    runt_df, summary_df = sync_runt_open_data(
        repo_root=repo_root,
        api_url=url,
        timeout_seconds=timeout,
        user_agent=user_agent,
    )
    shares = compute_runt_macro_shares(runt_df, trailing_years=2)
    typer.secho(
        f"Synced official RUNT 2.0 dataset: {int(runt_df['units_registered'].sum()):,} cumulative "
        f"passenger EV/HEV registrations ({int(summary_df['registration_year'].min())}-"
        f"{int(summary_df['registration_year'].max())}).",
        fg=typer.colors.GREEN,
    )
    if shares:
        typer.echo(
            f"Trailing 2-year RUNT macro shares: BEV = {shares['BEV'] * 100:.1f}%, "
            f"HEV+PHEV = {shares['HEV_PHEV'] * 100:.1f}%."
        )


@app.command("audit-catalog")
def audit_catalog_command(
    repo_root: Path = typer.Option(Path("."), "--root", help="Repository root directory."),
    trailing_weeks: int = typer.Option(
        12, "--weeks", help="Number of trailing live ISO weeks to scan."
    ),
    min_vehicles: int = typer.Option(
        5, "--min-vehicles", help="Minimum unique unmatched listings required to report a model."
    ),
    markdown_out: Path | None = typer.Option(
        None, "--markdown-out", help="Optional path to write a GitHub Issue Markdown report."
    ),
) -> None:
    """Audit trailing live snapshots for popular unmatched EV/HEV models missing from the catalog."""
    params = load_yaml_config(repo_root / "config" / "index_params.yml")
    catalog = VehicleCatalog.from_yaml(repo_root / "data" / "reference" / "vehicle_catalog.yml")
    raw_df = read_all_snapshots(
        repo_root / "data" / "raw" / "mercadolibre",
        exclude_synthetic_if_live_present=True,
    )
    candidates = audit_unmatched_catalog_candidates(
        raw_df=raw_df,
        catalog=catalog,
        index_params=params,
        trailing_weeks=trailing_weeks,
        min_unique_vehicles=min_vehicles,
    )
    pub_csv = repo_root / "data" / "public" / "catalog_audit_candidates.csv"
    pub_csv.parent.mkdir(parents=True, exist_ok=True)
    candidates.to_csv(pub_csv, index=False)

    if markdown_out is not None:
        md = render_catalog_audit_markdown(candidates)
        markdown_out.parent.mkdir(parents=True, exist_ok=True)
        markdown_out.write_text(md, encoding="utf-8")

    typer.secho(
        f"Catalog audit complete: {len(candidates)} candidate models (>= {min_vehicles} listings) "
        f"written to {pub_csv}.",
        fg=typer.colors.GREEN,
    )


@app.command("build")
def build_command(
    repo_root: Path = typer.Option(Path("."), "--root", help="Repository root directory."),
) -> None:
    """Clean snapshots and build multi-layer CPI indices, weights, and depreciation curves."""
    outputs = run_full_build(repo_root=repo_root)
    head = outputs["index_levels"]
    wk_head = head[(head["frequency"] == "weekly") & (head["layer"] == "0_headline")].sort_values(
        "period"
    )
    latest = wk_head.iloc[-1]
    typer.secho(
        f"Build complete! Latest weekly headline ({latest['period']}): "
        f"Index = {latest['index_value']:.2f} ({latest['pct_change_since_base']:+.2f}% vs base).",
        fg=typer.colors.GREEN,
    )


@app.command("site")
def site_command(
    repo_root: Path = typer.Option(Path("."), "--root", help="Repository root directory."),
) -> None:
    """Render interactive Plotly chart assets under `docs/assets/charts/` for GitHub Pages."""
    written = generate_site_charts(repo_root=repo_root)
    typer.secho(f"Rendered {len(written)} interactive Plotly chart files.", fg=typer.colors.GREEN)


if __name__ == "__main__":
    app()

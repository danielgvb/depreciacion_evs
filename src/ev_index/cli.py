"""Command-line interface (`ev-index`) for collection, cleaning, index building, and reporting."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import typer

from ev_index.ingest.andemos_loader import extract_bulletin_pdf_tables, upsert_andemos_csv
from ev_index.ingest.mercadolibre_api import MeliApiClient, MeliAuthError, current_iso_week
from ev_index.ingest.storage import generate_seed_snapshots, write_weekly_snapshot
from ev_index.ingest.tucarro_web import BlockedByChallengeError, TuCarroWebClient
from ev_index.models import VehicleCatalog, load_yaml_config
from ev_index.pipeline import run_full_build
from ev_index.reporting.charts import generate_site_charts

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
        "auto", "--mode", help="Collection adapter: 'auto' (API then web), 'api', or 'web'."
    ),
    iso_week: str | None = typer.Option(None, "--week", help="Target ISO week (YYYY-Www)."),
) -> None:
    """Collect a weekly anonymized price snapshot from MercadoLibre / TuCarro (MCO1744)."""
    _load_dotenv_if_present(repo_root / ".env")
    scraper_cfg = load_yaml_config(repo_root / "config" / "scraper_config.yml")
    catalog = VehicleCatalog.from_yaml(repo_root / "data" / "reference" / "vehicle_catalog.yml")
    target_week = iso_week or current_iso_week()

    records = []
    if mode in ("auto", "api"):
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

"""End-to-end verification of seed generation, Bronze->Silver->Gold build, and chart export."""

from __future__ import annotations

import shutil
from pathlib import Path

from ev_index.ingest.storage import generate_seed_snapshots
from ev_index.models import VehicleCatalog
from ev_index.pipeline import run_full_build
from ev_index.reporting.charts import generate_site_charts

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_full_pipeline_and_chart_generation(tmp_path: Path) -> None:
    # Copy config, catalog, and baseline ANDEMOS registrations into an isolated workspace
    shutil.copytree(REPO_ROOT / "config", tmp_path / "config")
    shutil.copytree(REPO_ROOT / "data" / "reference", tmp_path / "data" / "reference")
    shutil.copytree(REPO_ROOT / "data" / "raw" / "andemos", tmp_path / "data" / "raw" / "andemos")

    catalog = VehicleCatalog.from_yaml(tmp_path / "data" / "reference" / "vehicle_catalog.yml")
    snap_paths = generate_seed_snapshots(
        raw_root=tmp_path / "data" / "raw" / "mercadolibre",
        catalog=catalog,
        n_weeks=5,
    )
    assert len(snap_paths) == 5

    outputs = run_full_build(repo_root=tmp_path)
    idx = outputs["index_levels"]
    assert set(idx["frequency"]) == {"weekly", "monthly"}
    assert {
        "0_headline",
        "1_brand",
        "2_model",
        "3_stratum",
        "parallel_powertrain",
        "parallel_condition",
        "parallel_hybrid_subtype",
    }.issubset(set(idx["layer"]))

    pub = tmp_path / "data" / "public"
    for expected_csv in [
        "index_levels.csv",
        "index_contributions.csv",
        "basket_weights.csv",
        "depreciation_curves.csv",
        "diagnostics_summary.csv",
        "cleaning_audit.csv",
    ]:
        assert (pub / expected_csv).exists()

    charts = generate_site_charts(repo_root=tmp_path)
    assert len(charts) == 7
    assert all(p.exists() and p.stat().st_size > 1000 for p in charts)

# Colombia EV & HEV Price Inflation and Depreciation Index (`depreciacion_evs`)

An open-source, peer-reviewable statistical pipeline and public dataset measuring **constant-quality price inflation (`IPC-VEH`)** and **model-year cohort depreciation curves (`DEP-VEH`)** for Battery Electric (`BEV`), Plug-in Hybrid (`PHEV`), and Hybrid (`HEV`) vehicles in Colombia.

---

## Why This Repository Exists

Electrified vehicles (`BEV`, `PHEV`, `HEV`) have grown into nearly half of new passenger vehicle registrations in Colombia, yet insurers, actuaries, economists, lenders, and consumers lack a transparent, open-methodology benchmark separating **pure market price inflation** from **physical vehicle depreciation**.

This project implements a two-stage CPI architecture aligned with **DANE's Consumer Price Index (IPC)** and the **IMF/ILO Consumer Price Index Manual (2020)**:

1. **Stage 1 — Quality-Adjusted Jevons Elementary Aggregates:**
   - Weekly classified listings from **MercadoLibre Motors / TuCarro Colombia** (unified inventory `MCO1744`, deduplicated by `MCO` listing ID and stripped of PII).
   - Constant-age stratification (`NEW 0 km`, `USED 1y`, `2y`, `3y`, `4y`, `5+y`) + intra-stratum Frisch-Waugh-Lovell log-linear mileage normalization ($\overline{\text{km}}_a = 12{,}000 \times a\text{ km}$) so physical aging never contaminates the inflation index.
2. **Stage 2 — Multi-Layer Chained Modified Laspeyres Rollup:**
   - Expenditure weights anchored to monthly **ANDEMOS / FENALCO-ANDI (RUNT)** vehicle registrations and fleet age cohorts.
   - Exact additive consistency and percentage-point inflation contributions (*incidencia*) across all layers:
     - **Layer 0 (Headline):** Composite Colombia EV & HEV Price Index (`ALL`)
     - **Layer 1 (Brand):** `BYD`, `Toyota`, `Mazda`, `Suzuki`, `Kia`, `Volvo`, `Renault`, `Nissan`, `Ford`, `Hyundai`, etc.
     - **Layer 2 (Model):** `Toyota | Corolla Cross`, `BYD | Seagull`, `BYD | Yuan Up`, `Mazda | CX-30`, `Kia | EV5`, etc.
     - **Layer 3 (Elementary Stratum):** Atomic `(Brand, Model, Powertrain, Condition, Age_Stratum)` cells.
     - **Official Parallel Sub-Indices:** Rollups by **Powertrain** (`BEV`, `PHEV`, `HEV`, plus `FULL_HEV` vs. `MHEV`) and **Condition** (`NEW` vs. `USED`).
3. **Companion Module (`DEP-VEH`):** Cross-sectional age-retention curves (`% of 0-km price retained at ages 1..5+`) and longitudinal `model_year` cohort trajectories.

---

## Repository Layout

```text
depreciacion_evs/
├── config/
│   ├── index_params.yml                # Econometric parameters, MAD thresholds, alpha_new split
│   └── scraper_config.yml              # MercadoLibre API & TuCarro polite rate limits
├── data/
│   ├── reference/vehicle_catalog.yml   # Canonical Colombian EV/PHEV/HEV/MHEV taxonomy (39 lines)
│   ├── raw/
│   │   ├── andemos/registrations_monthly.csv
│   │   ├── creg/fuel_prices_city.csv   # Official CREG historical Gasolina MC & ACPM prices
│   │   └── mercadolibre/snapshot_week=YYYY-Www/listings.parquet
│   ├── processed/listings_panel.parquet
│   └── public/                         # Peer-reviewable Gold CSV outputs
│       ├── index_levels.csv
│       ├── index_contributions.csv
│       ├── basket_weights.csv
│       ├── depreciation_curves.csv
│       ├── diagnostics_summary.csv
│       ├── cleaning_audit.csv
│       ├── fuel_prices_city.csv        # CREG Gasolina MC & ACPM city time series (2022+)
│       └── fuel_price_indices.csv      # 13-city & all-city fuel averages and Base=100 indices
├── docs/                               # GitHub Pages site (MkDocs Material + MathJax + Plotly)
│   ├── index.md                        # Overview & live interactive charts
│   ├── methodology.md                  # Full mathematical whitepaper
│   ├── explorer_brands_models.md       # Layer 1 (Brand) & Layer 2 (Model) interactive explorer
│   ├── depreciation.md                 # Age-retention & cohort depreciation curves
│   ├── fuel_prices_map.md              # Interactive CREG Gasolina & ACPM city map & time series
│   ├── data_dictionary.md              # CSV column definitions & replication steps
│   └── operations_guide.md             # Full step-by-step Personal PC setup & weekly runbook
├── scripts/
│   ├── run_weekly_update.ps1           # 1-command weekly scrape + build + test + push (Windows)
│   └── run_weekly_update.sh            # 1-command weekly scrape + build + test + push (macOS/Linux)
├── src/ev_index/                       # Python package & `ev-index` Typer CLI
└── tests/                              # Mathematical CPI axiom & entity-resolution test suite
```

---

## Step-by-Step Setup & Operation on a Personal PC

For complete details (including MercadoLibre OAuth setup, switching from demo seed data to your first live base week, and Windows Task Scheduler automation), see **[`docs/operations_guide.md`](docs/operations_guide.md)**.

### 1. Clone & Install Environment

Install [`uv`](https://docs.astral.sh/uv/getting-started/installation/) if you don't have it yet (`powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"` on Windows, or `curl -LsSf https://astral.sh/uv/install.sh | sh` on macOS/Linux), then run:

```powershell
git clone https://github.com/danielgvb/depreciacion_evs.git
cd depreciacion_evs

# Create Python 3.12 virtualenv and install package + test + docs tools
uv venv --python 3.12
uv pip install -e ".[dev,docs]"

# Activate virtualenv (Windows PowerShell)
.\.venv\Scripts\Activate.ps1
# (On macOS / Linux / Git Bash: source .venv/bin/activate)
```

### 2. Configure Collection Mode (Web Scraper or Official API)

- **Zero-Config Home Wi-Fi Mode (`--mode web`):** Requires no API keys; politely extracts public category listings from `carros.tucarro.com.co` (`MCO1744`).
- **Official MercadoLibre OAuth API Mode (`--mode api` or `--mode auto`):** Copy `.env.example` to `.env` and fill in `MELI_APP_ID` and `MELI_CLIENT_SECRET` from https://developers.mercadolibre.com.co/. `ev-index collect` loads `.env` automatically.

### 3. First Go-Live (Switching from Demonstration Seed to Real Data)

```powershell
# 1. Collect your first live weekly snapshot
ev-index collect --mode auto

# 2. Update base_period in config/index_params.yml to your first live week (e.g. "2026-W50")
#    (Note: ev-index build automatically ignores synthetic_seed partitions once live data exists;
#     you can also delete data/raw/mercadolibre/snapshot_week=2026-W4* once live.)

# 3. Import official monthly ANDEMOS / FENALCO-ANDI registrations
#    Accepts CSV columns: periodo,marca,linea,tecnologia,matriculas (or English equivalents)
ev-index ingest-andemos --from-csv path/to/andemos_monthly.csv
#    Or preview tables from a FENALCO-ANDI monthly PDF bulletin:
ev-index ingest-andemos --from-pdf path/to/boletin_automotor.pdf --pdf-out pdf_preview.csv
```

### 4. Weekly Update Routine (One Command or Step-by-Step)

Run the entire weekly collection, index rebuild, Plotly chart update, `pytest` verification, and Git push in **one command**:

```powershell
# Windows PowerShell (omit -Push if you want to inspect CSVs before pushing)
.\scripts\run_weekly_update.ps1 -Mode auto -Push
```

```bash
# macOS / Linux / Git Bash
bash scripts/run_weekly_update.sh auto --push
```

Or run each step individually:

```powershell
ev-index collect --mode auto   # 1. Collect weekly MCO1744 listings
ev-index build                 # 2. Clean panel & build multi-layer indices + depreciation CSVs
ev-index site                  # 3. Render interactive Plotly charts in docs/assets/charts/
pytest -v                      # 4. Run mathematical CPI axiom & schema tests
mkdocs serve                   # 5. Preview portal locally at http://127.0.0.1:8000
```

### 5. Enable GitHub Pages (One-Time Repo Setting)

1. Go to **Repository `Settings > Pages`** on GitHub.
2. Under **Build and deployment > Source**, select **GitHub Actions**.
3. Every push to `main` automatically deploys the interactive methodology whitepaper, charts, and CSV downloads via [`.github/workflows/publish_docs.yml`](.github/workflows/publish_docs.yml).

---

## Peer Review & Governance

We welcome peer review from economists, actuaries, data scientists, and automotive researchers:
- **Audit the Math:** Review [`docs/methodology.md`](docs/methodology.md) and [`tests/test_index_axioms.py`](tests/test_index_axioms.py), which verifies identity, proportionality, self-correcting imputation, exact multi-layer rollup consistency, and percentage-point contribution additivity.
- **Audit the Taxonomy:** Propose new electrified vehicle launches or regex disambiguation improvements in [`data/reference/vehicle_catalog.yml`](data/reference/vehicle_catalog.yml) via Pull Request.
- **Cite:** Metadata is provided in [`CITATION.cff`](CITATION.cff).

## Licenses

- **Code (`src/`, `tests/`, `scripts/`):** [MIT License](LICENSE)
- **Datasets & Methodology (`data/`, `docs/`):** [CC BY 4.0](LICENSE-DATA)

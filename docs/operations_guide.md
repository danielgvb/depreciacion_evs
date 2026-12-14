# Personal PC Setup & Weekly Operations Guide

This guide walks through setting up the repository on an unrestricted **personal PC** (Windows, macOS, or Linux), transitioning from the initial demonstration seed to live weekly Colombian EV & HEV data, and publishing updates to GitHub Pages.

---

## Step 1: Clone & Set Up Your Python Environment

1. **Install prerequisites** (if not already installed):
   - **Git:** https://git-scm.com/
   - **uv** (fast Python & virtualenv manager — installs Python 3.12+ automatically if needed):
     - **Windows (PowerShell):** `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
     - **macOS / Linux:** `curl -LsSf https://astral.sh/uv/install.sh | sh`

2. **Clone the repository and create your virtual environment:**

```powershell
# Clone the repo into a standard local folder (avoid OneDrive/Dropbox sync folders if possible)
git clone https://github.com/danielgvb/depreciacion_evs.git
cd depreciacion_evs

# Create a Python 3.12 virtual environment and install all dependencies
uv venv --python 3.12
uv pip install -e ".[dev,docs]"
```

3. **Activate the virtual environment:**
   - **Windows (PowerShell):**
     ```powershell
     .\.venv\Scripts\Activate.ps1
     ```
     *(If PowerShell warns about script execution policy, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.)*
   - **macOS / Linux / Git Bash:**
     ```bash
     source .venv/bin/activate
     ```

4. **Verify everything works out of the box:**
   ```bash
   pytest -v
   ev-index --help
   ```

---

## Step 2: Choose Your Weekly Data Collection Mode

remember that **TuCarro (`tucarro.com.co`)** and **MercadoLibre Motors (`carros.mercadolibre.com.co`)** share the exact same backend database (`MCO1744`). You can collect weekly listings using either mode:

### Option A — Home Residential Web Scraper (Zero API Keys Needed)
On a personal PC connected to home residential Wi-Fi, you can run the polite category directory collector immediately with zero setup:

```bash
ev-index collect --mode web
```

### Option B — Official MercadoLibre REST API (Recommended for Speed & Cloud Automation)
1. Sign in at https://developers.mercadolibre.com.co/ with a MercadoLibre Colombia account.
2. Click **Crear nueva aplicación**:
   - **Nombre:** `ColombiaEVIndex` (or similar unique name)
   - **Redirect URI:** `https://localhost:8080/`
   - **Scopes / Permisos:** Enable **Lectura (Read)**.
3. Copy `.env.example` to `.env` in the repository root (already ignored by `.gitignore`) and fill in your credentials:
   ```ini
   MELI_APP_ID=1234567890123456
   MELI_CLIENT_SECRET=your_client_secret_here
   # Optional if using Authorization Code + Refresh Token flow:
   MELI_REFRESH_TOKEN=
   MELI_ACCESS_TOKEN=
   ```
4. `ev-index collect --mode auto` (or `--mode api`) automatically reads `.env` on startup!

---

## Step 3: First Go-Live Checklist (Switching from Demo Seed to Real Data)

The repository ships with 10 synthetic demonstration weeks (`2026-W40` to `2026-W49`, tagged `source_adapter="synthetic_seed"`) so tests and charts render immediately on clone. When you are ready to start your official live series:

1. **Collect your first live weekly snapshot:**
   ```bash
   ev-index collect --mode auto
   ```
   This creates `data/raw/mercadolibre/snapshot_week=YYYY-Www/listings.parquet` (for example, `snapshot_week=2026-W50`).

2. **Remove the synthetic seed partitions and set your official `base_period`:**
   - Open `config/index_params.yml` and set `base_period` to your first live ISO week:
     ```yaml
     index_metadata:
       base_index_value: 100.0
       base_period: "2026-W50"  # <-- Set to your first live week
     ```
   - *(Note: `ev-index build` automatically filters out `synthetic_seed` rows whenever live data is present, and you can also delete `data/raw/mercadolibre/snapshot_week=2026-W4*` to keep only real partitions in Git.)*

3. **Load official monthly ANDEMOS / FENALCO-ANDI registrations:**
   - Download monthly EV/HEV/PHEV registration figures by brand and vehicle line from https://www.andemos.org/ (*Informes Interactivos*) or from the monthly **FENALCO-ANDI** *Informe del Sector Automotor* PDF bulletin.
   - To preview raw tables from a FENALCO-ANDI / ANDEMOS PDF bulletin:
     ```bash
     ev-index ingest-andemos --from-pdf path/to/informe_automotor.pdf --pdf-out pdf_preview.csv
     ```
   - Prepare a CSV using either English or Spanish column names:
     ```csv
     periodo,marca,linea,tecnologia,matriculas
     2026-11,Toyota,Corolla Cross,HEV,742
     2026-11,Mazda,CX-30,HEV,658
     2026-11,BYD,Yuan Up,BEV,505
     2026-11,BYD,Seagull,BEV,488
     2026-11,BYD,Song Plus DM-i,PHEV,275
     ```
   - Upsert into `data/raw/andemos/registrations_monthly.csv`:
     ```bash
     ev-index ingest-andemos --from-csv path/to/andemos_2026_11.csv
     ```
   - Once your verified historical months are loaded, delete any remaining rows where `source_status` is `seed_calibration` in `data/raw/andemos/registrations_monthly.csv`.

---

## Step 4: Ongoing Weekly Routine (One Command or Step-by-Step)

### One-Command Helper Scripts
From the repository root on your personal PC, you can run the entire weekly collection, index rebuild, chart generation, test suite, and optional Git push in a single command:

- **Windows (PowerShell):**
  ```powershell
  # Collect + build + charts + tests (no git push yet)
  .\scripts\run_weekly_update.ps1 -Mode auto

  # Collect + build + charts + tests + automatic git commit & push
  .\scripts\run_weekly_update.ps1 -Mode auto -Push
  ```
- **macOS / Linux / Git Bash:**
  ```bash
  bash scripts/run_weekly_update.sh auto
  # Or with automatic git commit & push:
  bash scripts/run_weekly_update.sh auto --push
  ```

### Manual Step-by-Step Commands
If you prefer running each stage interactively to inspect intermediate outputs:

```bash
# 1. Scrape/query this week's MercadoLibre / TuCarro listings
ev-index collect --mode auto

# 2. Clean panel & recompute multi-layer CPI indices, weights, and depreciation CSVs
ev-index build

# 3. Render updated interactive Plotly HTML charts for docs/
ev-index site

# 4. Run mathematical CPI axiom & schema tests
pytest -v

# 5. (Optional) Preview the peer-review portal locally at http://127.0.0.1:8000
mkdocs serve

# 6. Commit and push the weekly release so GitHub Pages updates automatically
git add data/ docs/assets/charts/ config/
git commit -m "data: weekly EV & HEV snapshot and IPC-VEH index update"
git push
```

---

## Step 5: Optional Local Weekly Scheduling on Your Personal PC

If you prefer running collection from your personal PC's residential IP (using `--mode web` or `--mode auto`) automatically once a week whenever your PC is awake:

### Windows Task Scheduler (PowerShell One-Liner)
Run this once in PowerShell (adjusting `$RepoDir` to where you cloned the repo) to schedule the weekly update every Monday at 09:00 AM:

```powershell
$RepoDir = "$HOME\Documents\GitHub\depreciacion_evs"
$Action = New-ScheduledTaskAction -Execute "powershell.exe" `
  -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$RepoDir\scripts\run_weekly_update.ps1`" -Mode auto -Push" `
  -WorkingDirectory $RepoDir
$Trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday -At 9:00AM
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable
Register-ScheduledTask -TaskName "ColombiaEVIndexWeekly" -Action $Action -Trigger $Trigger -Settings $Settings
```
*(Notice `-StartWhenAvailable`: if your personal PC is turned off Monday at 9:00 AM, Windows automatically runs the job the next time you turn your PC on!)*

---

## Step 6: Enable Public GitHub Pages Portal (One-Time Setup)

1. Open https://github.com/danielgvb/depreciacion_evs/settings/pages in your browser.
2. Under **Build and deployment > Source**, choose **GitHub Actions**.
3. Every time you push new weekly data to `main`, `.github/workflows/publish_docs.yml` automatically rebuilds and publishes the interactive methodology paper, charts, and CSV links at:
   **`https://danielgvb.github.io/depreciacion_evs/`**

---

## Step 7: Automated Monthly CREG Fuel Prices Job (Gasolina MC & ACPM)

The repository includes an automated GitHub Actions workflow (`.github/workflows/monthly_creg_fuel.yml`) scheduled for the **15th of every month at 12:00 UTC (07:00 America/Bogota)**:

1. Scrapes all published tables from [CREG — Precios de Combustibles Líquidos](https://creg.gov.co/publicaciones/15565/precios-de-combustibles-liquidos/).
2. Idempotently upserts `data/raw/creg/fuel_prices_city.csv` and rebuilds `data/public/fuel_prices_city.csv` and `data/public/fuel_price_indices.csv`.
3. Regenerates `docs/assets/charts/fuel_prices_explorer.html` and commits any changes to `main`, automatically triggering a GitHub Pages republish.

You can also run it locally or manually anytime via:

```bash
ev-index collect-fuel
```

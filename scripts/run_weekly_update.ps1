param(
    [ValidateSet("auto", "vendetunave", "api", "web")]
    [string]$Mode = "auto",
    [switch]$Push
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (Test-Path $VenvPython) {
    $Py = $VenvPython
} else {
    $Py = "python"
}

Write-Host "==> [1/4] Collecting weekly MercadoLibre / TuCarro snapshot (mode=$Mode)..." -ForegroundColor Cyan
& $Py -m ev_index.cli collect --mode $Mode

Write-Host "==> [2/4] Rebuilding Silver panel and Gold multi-layer index & depreciation CSVs..." -ForegroundColor Cyan
& $Py -m ev_index.cli build

Write-Host "==> [3/4] Rendering interactive Plotly charts for GitHub Pages..." -ForegroundColor Cyan
& $Py -m ev_index.cli site

Write-Host "==> [4/4] Running CPI mathematical axiom & pipeline verification tests..." -ForegroundColor Cyan
& $Py -m pytest -q

if ($Push) {
    Write-Host "==> Committing and pushing weekly snapshot & index release to GitHub..." -ForegroundColor Green
    git add data/raw/mercadolibre/ data/processed/ data/public/ docs/assets/charts/
    git diff --cached --quiet
    if ($LASTEXITCODE -ne 0) {
        $IsoWeek = & $Py -c "from ev_index.ingest.mercadolibre_api import current_iso_week; print(current_iso_week())"
        git commit -m "data($IsoWeek): weekly EV & HEV snapshot and IPC-VEH index update"
        git push
        Write-Host "==> Push complete! GitHub Pages will deploy automatically." -ForegroundColor Green
    } else {
        Write-Host "==> No data changes detected to commit." -ForegroundColor Yellow
    }
} else {
    Write-Host "==> Done! Review data/public/*.csv or run with -Push to commit and push." -ForegroundColor Green
}

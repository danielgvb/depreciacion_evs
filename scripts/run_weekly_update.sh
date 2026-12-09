#!/usr/bin/env bash
set -euo pipefail

MODE="${1:-auto}"
PUSH_FLAG="${2:-}"

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

if [[ -x ".venv/bin/python" ]]; then
  PY=".venv/bin/python"
elif [[ -x ".venv/Scripts/python.exe" ]]; then
  PY=".venv/Scripts/python.exe"
else
  PY="python3"
fi

echo "==> [1/4] Collecting weekly MercadoLibre / TuCarro snapshot (mode=${MODE})..."
"$PY" -m ev_index.cli collect --mode "$MODE"

echo "==> [2/4] Rebuilding Silver panel and Gold multi-layer index & depreciation CSVs..."
"$PY" -m ev_index.cli build

echo "==> [3/4] Rendering interactive Plotly charts for GitHub Pages..."
"$PY" -m ev_index.cli site

echo "==> [4/4] Running CPI mathematical axiom & pipeline verification tests..."
"$PY" -m pytest -q

if [[ "$PUSH_FLAG" == "--push" ]]; then
  git add data/raw/mercadolibre/ data/processed/ data/public/ docs/assets/charts/
  if ! git diff --cached --quiet; then
    ISO_WEEK="$("$PY" -c "from ev_index.ingest.mercadolibre_api import current_iso_week; print(current_iso_week())")"
    git commit -m "data(${ISO_WEEK}): weekly EV & HEV snapshot and IPC-VEH index update"
    git push
    echo "==> Push complete! GitHub Pages will deploy automatically."
  else
    echo "==> No data changes detected to commit."
  fi
else
  echo "==> Done! Review data/public/*.csv or pass --push to commit and push."
fi

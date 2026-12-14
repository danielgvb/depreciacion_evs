"""Generate the interactive CREG Gasolina & ACPM city map and time-series explorer."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.graph_objects as go

from ev_index.ingest.creg_fuel import CITY_METADATA, TOP_13_CITIES

_PLOTLY_CDN = "https://cdn.plot.ly/plotly-2.35.2.min.js"


def _build_explorer_payload(city_df: pd.DataFrame) -> dict[str, Any]:
    """Serialize the clean city-level fuel panel into a compact JSON payload for the browser."""
    df = city_df.copy()
    df["effective_date"] = df["effective_date"].astype(str)
    df = df.sort_values(["effective_date", "city"]).reset_index(drop=True)

    # Order cities: official 13 main cities first, then additional cities alphabetically
    seen_cities = list(dict.fromkeys(df["city"].tolist()))
    ordered_cities = sorted(
        seen_cities,
        key=lambda c: (CITY_METADATA.get(c, {}).get("order", 999), c),
    )

    cities_meta = []
    for c in ordered_cities:
        meta = CITY_METADATA.get(c, {})
        sub = df[df["city"] == c].iloc[-1]
        cities_meta.append(
            {
                "city": c,
                "department": str(meta.get("department", sub.get("department", "Colombia"))),
                "lat": float(meta["lat"]) if "lat" in meta else (
                    float(sub["lat"]) if pd.notna(sub.get("lat")) else None
                ),
                "lon": float(meta["lon"]) if "lon" in meta else (
                    float(sub["lon"]) if pd.notna(sub.get("lon")) else None
                ),
                "is_top13": bool(meta.get("is_top13_city", bool(sub.get("is_top13_city", False)))),
            }
        )

    dates = sorted(df["effective_date"].unique().tolist())

    # Compact records array: [date, city, gas, acpm]
    records = []
    for row in df.itertuples(index=False):
        gas = None if pd.isna(row.gasolina_cop_gal) else round(float(row.gasolina_cop_gal), 2)
        acpm = None if pd.isna(row.acpm_cop_gal) else round(float(row.acpm_cop_gal), 2)
        records.append([str(row.effective_date), str(row.city), gas, acpm])

    return {
        "dates": dates,
        "top13": [c for c in TOP_13_CITIES if c in seen_cities],
        "cities": cities_meta,
        "records": records,
    }


_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Colombia Fuel Prices Explorer — Gasolina MC &amp; ACPM (CREG)</title>
<script src="__PLOTLY_CDN__"></script>
<style>
  :root {
    --bg: #f8fafc;
    --card: #ffffff;
    --border: #e2e8f0;
    --text: #0f172a;
    --muted: #475569;
    --teal: #0f766e;
    --teal-soft: #ccfbf1;
    --blue: #1d4ed8;
    --amber: #d97706;
    --crimson: #be123c;
    --radius: 10px;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    padding: 14px;
    font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: var(--bg);
    color: var(--text);
    font-size: 13.5px;
    line-height: 1.45;
  }
  .shell {
    max-width: 1320px;
    margin: 0 auto;
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .card {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 14px 16px;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
  }
  .controls-bar {
    display: flex;
    flex-wrap: wrap;
    gap: 12px 18px;
    align-items: center;
    justify-content: space-between;
  }
  .control-group {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
  }
  .control-label {
    font-weight: 600;
    font-size: 12px;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted);
    margin-right: 4px;
  }
  .btn {
    border: 1px solid #cbd5e1;
    background: #fff;
    color: var(--text);
    padding: 5px 10px;
    border-radius: 6px;
    font-size: 12.5px;
    font-weight: 500;
    cursor: pointer;
    transition: all 0.12s ease;
  }
  .btn:hover { border-color: var(--teal); color: var(--teal); }
  .btn.active {
    background: var(--teal);
    border-color: var(--teal);
    color: #fff;
  }
  .btn-secondary {
    background: #f1f5f9;
    border-color: #cbd5e1;
  }
  .btn-download {
    background: #0f172a;
    border-color: #0f172a;
    color: #fff;
  }
  .btn-download:hover {
    background: #1e293b;
    color: #fff;
  }
  select {
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 5px 8px;
    font-size: 12.5px;
    background: #fff;
    color: var(--text);
  }
  .city-panel-header {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 10px;
  }
  .city-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(156px, 1fr));
    gap: 6px 8px;
  }
  .city-chip {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 5px 8px;
    border: 1px solid var(--border);
    border-radius: 7px;
    background: #f8fafc;
    cursor: pointer;
    user-select: none;
    transition: border-color 0.12s ease, background 0.12s ease;
  }
  .city-chip:hover { border-color: var(--teal); }
  .city-chip.checked {
    background: #f0fdfa;
    border-color: #14b8a6;
  }
  .city-chip input {
    accent-color: var(--teal);
    cursor: pointer;
    margin: 0;
  }
  .city-name {
    font-weight: 500;
    font-size: 12.5px;
    flex: 1;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .badge-13 {
    font-size: 10px;
    font-weight: 700;
    padding: 1px 5px;
    border-radius: 999px;
    background: var(--teal-soft);
    color: #115e59;
  }
  .kpi-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
    gap: 12px;
  }
  .kpi-card {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 12px 14px;
    border-left: 4px solid var(--teal);
  }
  .kpi-card.acpm { border-left-color: var(--amber); }
  .kpi-card.spread { border-left-color: var(--blue); }
  .kpi-card.meta { border-left-color: #334155; }
  .kpi-title {
    font-size: 11.5px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted);
  }
  .kpi-value {
    font-size: 22px;
    font-weight: 700;
    margin: 4px 0 2px;
    color: var(--text);
  }
  .kpi-sub {
    font-size: 12px;
    color: var(--muted);
  }
  .charts-grid {
    display: grid;
    grid-template-columns: minmax(0, 1.55fr) minmax(300px, 1fr);
    gap: 14px;
  }
  @media (max-width: 960px) {
    .charts-grid {
      grid-template-columns: 1fr;
    }
  }
  .chart-header {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 6px;
  }
  .chart-title {
    font-weight: 700;
    font-size: 14.5px;
    color: var(--text);
  }
  .chart-sub {
    font-size: 12px;
    color: var(--muted);
  }
  .plot-box {
    width: 100%;
    height: 455px;
  }
  .table-wrap {
    overflow-x: auto;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    font-size: 12.5px;
  }
  th, td {
    padding: 7px 10px;
    border-bottom: 1px solid var(--border);
    text-align: right;
    white-space: nowrap;
  }
  th {
    background: #f8fafc;
    color: var(--muted);
    font-weight: 600;
    font-size: 11.5px;
    text-transform: uppercase;
    letter-spacing: 0.03em;
    cursor: pointer;
    user-select: none;
  }
  th:first-child, td:first-child,
  th:nth-child(2), td:nth-child(2) {
    text-align: left;
  }
  tr.avg-row {
    background: #f0fdfa;
    font-weight: 700;
  }
  tr.unselected-row {
    opacity: 0.52;
  }
  .empty-banner {
    display: none;
    padding: 16px;
    border-radius: 8px;
    background: #fffbeb;
    border: 1px solid #fcd34d;
    color: #92400e;
    font-weight: 500;
    text-align: center;
  }
</style>
</head>
<body>
<div class="shell">

  <!-- Top Controls -->
  <div class="card controls-bar">
    <div class="control-group">
      <span class="control-label">Fuel</span>
      <button class="btn active" data-fuel="both">Both (Gasolina &amp; ACPM)</button>
      <button class="btn" data-fuel="acpm">ACPM (Diesel)</button>
      <button class="btn" data-fuel="gasolina">Gasolina MC</button>
    </div>

    <div class="control-group">
      <span class="control-label">Scale</span>
      <button class="btn active" data-scale="cop">Price (COP / gal)</button>
      <button class="btn" data-scale="index">Index (Base = 100)</button>
    </div>

    <div class="control-group">
      <span class="control-label">Window</span>
      <button class="btn active" data-window="all">All History</button>
      <button class="btn" data-window="24m">Last 24M</button>
      <button class="btn" data-window="12m">Last 12M</button>
    </div>

    <div class="control-group">
      <label style="display:flex;align-items:center;gap:6px;cursor:pointer;font-weight:500;">
        <input type="checkbox" id="toggleCityLines" checked style="accent-color:#0f766e;" />
        Show individual city lines
      </label>
      <button class="btn btn-download" id="btnDownloadCsv" title="Download the selected cities average time series as CSV">
        Export Filtered CSV
      </button>
    </div>
  </div>

  <!-- City Filter Panel -->
  <div class="card">
    <div class="city-panel-header">
      <div>
        <strong>City Filter (<span id="selectedCount">13</span> selected)</strong>
        <span class="chart-sub"> — Check/uncheck any cities below (or click markers on the map) to recompute the dynamic average in real time.</span>
      </div>
      <div class="control-group">
        <button class="btn btn-secondary" id="presetTop13">13 Main Cities (CREG)</button>
        <button class="btn btn-secondary" id="presetAll">All 18 Cities</button>
        <button class="btn btn-secondary" id="presetTop5">Top 5 Metro</button>
        <button class="btn btn-secondary" id="presetBorder">Border (Cúcuta &amp; Pasto)</button>
        <button class="btn btn-secondary" id="presetClear">Clear</button>
      </div>
    </div>
    <div class="city-grid" id="cityCheckboxes"></div>
  </div>

  <div class="empty-banner" id="emptyBanner">
    Select at least one city above (or click <strong>13 Main Cities (CREG)</strong>) to render the time series and average.
  </div>

  <!-- Dynamic KPIs -->
  <div class="kpi-grid" id="kpiSection">
    <div class="kpi-card">
      <div class="kpi-title">Avg Gasolina MC (<span id="kpiGasLabel">13 cities</span>)</div>
      <div class="kpi-value" id="kpiGasVal">—</div>
      <div class="kpi-sub" id="kpiGasSub">—</div>
    </div>
    <div class="kpi-card acpm">
      <div class="kpi-title">Avg ACPM / Diesel (<span id="kpiAcpmLabel">13 cities</span>)</div>
      <div class="kpi-value" id="kpiAcpmVal">—</div>
      <div class="kpi-sub" id="kpiAcpmSub">—</div>
    </div>
    <div class="kpi-card spread">
      <div class="kpi-title">Gasolina − ACPM Spread</div>
      <div class="kpi-value" id="kpiSpreadVal">—</div>
      <div class="kpi-sub" id="kpiSpreadSub">—</div>
    </div>
    <div class="kpi-card meta">
      <div class="kpi-title">Latest CREG Vigencia</div>
      <div class="kpi-value" id="kpiDateVal">—</div>
      <div class="kpi-sub" id="kpiDateSub">—</div>
    </div>
  </div>

  <!-- Time-Series + Colombia City Map -->
  <div class="charts-grid" id="chartsSection">
    <div class="card">
      <div class="chart-header">
        <div>
          <div class="chart-title" id="tsTitle">Time Series — Selected Cities Average &amp; Individual Trajectories</div>
          <div class="chart-sub" id="tsSubtitle">Bold lines show the equal-weighted average of checked cities on each CREG effective date.</div>
        </div>
      </div>
      <div id="tsPlot" class="plot-box"></div>
    </div>

    <div class="card">
      <div class="chart-header">
        <div>
          <div class="chart-title">Colombia City Fuel Price Map</div>
          <div class="chart-sub">Click a city marker to toggle it in the filter.</div>
        </div>
        <div class="control-group">
          <select id="mapFuelSelect" aria-label="Map Fuel">
            <option value="acpm" selected>Map: ACPM ($/gal)</option>
            <option value="gasolina">Map: Gasolina ($/gal)</option>
            <option value="spread">Map: Spread ($/gal)</option>
          </select>
          <select id="mapDateSelect" aria-label="Map Effective Date"></select>
        </div>
      </div>
      <div id="mapPlot" class="plot-box"></div>
    </div>
  </div>

  <!-- City Comparison Table -->
  <div class="card" id="tableSection">
    <div class="chart-header">
      <div>
        <div class="chart-title">City Breakdown — <span id="tableDateLabel">Latest Vigencia</span></div>
        <div class="chart-sub">Prices in COP per gallon. Top row shows the live average of currently selected cities.</div>
      </div>
    </div>
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>City</th>
            <th>Basket</th>
            <th>Gasolina MC ($/gal)</th>
            <th>ACPM ($/gal)</th>
            <th>Spread ($/gal)</th>
            <th>Gasolina Index</th>
            <th>ACPM Index</th>
          </tr>
        </thead>
        <tbody id="cityTableBody"></tbody>
      </table>
    </div>
  </div>

</div>

<script>
const FUEL_DATA = __FUEL_DATA_JSON__;

const PALETTE = [
  "#0f766e", "#1d4ed8", "#d97706", "#be123c", "#7c3aed", "#047857",
  "#0369a1", "#b45309", "#9333ea", "#0d9488", "#2563eb", "#c2410c",
  "#db2777", "#4f46e5", "#15803d", "#ca8a04", "#0284c7", "#64748b"
];

const state = {
  selectedCities: new Set(FUEL_DATA.top13),
  fuel: "both",       // "both" | "acpm" | "gasolina"
  scale: "cop",       // "cop" | "index"
  window: "all",      // "all" | "24m" | "12m"
  showCityLines: true,
  mapFuel: "acpm",    // "acpm" | "gasolina" | "spread"
  mapDate: FUEL_DATA.dates[FUEL_DATA.dates.length - 1],
};

// Index data by date -> city -> {gas, acpm}
const byDate = new Map();
const byCity = new Map();
for (const [dt, city, gas, acpm] of FUEL_DATA.records) {
  if (!byDate.has(dt)) byDate.set(dt, new Map());
  byDate.get(dt).set(city, { gas, acpm });
  if (!byCity.has(city)) byCity.set(city, new Map());
  byCity.get(city).set(dt, { gas, acpm });
}

const cityMetaMap = new Map(FUEL_DATA.cities.map((c, idx) => [c.city, { ...c, color: PALETTE[idx % PALETTE.length] }]));

function fmtCOP(v) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return "$" + Math.round(v).toLocaleString("en-US");
}

function fmtPct(v) {
  if (v === null || v === undefined || Number.isNaN(v)) return "n/a";
  const sign = v >= 0 ? "+" : "";
  return `${sign}${v.toFixed(1)}%`;
}

function getFilteredDates() {
  const allDates = FUEL_DATA.dates;
  if (state.window === "all" || allDates.length === 0) return allDates;
  const latest = new Date(allDates[allDates.length - 1] + "T00:00:00Z");
  const months = state.window === "12m" ? 12 : 24;
  const cutoff = new Date(latest);
  cutoff.setUTCMonth(cutoff.getUTCMonth() - months);
  const cutoffIso = cutoff.toISOString().slice(0, 10);
  const filtered = allDates.filter(d => d >= cutoffIso);
  return filtered.length ? filtered : allDates;
}

function getSelectionLabel() {
  const n = state.selectedCities.size;
  const isExactTop13 =
    n === FUEL_DATA.top13.length &&
    FUEL_DATA.top13.every(c => state.selectedCities.has(c));
  if (isExactTop13) return "13 Main Cities";
  if (n === FUEL_DATA.cities.length) return `All ${n} Cities`;
  if (n === 1) return Array.from(state.selectedCities)[0];
  return `${n} Selected Cities`;
}

function computeAverageSeries(dates, selectedSet) {
  const rows = [];
  for (const dt of dates) {
    const dayMap = byDate.get(dt);
    if (!dayMap) continue;
    let gSum = 0, gCnt = 0, aSum = 0, aCnt = 0;
    for (const c of selectedSet) {
      const rec = dayMap.get(c);
      if (!rec) continue;
      if (rec.gas !== null && rec.gas !== undefined) { gSum += rec.gas; gCnt += 1; }
      if (rec.acpm !== null && rec.acpm !== undefined) { aSum += rec.acpm; aCnt += 1; }
    }
    if (gCnt === 0 && aCnt === 0) continue;
    rows.push({
      date: dt,
      nCities: Math.max(gCnt, aCnt),
      gas: gCnt > 0 ? gSum / gCnt : null,
      acpm: aCnt > 0 ? aSum / aCnt : null,
    });
  }
  const baseGas = rows.find(r => r.gas !== null)?.gas ?? null;
  const baseAcpm = rows.find(r => r.acpm !== null)?.acpm ?? null;
  for (const r of rows) {
    r.gasIdx = (r.gas !== null && baseGas) ? (r.gas / baseGas) * 100 : null;
    r.acpmIdx = (r.acpm !== null && baseAcpm) ? (r.acpm / baseAcpm) * 100 : null;
    r.spread = (r.gas !== null && r.acpm !== null) ? (r.gas - r.acpm) : null;
  }
  return rows;
}

function findPriorObservation(series, daysBack) {
  if (series.length < 2) return null;
  const latest = series[series.length - 1];
  const latestMs = Date.parse(latest.date + "T00:00:00Z");
  const targetMs = latestMs - daysBack * 86400000;
  let best = null;
  let bestDiff = Infinity;
  for (let i = 0; i < series.length - 1; i++) {
    const ms = Date.parse(series[i].date + "T00:00:00Z");
    if (latestMs - ms < (daysBack - 65) * 86400000) continue;
    const diff = Math.abs(ms - targetMs);
    if (diff < bestDiff && diff <= 70 * 86400000) {
      bestDiff = diff;
      best = series[i];
    }
  }
  return best;
}

function buildCityCheckboxes() {
  const container = document.getElementById("cityCheckboxes");
  container.innerHTML = "";
  for (const meta of FUEL_DATA.cities) {
    const checked = state.selectedCities.has(meta.city);
    const label = document.createElement("label");
    label.className = "city-chip" + (checked ? " checked" : "");
    label.dataset.city = meta.city;

    const input = document.createElement("input");
    input.type = "checkbox";
    input.checked = checked;
    input.addEventListener("change", () => {
      if (input.checked) state.selectedCities.add(meta.city);
      else state.selectedCities.delete(meta.city);
      syncCheckboxClasses();
      renderAll();
    });

    const nameSpan = document.createElement("span");
    nameSpan.className = "city-name";
    nameSpan.textContent = meta.city;

    label.appendChild(input);
    label.appendChild(nameSpan);
    if (meta.is_top13) {
      const badge = document.createElement("span");
      badge.className = "badge-13";
      badge.textContent = "13";
      badge.title = "Official CREG 13 Main Cities basket";
      label.appendChild(badge);
    }
    container.appendChild(label);
  }
}

function syncCheckboxClasses() {
  document.querySelectorAll(".city-chip").forEach(el => {
    const c = el.dataset.city;
    const isChecked = state.selectedCities.has(c);
    el.classList.toggle("checked", isChecked);
    const inp = el.querySelector("input");
    if (inp) inp.checked = isChecked;
  });
  document.getElementById("selectedCount").textContent = String(state.selectedCities.size);
}

function populateMapDates() {
  const sel = document.getElementById("mapDateSelect");
  sel.innerHTML = "";
  const reversed = [...FUEL_DATA.dates].reverse();
  for (const dt of reversed) {
    const opt = document.createElement("option");
    opt.value = dt;
    opt.textContent = "Vigencia: " + dt;
    sel.appendChild(opt);
  }
  sel.value = state.mapDate;
}

function renderKPIs(fullAvgSeries) {
  const label = getSelectionLabel();
  document.getElementById("kpiGasLabel").textContent = label;
  document.getElementById("kpiAcpmLabel").textContent = label;

  if (!fullAvgSeries.length) return;
  const latest = fullAvgSeries[fullAvgSeries.length - 1];
  const prev = fullAvgSeries.length >= 2 ? fullAvgSeries[fullAvgSeries.length - 2] : null;
  const yoy = findPriorObservation(fullAvgSeries, 365);

  const gasMom = (prev && prev.gas) ? ((latest.gas / prev.gas) - 1) * 100 : null;
  const gasYoy = (yoy && yoy.gas) ? ((latest.gas / yoy.gas) - 1) * 100 : null;
  const acpmMom = (prev && prev.acpm) ? ((latest.acpm / prev.acpm) - 1) * 100 : null;
  const acpmYoy = (yoy && yoy.acpm) ? ((latest.acpm / yoy.acpm) - 1) * 100 : null;

  document.getElementById("kpiGasVal").textContent = fmtCOP(latest.gas) + " /gal";
  document.getElementById("kpiGasSub").textContent =
    `vs prev: ${fmtPct(gasMom)} · YoY: ${fmtPct(gasYoy)} · Index: ${latest.gasIdx ? latest.gasIdx.toFixed(1) : "—"}`;

  document.getElementById("kpiAcpmVal").textContent = fmtCOP(latest.acpm) + " /gal";
  document.getElementById("kpiAcpmSub").textContent =
    `vs prev: ${fmtPct(acpmMom)} · YoY: ${fmtPct(acpmYoy)} · Index: ${latest.acpmIdx ? latest.acpmIdx.toFixed(1) : "—"}`;

  document.getElementById("kpiSpreadVal").textContent = fmtCOP(latest.spread) + " /gal";
  const ratio = (latest.gas && latest.acpm) ? ((latest.gas / latest.acpm - 1) * 100).toFixed(1) : "—";
  document.getElementById("kpiSpreadSub").textContent = `Gasolina is +${ratio}% above ACPM`;

  document.getElementById("kpiDateVal").textContent = latest.date;
  document.getElementById("kpiDateSub").textContent =
    `${latest.nCities} of ${state.selectedCities.size} selected cities reported · ${FUEL_DATA.dates.length} CREG releases`;
}

function renderTimeSeries(dates, avgSeries) {
  const traces = [];
  const selLabel = getSelectionLabel();
  const isIdx = state.scale === "index";
  const showGas = state.fuel === "both" || state.fuel === "gasolina";
  const showAcpm = state.fuel === "both" || state.fuel === "acpm";

  // 1. Optional individual city lines (drawn behind bold averages)
  if (state.showCityLines) {
    const selectedOrdered = FUEL_DATA.cities
      .map(c => c.city)
      .filter(c => state.selectedCities.has(c));

    for (const city of selectedOrdered) {
      const cmap = byCity.get(city);
      const color = cityMetaMap.get(city)?.color || "#64748b";
      const xs = [];
      const yGas = [];
      const yAcpm = [];
      for (const dt of dates) {
        const rec = cmap?.get(dt);
        if (!rec) continue;
        xs.push(dt);
        yGas.push(rec.gas);
        yAcpm.push(rec.acpm);
      }
      if (!xs.length) continue;

      const baseG = yGas.find(v => v !== null && v !== undefined);
      const baseA = yAcpm.find(v => v !== null && v !== undefined);

      if (showAcpm) {
        traces.push({
          x: xs,
          y: isIdx ? yAcpm.map(v => (v !== null && baseA ? (v / baseA) * 100 : null)) : yAcpm,
          type: "scatter",
          mode: "lines",
          name: state.fuel === "both" ? `${city} (ACPM)` : city,
          line: {
            width: selectedOrdered.length <= 4 ? 2.0 : 1.15,
            color: color,
            dash: state.fuel === "both" ? "dot" : "solid",
          },
          opacity: selectedOrdered.length <= 4 ? 0.85 : 0.42,
          hovertemplate: isIdx
            ? `<b>${city} (ACPM)</b>: %{y:.1f}<extra></extra>`
            : `<b>${city} (ACPM)</b>: $%{y:,.0f}/gal<extra></extra>`,
          legendgroup: "cities",
          showlegend: selectedOrdered.length <= 8,
        });
      }

      if (showGas) {
        traces.push({
          x: xs,
          y: isIdx ? yGas.map(v => (v !== null && baseG ? (v / baseG) * 100 : null)) : yGas,
          type: "scatter",
          mode: "lines",
          name: state.fuel === "both" ? `${city} (Gasolina)` : city,
          line: {
            width: selectedOrdered.length <= 4 ? 2.0 : 1.15,
            color: color,
          },
          opacity: selectedOrdered.length <= 4 ? 0.85 : 0.42,
          hovertemplate: isIdx
            ? `<b>${city} (Gasolina)</b>: %{y:.1f}<extra></extra>`
            : `<b>${city} (Gasolina)</b>: $%{y:,.0f}/gal<extra></extra>`,
          legendgroup: "cities",
          showlegend: selectedOrdered.length <= 8 && state.fuel !== "both",
        });
      }
    }
  }

  // 2. Bold Dynamic Average traces (drawn on top)
  const avgX = avgSeries.map(r => r.date);
  if (showGas) {
    traces.push({
      x: avgX,
      y: avgSeries.map(r => (isIdx ? r.gasIdx : r.gas)),
      type: "scatter",
      mode: "lines+markers",
      name: `Avg Gasolina MC (${selLabel})`,
      line: { width: 3.6, color: "#0f766e" },
      marker: { size: 5, color: "#0f766e" },
      hovertemplate: isIdx
        ? `<b>Avg Gasolina (${selLabel})</b>: %{y:.2f}<extra></extra>`
        : `<b>Avg Gasolina (${selLabel})</b>: $%{y:,.0f}/gal<extra></extra>`,
    });
  }
  if (showAcpm) {
    traces.push({
      x: avgX,
      y: avgSeries.map(r => (isIdx ? r.acpmIdx : r.acpm)),
      type: "scatter",
      mode: "lines+markers",
      name: `Avg ACPM (${selLabel})`,
      line: { width: 3.6, color: "#d97706" },
      marker: { size: 5, color: "#d97706" },
      hovertemplate: isIdx
        ? `<b>Avg ACPM (${selLabel})</b>: %{y:.2f}<extra></extra>`
        : `<b>Avg ACPM (${selLabel})</b>: $%{y:,.0f}/gal<extra></extra>`,
    });
  }

  const baseDate = avgX.length ? avgX[0] : "";
  document.getElementById("tsTitle").textContent =
    `Fuel Price Time Series — Average of ${selLabel}` + (isIdx ? ` (Base = 100 at ${baseDate})` : " (COP / gal)");

  const layout = {
    template: "plotly_white",
    margin: { l: 64, r: 20, t: 16, b: 48 },
    hovermode: "x unified",
    font: { family: "Inter, -apple-system, Segoe UI, Roboto, sans-serif", size: 12.5 },
    legend: { orientation: "h", yanchor: "bottom", y: 1.02, xanchor: "left", x: 0 },
    xaxis: {
      title: "CREG Effective Date (Vigencia)",
      rangeslider: { visible: false },
      gridcolor: "#f1f5f9",
    },
    yaxis: {
      title: isIdx ? `Price Index (${baseDate} = 100)` : "Price (COP / Gallon)",
      tickprefix: isIdx ? "" : "$",
      tickformat: isIdx ? ".1f" : ",.0f",
      gridcolor: "#f1f5f9",
    },
  };

  Plotly.react("tsPlot", traces, layout, { displaylogo: false, responsive: true });
}

function renderColombiaMap() {
  const dt = state.mapDate;
  const dayMap = byDate.get(dt) || new Map();

  // Compute value for each city that has coordinates & data on dt
  const selLats = [], selLons = [], selVals = [], selTexts = [], selCities = [], selLabels = [];
  const unselLats = [], unselLons = [], unselTexts = [], unselCities = [];

  for (const meta of FUEL_DATA.cities) {
    if (meta.lat === null || meta.lon === null) continue;
    const rec = dayMap.get(meta.city);
    if (!rec) continue;
    let val = null;
    if (state.mapFuel === "acpm") val = rec.acpm;
    else if (state.mapFuel === "gasolina") val = rec.gas;
    else val = (rec.gas !== null && rec.acpm !== null) ? (rec.gas - rec.acpm) : null;
    if (val === null) continue;

    const hover =
      `<b>${meta.city}</b> (${meta.department})<br>` +
      `Vigencia: ${dt}<br>` +
      `Gasolina MC: ${fmtCOP(rec.gas)}/gal<br>` +
      `ACPM: ${fmtCOP(rec.acpm)}/gal<br>` +
      `Spread: ${fmtCOP(rec.gas - rec.acpm)}/gal<br>` +
      `<i>Click to ${state.selectedCities.has(meta.city) ? "exclude" : "include"}</i>`;

    if (state.selectedCities.has(meta.city)) {
      selLats.push(meta.lat);
      selLons.push(meta.lon);
      selVals.push(val);
      selTexts.push(hover);
      selCities.push(meta.city);
      selLabels.push(meta.city);
    } else {
      unselLats.push(meta.lat);
      unselLons.push(meta.lon);
      unselTexts.push(hover);
      unselCities.push(meta.city);
    }
  }

  const metricTitle =
    state.mapFuel === "acpm" ? "ACPM ($/gal)" :
    state.mapFuel === "gasolina" ? "Gasolina ($/gal)" : "Spread ($/gal)";

  const traces = [];
  if (unselLats.length) {
    traces.push({
      type: "scattergeo",
      mode: "markers",
      name: "Unselected",
      lat: unselLats,
      lon: unselLons,
      customdata: unselCities,
      hovertext: unselTexts,
      hoverinfo: "text",
      marker: {
        size: 9,
        color: "#cbd5e1",
        line: { width: 1, color: "#64748b" },
        opacity: 0.75,
      },
      showlegend: false,
    });
  }

  traces.push({
    type: "scattergeo",
    mode: "markers+text",
    name: "Selected",
    lat: selLats,
    lon: selLons,
    text: selLabels,
    textposition: "top center",
    textfont: { size: 10.5, color: "#0f172a" },
    customdata: selCities,
    hovertext: selTexts,
    hoverinfo: "text",
    marker: {
      size: 14,
      color: selVals,
      colorscale: state.mapFuel === "acpm" ? "YlOrRd" : "Teal",
      showscale: true,
      colorbar: {
        title: { text: metricTitle, side: "right", font: { size: 11 } },
        thickness: 12,
        len: 0.72,
        tickprefix: "$",
        tickformat: ",.0f",
      },
      line: { width: 1.5, color: "#0f172a" },
    },
    showlegend: false,
  });

  const layout = {
    margin: { l: 4, r: 4, t: 6, b: 6 },
    geo: {
      scope: "south america",
      resolution: 50,
      showland: true,
      landcolor: "#f1f5f9",
      showcountries: true,
      countrycolor: "#94a3b8",
      showocean: true,
      oceancolor: "#e0f2fe",
      showlakes: true,
      lakecolor: "#e0f2fe",
      showrivers: true,
      rivercolor: "#bae6fd",
      lonaxis: { range: [-79.2, -67.0] },
      lataxis: { range: [-1.2, 12.8] },
    },
    font: { family: "Inter, -apple-system, Segoe UI, Roboto, sans-serif", size: 12 },
  };

  const mapEl = document.getElementById("mapPlot");
  Plotly.react(mapEl, traces, layout, { displaylogo: false, responsive: true });

  if (!mapEl._clickBound) {
    mapEl.on("plotly_click", ev => {
      const city = ev?.points?.[0]?.customdata;
      if (!city) return;
      if (state.selectedCities.has(city)) state.selectedCities.delete(city);
      else state.selectedCities.add(city);
      syncCheckboxClasses();
      renderAll();
    });
    mapEl._clickBound = true;
  }
}

function renderTable(dates) {
  const dt = state.mapDate;
  document.getElementById("tableDateLabel").textContent = `Vigencia ${dt}`;
  const dayMap = byDate.get(dt) || new Map();
  const baseDate = dates[0];
  const tbody = document.getElementById("cityTableBody");
  tbody.innerHTML = "";

  // Selected average summary row at top
  let gSum = 0, gCnt = 0, aSum = 0, aCnt = 0;
  let gBaseSum = 0, gBaseCnt = 0, aBaseSum = 0, aBaseCnt = 0;
  const baseDayMap = byDate.get(baseDate) || new Map();

  for (const c of state.selectedCities) {
    const r = dayMap.get(c);
    if (r?.gas != null) { gSum += r.gas; gCnt++; }
    if (r?.acpm != null) { aSum += r.acpm; aCnt++; }
    const rb = baseDayMap.get(c);
    if (rb?.gas != null) { gBaseSum += rb.gas; gBaseCnt++; }
    if (rb?.acpm != null) { aBaseSum += rb.acpm; aBaseCnt++; }
  }
  const avgG = gCnt ? gSum / gCnt : null;
  const avgA = aCnt ? aSum / aCnt : null;
  const baseAvgG = gBaseCnt ? gBaseSum / gBaseCnt : null;
  const baseAvgA = aBaseCnt ? aBaseSum / aBaseCnt : null;

  const avgTr = document.createElement("tr");
  avgTr.className = "avg-row";
  avgTr.innerHTML = `
    <td>Average (${getSelectionLabel()})</td>
    <td>${gCnt} reported</td>
    <td>${fmtCOP(avgG)}</td>
    <td>${fmtCOP(avgA)}</td>
    <td>${avgG !== null && avgA !== null ? fmtCOP(avgG - avgA) : "—"}</td>
    <td>${avgG && baseAvgG ? ((avgG / baseAvgG) * 100).toFixed(1) : "—"}</td>
    <td>${avgA && baseAvgA ? ((avgA / baseAvgA) * 100).toFixed(1) : "—"}</td>
  `;
  tbody.appendChild(avgTr);

  // Per-city rows
  for (const meta of FUEL_DATA.cities) {
    const rec = dayMap.get(meta.city);
    if (!rec) continue;
    const cityMap = byCity.get(meta.city);
    const firstCityRec = cityMap?.get(baseDate) || Array.from(cityMap.values())[0];
    const gIdx = (rec.gas && firstCityRec?.gas) ? ((rec.gas / firstCityRec.gas) * 100).toFixed(1) : "—";
    const aIdx = (rec.acpm && firstCityRec?.acpm) ? ((rec.acpm / firstCityRec.acpm) * 100).toFixed(1) : "—";
    const isSel = state.selectedCities.has(meta.city);

    const tr = document.createElement("tr");
    if (!isSel) tr.className = "unselected-row";
    tr.innerHTML = `
      <td><strong>${meta.city}</strong></td>
      <td>${meta.is_top13 ? "13 Main" : "Extended (18)"}</td>
      <td>${fmtCOP(rec.gas)}</td>
      <td>${fmtCOP(rec.acpm)}</td>
      <td>${rec.gas !== null && rec.acpm !== null ? fmtCOP(rec.gas - rec.acpm) : "—"}</td>
      <td>${gIdx}</td>
      <td>${aIdx}</td>
    `;
    tbody.appendChild(tr);
  }
}

function exportFilteredCsv() {
  const dates = getFilteredDates();
  const avgSeries = computeAverageSeries(dates, state.selectedCities);
  if (!avgSeries.length) return;
  const selCitiesStr = Array.from(state.selectedCities).join("|");
  const header = [
    "effective_date", "selected_cities_count", "selected_cities",
    "gasolina_avg_cop_gal", "acpm_avg_cop_gal", "spread_cop_gal",
    "gasolina_index_base100", "acpm_index_base100"
  ];
  const lines = [header.join(",")];
  for (const r of avgSeries) {
    lines.push([
      r.date,
      r.nCities,
      `"${selCitiesStr}"`,
      r.gas !== null ? r.gas.toFixed(2) : "",
      r.acpm !== null ? r.acpm.toFixed(2) : "",
      r.spread !== null ? r.spread.toFixed(2) : "",
      r.gasIdx !== null ? r.gasIdx.toFixed(4) : "",
      r.acpmIdx !== null ? r.acpmIdx.toFixed(4) : "",
    ].join(","));
  }
  const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `colombia_fuel_prices_${state.selectedCities.size}_cities.csv`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

function renderAll() {
  const hasSelection = state.selectedCities.size > 0;
  document.getElementById("emptyBanner").style.display = hasSelection ? "none" : "block";
  document.getElementById("kpiSection").style.display = hasSelection ? "grid" : "none";
  document.getElementById("chartsSection").style.display = hasSelection ? "grid" : "none";
  document.getElementById("tableSection").style.display = hasSelection ? "block" : "none";
  if (!hasSelection) return;

  const dates = getFilteredDates();
  const avgSeries = computeAverageSeries(dates, state.selectedCities);
  const fullAvgSeries = computeAverageSeries(FUEL_DATA.dates, state.selectedCities);
  renderKPIs(fullAvgSeries);
  renderTimeSeries(dates, avgSeries);
  renderColombiaMap();
  renderTable(dates);
}

// Wire control buttons
document.querySelectorAll("[data-fuel]").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("[data-fuel]").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    state.fuel = btn.dataset.fuel;
    renderAll();
  });
});

document.querySelectorAll("[data-scale]").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("[data-scale]").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    state.scale = btn.dataset.scale;
    renderAll();
  });
});

document.querySelectorAll("[data-window]").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("[data-window]").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    state.window = btn.dataset.window;
    renderAll();
  });
});

document.getElementById("toggleCityLines").addEventListener("change", ev => {
  state.showCityLines = ev.target.checked;
  renderAll();
});

document.getElementById("mapFuelSelect").addEventListener("change", ev => {
  state.mapFuel = ev.target.value;
  renderColombiaMap();
});

document.getElementById("mapDateSelect").addEventListener("change", ev => {
  state.mapDate = ev.target.value;
  renderColombiaMap();
  renderTable(getFilteredDates());
});

document.getElementById("presetTop13").addEventListener("click", () => {
  state.selectedCities = new Set(FUEL_DATA.top13);
  syncCheckboxClasses();
  renderAll();
});
document.getElementById("presetAll").addEventListener("click", () => {
  state.selectedCities = new Set(FUEL_DATA.cities.map(c => c.city));
  syncCheckboxClasses();
  renderAll();
});
document.getElementById("presetTop5").addEventListener("click", () => {
  const top5 = ["Bogotá", "Medellín", "Cali", "Barranquilla", "Bucaramanga"];
  state.selectedCities = new Set(top5.filter(c => cityMetaMap.has(c)));
  syncCheckboxClasses();
  renderAll();
});
document.getElementById("presetBorder").addEventListener("click", () => {
  const border = ["Cúcuta", "Pasto"];
  state.selectedCities = new Set(border.filter(c => cityMetaMap.has(c)));
  syncCheckboxClasses();
  renderAll();
});
document.getElementById("presetClear").addEventListener("click", () => {
  state.selectedCities = new Set();
  syncCheckboxClasses();
  renderAll();
});

document.getElementById("btnDownloadCsv").addEventListener("click", exportFilteredCsv);

// Initialize
buildCityCheckboxes();
populateMapDates();
syncCheckboxClasses();
renderAll();
</script>
</body>
</html>
"""


def generate_fuel_explorer_html(
    repo_root: Path,
    out_path: Path | None = None,
) -> Path | None:
    """Build the interactive Gasolina & ACPM explorer HTML from `data/public/fuel_prices_city.csv`.

    Returns the written path, or `None` if `data/public/fuel_prices_city.csv` does not exist.
    """
    root = Path(repo_root)
    city_csv = root / "data" / "public" / "fuel_prices_city.csv"
    if not city_csv.is_file() or city_csv.stat().st_size == 0:
        return None

    city_df = pd.read_csv(city_csv)
    payload = _build_explorer_payload(city_df)
    payload_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    html = (
        _HTML_TEMPLATE.replace("__PLOTLY_CDN__", _PLOTLY_CDN).replace(
            "__FUEL_DATA_JSON__", payload_json
        )
    )
    target = out_path or (root / "docs" / "assets" / "charts" / "fuel_prices_explorer.html")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html, encoding="utf-8")
    return target


def generate_fuel_overview_chart(
    repo_root: Path,
    out_path: Path | None = None,
) -> Path | None:
    """Render a compact overall Gasolina MC vs. ACPM chart (13 Main Cities Avg) for `docs/index.md`.

    Includes interactive Plotly buttons to toggle between COP/gallon prices and Base=100 Index.
    """
    root = Path(repo_root)
    idx_csv = root / "data" / "public" / "fuel_price_indices.csv"
    if not idx_csv.is_file() or idx_csv.stat().st_size == 0:
        return None

    idx_df = pd.read_csv(idx_csv)
    s13 = idx_df[idx_df["group_id"] == "13_cities_avg"].sort_values("effective_date").copy()
    if s13.empty:
        return None

    s_all = idx_df[idx_df["group_id"] == "all_cities_avg"].sort_values("effective_date").copy()

    fig = go.Figure()
    # COP/gal traces (visible by default)
    fig.add_trace(
        go.Scatter(
            x=s13["effective_date"],
            y=s13["gasolina_avg_cop_gal"],
            mode="lines+markers",
            name="Gasolina MC — 13 Cities Avg",
            line={"width": 3.2, "color": "#0f766e"},
            marker={"size": 5},
            hovertemplate="<b>Gasolina MC (13 cities)</b>: $%{y:,.0f}/gal<extra></extra>",
            visible=True,
        )
    )
    fig.add_trace(
        go.Scatter(
            x=s13["effective_date"],
            y=s13["acpm_avg_cop_gal"],
            mode="lines+markers",
            name="ACPM (Diesel) — 13 Cities Avg",
            line={"width": 3.2, "color": "#d97706"},
            marker={"size": 5},
            hovertemplate="<b>ACPM (13 cities)</b>: $%{y:,.0f}/gal<extra></extra>",
            visible=True,
        )
    )
    if not s_all.empty:
        fig.add_trace(
            go.Scatter(
                x=s_all["effective_date"],
                y=s_all["acpm_avg_cop_gal"],
                mode="lines",
                name="ACPM — All Reported Cities Avg",
                line={"width": 1.8, "color": "#92400e", "dash": "dot"},
                hovertemplate="<b>ACPM (all cities)</b>: $%{y:,.0f}/gal<extra></extra>",
                visible=True,
            )
        )
        has_all = True
    else:
        has_all = False

    # Base=100 Index traces (hidden until toggled)
    fig.add_trace(
        go.Scatter(
            x=s13["effective_date"],
            y=s13["gasolina_index_base100"],
            mode="lines+markers",
            name="Gasolina MC Index (13 Cities, Base=100)",
            line={"width": 3.2, "color": "#0f766e"},
            marker={"size": 5},
            hovertemplate="<b>Gasolina MC Index</b>: %{y:.1f}<extra></extra>",
            visible=False,
        )
    )
    fig.add_trace(
        go.Scatter(
            x=s13["effective_date"],
            y=s13["acpm_index_base100"],
            mode="lines+markers",
            name="ACPM Index (13 Cities, Base=100)",
            line={"width": 3.2, "color": "#d97706"},
            marker={"size": 5},
            hovertemplate="<b>ACPM Index</b>: %{y:.1f}<extra></extra>",
            visible=False,
        )
    )
    if has_all:
        fig.add_trace(
            go.Scatter(
                x=s_all["effective_date"],
                y=s_all["acpm_index_base100"],
                mode="lines",
                name="ACPM Index (All Cities, Base=100)",
                line={"width": 1.8, "color": "#92400e", "dash": "dot"},
                hovertemplate="<b>ACPM Index (all)</b>: %{y:.1f}<extra></extra>",
                visible=False,
            )
        )

    n_cop = 3 if has_all else 2
    vis_cop = [True] * n_cop + [False] * n_cop
    vis_idx = [False] * n_cop + [True] * n_cop
    base_dt = str(s13["effective_date"].iloc[0])

    fig.update_layout(
        template="plotly_white",
        title="Colombia Liquid Fuel Reference Prices — Gasolina MC vs. ACPM (CREG 13 Main Cities)",
        font={"family": "Inter, -apple-system, Segoe UI, Roboto, sans-serif", "size": 13},
        margin={"l": 65, "r": 25, "t": 80, "b": 50},
        hovermode="x unified",
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "xanchor": "left", "x": 0},
        xaxis_title="CREG Effective Date (Vigencia)",
        yaxis_title="Average Price (COP / Gallon)",
        yaxis={"tickprefix": "$", "tickformat": ",.0f"},
        updatemenus=[
            {
                "type": "buttons",
                "direction": "right",
                "x": 1.0,
                "xanchor": "right",
                "y": 1.18,
                "yanchor": "top",
                "showactive": True,
                "buttons": [
                    {
                        "label": "Price (COP / gal)",
                        "method": "update",
                        "args": [
                            {"visible": vis_cop},
                            {
                                "yaxis": {
                                    "title": "Average Price (COP / Gallon)",
                                    "tickprefix": "$",
                                    "tickformat": ",.0f",
                                }
                            },
                        ],
                    },
                    {
                        "label": f"Index ({base_dt} = 100)",
                        "method": "update",
                        "args": [
                            {"visible": vis_idx},
                            {
                                "yaxis": {
                                    "title": f"Fuel Price Index ({base_dt} = 100)",
                                    "tickprefix": "",
                                    "tickformat": ".1f",
                                }
                            },
                        ],
                    },
                ],
            }
        ],
    )

    target = out_path or (root / "docs" / "assets" / "charts" / "fuel_overview_13cities.html")
    target.parent.mkdir(parents=True, exist_ok=True)
    html_str = fig.to_html(
        full_html=True,
        include_plotlyjs="cdn",
        config={"displaylogo": False, "responsive": True},
    )
    target.write_text(html_str, encoding="utf-8")
    return target

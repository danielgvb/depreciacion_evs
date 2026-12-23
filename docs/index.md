# Colombia EV & HEV Price Inflation Index (`IPC-VEH`)

An open-source, peer-reviewable price index measuring **constant-quality market inflation** and **model-year depreciation curves** for Battery Electric (`BEV`), Plug-in Hybrid (`PHEV`), and Hybrid (`HEV`) passenger vehicles in Colombia.

!!! info "Open Peer-Review & Reproducibility Principle"
    Every taxonomy rule, expenditure weight derived from **ANDEMOS / RUNT** monthly registrations, outlier filter, and multi-layer **Jevons / Chained Modified Laspeyres** equation is version-controlled in the [GitHub repository](https://github.com/danielgvb/depreciacion_evs) so economists, actuaries, insurers, and policymakers can audit and replicate the index from raw snapshots.

---

## Headline Index & Powertrain Breakdown

<iframe src="assets/charts/headline_powertrain.html" width="100%" height="460" style="border:1px solid #e2e8f0; border-radius:8px;"></iframe>

## New (`0 km`) vs. Used Constant-Quality Sub-Indices

<iframe src="assets/charts/condition_new_vs_used.html" width="100%" height="440" style="border:1px solid #e2e8f0; border-radius:8px;"></iframe>

## Overall Liquid Fuel Prices — Gasolina MC vs. ACPM (CREG 13 Main Cities)

Tracks Colombia's official **Gasolina Motor Corriente** and **ACPM (Diesel)** 13-city average prices and Base=100 indices from [CREG](https://creg.gov.co/publicaciones/15565/precios-de-combustibles-liquidos/) (auto-updated on the 15th of each month). For custom city filtering, individual city series, and the interactive Colombia map, open the **[Fuel Prices Map (Gasolina & ACPM)](fuel_prices_map.md)** page:

<iframe src="assets/charts/fuel_overview_13cities.html" width="100%" height="460" style="border:1px solid #e2e8f0; border-radius:8px;"></iframe>

## Methodological Robustness Check

Compares the headline stratified quality-adjusted index against a **Matched-Listing (Repeat `item_id`) Jevons Index** (pure asking-price revisions on identical surviving listings) and an **Ex-MHEV Headline Series** (excluding 12V/48V mild hybrids):

<iframe src="assets/charts/robustness_comparison.html" width="100%" height="440" style="border:1px solid #e2e8f0; border-radius:8px;"></iframe>

---

## Hierarchical Index Architecture

Mimicking **DANE's Consumer Price Index (IPC)** and the **IMF/ILO CPI Manual (2020)**, the index aggregates atomic constant-age strata upward with exact additive consistency:

| Layer | Identifier in `index_levels.csv` | Description | Examples |
| :--- | :--- | :--- | :--- |
| **Layer 0 (Headline)** | `0_headline` | Composite Colombia EV & HEV Price Index | `ALL` |
| **Layer 1 (Brand)** | `1_brand` | Manufacturer-level price index & pp contribution | `BYD`, `Toyota`, `Mazda`, `Suzuki`, `Kia`, `Volvo` |
| **Layer 2 (Model)** | `2_model` | Canonical vehicle line index | `Toyota | Corolla Cross`, `BYD | Seagull`, `Kia | EV5` |
| **Layer 3 (Stratum)** | `3_stratum` | Atomic constant-age & mileage-adjusted elementary cell | `BYD|Yuan Plus|BEV|USED|age_2y` |
| **Parallel: Powertrain** | `parallel_powertrain` | Official rollup by propulsion technology | `BEV`, `PHEV`, `HEV` |
| **Parallel: Hybrid Subtype** | `parallel_hybrid_subtype` | Separates Full Hybrids from Mild Hybrids | `BEV`, `PHEV`, `FULL_HEV`, `MHEV` |
| **Parallel: Condition** | `parallel_condition` | Official rollup by vehicle market tier | `NEW`, `USED` |

---

## Colombian Automotive Market Glossary

- **ANDEMOS (*Asociación Nacional de Movilidad Sostenible*):** Colombian industry association publishing monthly new-vehicle registrations sourced from RUNT. Used to anchor brand and model expenditure weights.
- **RUNT (*Registro Único Nacional de Tránsito*):** Colombia's national transit registry recording initial vehicle registrations (*matrículas nuevas*) and secondary-market ownership transfers (*traspasos*).
- **VendeTuNave (`vendetunave.co`):** Primary weekly live Colombian automotive listing feed (`source_adapter="vendetunave_web"`), providing structured electric (`BEV`) and hybrid (`HEV`/`PHEV`) vehicle listings with persistent IDs, model years, odometer readings, and asking prices in COP.
- **TuCarro & MercadoLibre Motors (`MCO1744`):** Secondary/fallback Colombian automotive classifieds adapter schema supported by the ingestion package.
- **Incidencia (Percentage-Point Contribution):** Exact additive share (in percentage points, `pp`) that a specific Brand, Model, or Powertrain contributes to period-over-period headline EV/HEV inflation.
- **CREG Fuel Benchmarks (Gasolina MC & ACPM):** Official monthly reference prices across Colombian cities tracked in the [Fuel Prices Map (Gasolina & ACPM)](fuel_prices_map.md) explorer, updated automatically around the 15th of each month.

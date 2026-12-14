# Data Dictionary & Replication Guide

All public Gold tables are committed as standard UTF-8 CSV files under `data/public/` under the **Creative Commons Attribution 4.0 (CC BY 4.0)** license.

---

## 1. Public Output Schemas (`data/public/`)

### `index_levels.csv`
Contains index series across both `weekly` (`YYYY-Www`) and `monthly` (`YYYY-MM`) frequencies for all hierarchical and parallel layers.

| Column | Type | Description |
| :--- | :--- | :--- |
| `frequency` | `string` | `weekly` or `monthly` |
| `period` | `string` | ISO week (`2026-W40`) or month (`2026-10`) |
| `layer` | `string` | `0_headline`, `1_brand`, `2_model`, `3_stratum`, `parallel_powertrain`, `parallel_condition`, or `parallel_hybrid_subtype` |
| `group_id` | `string` | Entity identifier within the layer (e.g., `ALL`, `BYD`, `Toyota \| Corolla Cross`, `BEV`, `USED`) |
| `parent_group_id` | `string` | Parent node in the aggregation tree |
| `index_value` | `float` | Chained Modified Laspeyres / Jevons index level (`Base = 100.0`) |
| `pct_change_period` | `float` | Period-over-period percentage change (`%`) |
| `pct_change_since_base` | `float` | Cumulative percentage change relative to initial base period (`%`) |
| `headline_contribution_pp` | `float` | Exact additive contribution to period-over-period headline inflation (`pp`) |
| `basket_weight` | `float` | Normalized expenditure share $W_G \in (0, 1]$ at the active chain-link base |
| `n_obs` | `int` | Count of valid quality-adjusted listings in this node and period |
| `n_strata` | `int` | Number of active elementary strata in this node |
| `n_imputed_strata` | `int` | Count of active strata imputed via self-correcting class-mean imputation |
| `imputed_weight_share` | `float` | Share of node basket expenditure weight imputed in this period |

### `basket_weights.csv`
Atomic stratum expenditure weights $s_c$ combining trailing **ANDEMOS** registrations and fleet cohort liquidity.

| Column | Type | Description |
| :--- | :--- | :--- |
| `stratum_id` | `string` | `Brand\|Model\|Powertrain\|Condition\|AgeStratum` |
| `base_price_cop` | `float` | Base-period geometric mean quality-adjusted price in COP |
| `andemos_units` | `float` | Trailing ANDEMOS registered units for `(brand, model, powertrain)` |
| `weight_source` | `string` | `andemos_verified` or `catalog_floor_proxy` |
| `within_condition_share` | `float` | Expenditure share within `NEW` or `USED` sub-basket |
| `basket_weight` | `float` | Composite headline expenditure weight ($\sum s_c = 1.0$) |
| `base_period` | `string` | Chain-link reference period |

### `depreciation_curves.csv`
Cross-sectional age-retention ratios (`age_retention`, `age_retention_powertrain_avg`) and longitudinal fixed model-year cohorts (`cohort_trajectory`).

### `diagnostics_summary.csv`
Side-by-side weekly comparison of Headline `IPC-VEH`, Matched-Listing Repeat-`item_id` Jevons Index, Ex-MHEV Headline Index, and the $\alpha_{\text{NEW}} \in \{0.0, 0.40, 0.55, 0.70, 1.0\}$ expenditure-split sensitivity grid.

### `fuel_prices_city.csv`
Historical and current CREG reference prices (`COP/gal`) for **Gasolina Motor Corriente** and **ACPM (Diesel)** across Colombian cities (`2022-01-01` onward), including `is_top13_city` (CREG 13 main cities flag), coordinates (`lat`, `lon`), Gasolina−ACPM spread, and per-city Base=100 indices.

### `fuel_price_indices.csv`
Equal-weighted aggregate fuel price time series and Base=100 indices for `13_cities_avg` (CREG 13 main cities) and `all_cities_avg`, including period-over-period and year-over-year percentage changes.

---

## 2. Full Local Replication

```bash
# 1. Install package with test and documentation dependencies
uv pip install -e ".[dev,docs]"

# 2. Run mathematical axiom & entity-matching test suite
pytest

# 3. Rebuild Silver Parquet panel, Gold CSVs, and interactive Plotly charts
ev-index build
ev-index site

# 4. Preview peer-review portal locally at http://127.0.0.1:8000
mkdocs serve
```

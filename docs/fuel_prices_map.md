# Gasoline & ACPM City Price Mapping (CREG)

Interactive time-series and geographic price map of **Gasolina Motor Corriente** and **ACPM (Diesel)** across Colombian cities, sourced directly from official **CREG (*Comisión de Regulación de Energía y Gas*)** reference price publications.

!!! info "Official Source & Automated Monthly Refresh"
    Historical and current reference prices are scraped from [CREG — Precios de Combustibles Líquidos](https://creg.gov.co/publicaciones/15565/precios-de-combustibles-liquidos/) covering all published *vigencias* since **January 2022**. A scheduled GitHub Actions workflow (`monthly_creg_fuel.yml`) automatically checks and updates this dataset on the **15th of each month** (and can also be triggered on demand).

---

## Interactive City Filter, Time Series & Colombia Map

Use the city checkboxes below (or click markers directly on the Colombia map) to dynamically compute the **equal-weighted average** for **CREG's 13 main cities**, **all 18 cities**, or **any custom subset of cities** you check.

<p style="margin-bottom: 0.5rem;">
  <a href="../assets/charts/fuel_prices_explorer.html" target="_blank" rel="noopener">
    Open explorer in full screen &#8599;
  </a>
</p>

<iframe src="../assets/charts/fuel_prices_explorer.html" width="100%" height="1360" style="border:1px solid #e2e8f0; border-radius:10px; background:#f8fafc;"></iframe>

---

## Methodology & City Baskets

### 1. Dynamic Subset Average & Index Construction
For any user-selected subset of cities $S$ on CREG effective date (*vigencia*) $t$, let $S_t \subseteq S$ be the cities in $S$ with published prices on date $t$. The equal-weighted average price (COP per gallon) is:

$$\bar{P}_{S, t}^{(f)} = \frac{1}{|S_t|} \sum_{i \in S_t} P_{i, t}^{(f)}, \quad f \in \{\text{Gasolina MC},\; \text{ACPM}\}$$

When viewed in **Index (Base = 100)** mode over an active window starting at $t_0$:

$$I_{S, t}^{(f)} = 100 \times \frac{\bar{P}_{S, t}^{(f)}}{\bar{P}_{S, t_0}^{(f)}}$$

### 2. Official 13 Main Cities vs. Extended 18-City Coverage
- **13 Main Cities (`is_top13_city = true`):** Bogotá, Medellín, Cali, Barranquilla, Cartagena, Montería, Bucaramanga, Villavicencio, Pereira, Manizales, Ibagué, Pasto, and Cúcuta — matching CREG's official *13 ciudades principales* benchmark.
- **Extended 5 Cities (`is_top13_city = false`):** Santa Marta, Sincelejo, Tunja, Armenia, and Neiva (included in CREG's 18-city releases).
- **Border-Zone Pricing Context:** Cúcuta and Pasto reflect preferential border-zone tax/distribution regimes and typically show lower COP/gallon levels than interior cities such as Villavicencio, Pereira, or Bogotá.

### 3. Data Quality & Scraping Normalization
The CREG scraper (`src/ev_index/ingest/creg_fuel.py`) automatically handles historical HTML inconsistencies observed on the CREG portal:
- Normalizes city aliases and known portal typos (`Bogotá D.C.` $\rightarrow$ `Bogotá`, `Manizalez` $\rightarrow$ `Manizales`).
- Sanitizes mixed COP number formats (dot thousands separators `16.331`, plain integers `13973`, and stray character typos such as `11/.016`).
- Excludes published summary rows (`Promedio PVP precio ...`) from city averages and deduplicates repeated city entries in historical tables (e.g., October 2022).
- Performs idempotent upserts into `data/raw/creg/fuel_prices_city.csv` so historical *vigencias* are preserved even if older tables are later archived upstream.

---

## Public Datasets & Manual Update

- **City-level panel CSV:** [`data/public/fuel_prices_city.csv`](https://github.com/danielgvb/depreciacion_evs/blob/main/data/public/fuel_prices_city.csv)
- **Aggregate index CSV (`13_cities_avg` & `all_cities_avg`):** [`data/public/fuel_price_indices.csv`](https://github.com/danielgvb/depreciacion_evs/blob/main/data/public/fuel_price_indices.csv)

To refresh locally at any time:

```bash
ev-index collect-fuel
```

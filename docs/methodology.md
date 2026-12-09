# Econometric Methodology (`IPC-VEH` & `DEP-VEH`)

This document specifies the formal statistical methodology of the **Colombia EV & HEV Price Inflation Index (`IPC-VEH`)** and companion **Cohort Depreciation Curves (`DEP-VEH`)**, designed for open academic and actuarial peer review.

---

## 1. Conceptual Framework: Isolating Inflation from Physical Depreciation

Unlike standardized nondurable goods in a consumer basket, passenger vehicles are heterogeneous durables subject to **aging** and **kilometer accumulation**. If an index tracks a fixed `model_year` (e.g., a 2024 vehicle observed across 2026 and 2027), observed price declines mix two distinct economic forces:

1. **Pure Macroeconomic Price Change ($\pi_t$):** Shifts in replacement cost driven by exchange rates (`USD/COP`, `CNY/COP`), import tariffs, battery cost curves, manufacturer MSRP revisions, and local demand (e.g., *pico y placa* exemptions in Bogotá, Medellín, and Cali).
2. **Physical Aging & Wear Depreciation ($\delta_{a, \text{km}}$):** Loss of economic value as a vehicle ages one year and accumulates mileage.

Following the **IMF/ILO/OECD/Eurostat *Consumer Price Index Manual* (2020)** and **DANE's *Metodología General del IPC***, we separate these forces over the same cleaned micro-panel:

- **`IPC-VEH` (Constant-Quality CPI Inflation Index):** Elementary strata hold **vehicle age** $a_t = \text{year}(t) - \text{model\_year}$ constant over time ($a \in \{0_{\text{new}}, 1, 2, 3, 4, 5+\}$) and normalize within-cell mileage to a fixed reference kilometer benchmark $\overline{\text{km}}_a$.
- **`DEP-VEH` (Age-Retention & Cohort Depreciation Module):** Measures cross-sectional value retention $R_{m,a,t} = \tilde{P}_{m,a,t} / \tilde{P}_{m,\text{new},t}$ across vehicle ages $a = 0, 1, \dots, 5+$ and longitudinal fixed-`model_year` trajectories.

---

## 2. Universe, Data Sources & Canonical Taxonomy

### 2.1 Weekly Price Observations (`MercadoLibre / TuCarro MCO1744`)
In Colombia, `tucarro.com.co` and `carros.mercadolibre.com.co` are dual web interfaces backed by the exact same MercadoLibre Motors inventory (`site_id = MCO`, `category_id = MCO1744`). Deduplicating weekly snapshots on canonical `item_id` (`MCO<digits>`) yields a unified census of active online dealer and private listings without cross-portal duplication.

To comply with open-data privacy principles, all personal seller identifiers, phone numbers, street addresses, and license plates are stripped prior to writing Bronze Parquet partitions.

### 2.2 Monthly Registration Relevance (`ANDEMOS / FENALCO-ANDI / RUNT`)
Relevance weights across vehicle brands and lines are anchored to monthly new-vehicle registrations (*matrículas nuevas*) sourced from **RUNT** as published by **ANDEMOS** and **FENALCO-ANDI**.

### 2.3 Electrified Powertrain Disambiguation (`BEV`, `PHEV`, `FULL_HEV`, `MHEV`)
Colombian RUNT statistics group 12V/48V Mild Hybrids (`MHEV`, such as Mazda CX-30 MHEV or Suzuki Swift Hybrid) together with Full Series-Parallel Hybrids (`FULL_HEV`, such as Toyota Corolla Cross HEV or Nissan X-Trail e-POWER) under `HEV`. Our canonical catalog (`data/reference/vehicle_catalog.yml`):

1. Requires explicit electrified trim/fuel signals on multi-powertrain lines (e.g., separating hybrid Corolla Cross trims from pure-combustion trims).
2. Tags `powertrain` $\in \{\text{BEV}, \text{PHEV}, \text{HEV}\}$ alongside `hybrid_subtype` $\in \{\text{BEV}, \text{PHEV}, \text{FULL\_HEV}, \text{MHEV}\}$, enabling both an ANDEMOS-aligned headline index and an official **Ex-MHEV** sensitivity index.

---

## 3. Bronze-to-Silver Cleaning & Mileage Quality Adjustment

### 3.1 Price Scaling & Outlier Trimming
1. **Keyword Exclusion:** Listings advertising wrecks/salvage (*siniestro*, *salvamento*, *chocado*, *para repuestos*), financing down-payments (*cuota inicial*, *cesión de derechos*), or armored conversions (*blindado*) are excluded.
2. **Truncated-Thousands Rescaling:** Sellers occasionally omit trailing zeros in COP (`134,500` instead of `134,500,000 COP`). Prices within $[32{,}000,\, 950{,}000]$ COP are rescaled by $\times 1{,}000$ and flagged via `price_was_rescaled = true`, then checked against model-specific catalog bounds $[P_{\min, m}, P_{\max, m}]$.
3. **Cell-Level MAD Trimming:** Within each `(iso_week, stratum_id)` cell with $N_{c,t} \ge 5$, observations exceeding a Modified Z-Score of $3.5$ on log prices are trimmed:

$$M_{i,t} = \frac{0.6745 \, \left|\ln P_{i,t} - \text{median}_{j \in (c,t)}(\ln P_{j,t})\right|}{\text{MAD}_{j \in (c,t)}(\ln P_{j,t})} > 3.5$$

### 3.2 Intra-Stratum Mileage Normalization (Frisch-Waugh-Lovell Estimator)
Used vehicles within the same 1-year age bracket exhibit dispersion in odometer readings. Following the **Manheim Used Vehicle Value Index** quality-adjustment principle, we estimate the within-cell log-price kilometer semi-elasticity $\hat{\beta}_{\text{km}, m}$ (per $1{,}000\text{ km}$) via Frisch-Waugh-Lovell fixed-effects demeaning across `(iso_week, stratum_id)` cells:

$$\hat{\beta}_{\text{km}, m} = \frac{\sum_{i \in m,\text{USED}} \left(x_{i,t} - \bar{x}_{c,t}\right)\left(\ln P_{i,t} - \overline{\ln P}_{c,t}\right)}{\sum_{i \in m,\text{USED}} \left(x_{i,t} - \bar{x}_{c,t}\right)^2}, \qquad x_{i,t} = \frac{\text{km}_{i,t}}{1{,}000}$$

clamped to economically plausible bounds $[-0.0120, -0.0005]$ per $1{,}000\text{ km}$ (with pooled powertrain fallback when $N_m < 15$). Each used observation is normalized to its age stratum's reference mileage $\overline{\text{km}}_a = 12{,}000 \times a\text{ km}$:

$$\ln \tilde{P}_{i,t} = \ln P_{i,t} - \hat{\beta}_{\text{km}, m}\left(\frac{\text{km}_{i,t} - \overline{\text{km}}_a}{1{,}000}\right), \qquad \tilde{P}_{i,t} = \exp\left(\ln \tilde{P}_{i,t}\right)$$

---

## 4. Two-Stage CPI Index Construction

### 4.1 Stage 1: Elementary Aggregates (Jevons Geometric Mean)
Let $c = (b, m, p, d, a) \in \mathcal{C}$ denote an atomic stratum. At period $t$, the representative elementary price is the unweighted geometric mean of quality-adjusted prices:

$$\tilde{P}_{c,t} = \left(\prod_{i=1}^{N_{c,t}} \tilde{P}_{i,t}\right)^{1/N_{c,t}} = \exp\left(\frac{1}{N_{c,t}} \sum_{i=1}^{N_{c,t}} \ln \tilde{P}_{i,t}\right)$$

Relative to chain-link base period $b_k$, the elementary **Jevons index relative** is:

$$R_{c, t / b_k} = \frac{\tilde{P}_{c,t}}{\tilde{P}_{c,b_k}}$$

Using the Jevons geometric mean at Stage 1 matches DANE's IPC elementary formula, satisfies the time-reversal test ($R_{c, b_k / t} \cdot R_{c, t / b_k} = 1$), and avoids the upward drift (Carli bias) of arithmetic averages of price relatives.

### 4.2 Self-Correcting Class-Mean Imputation for Missing Weekly Strata
When an active basket stratum $c \in \mathcal{C}$ has zero valid listings in week $t$, naive carry-forward of $\tilde{P}_{c, t-1}$ induces downward volatility bias. Instead, we apply **self-correcting class-mean parent imputation** (IMF CPI Manual 2020, Ch. 6):

$$\tilde{P}^{\text{eff}}_{c,t} = \tilde{P}^{\text{eff}}_{c,t-1} \times \bar{r}_{H(c), t}, \qquad \bar{r}_{H, t} = \frac{\sum_{j \in H_{\text{obs}, t}} s_{j, b_k} \left(\tilde{P}_{j,t} / \tilde{P}_{j,b_k}\right)}{\sum_{j \in H_{\text{obs}, t}} s_{j, b_k} \left(\tilde{P}^{\text{eff}}_{j,t-1} / \tilde{P}_{j,b_k}\right)}$$

where $H(c)$ resolves to observed sibling strata in decreasing specificity: `(Brand, Model)` $\to$ `(Brand, Powertrain)` $\to$ `(Powertrain)` $\to$ `Headline`. When stratum $c$ is directly observed again at $t' > t$, $\tilde{P}^{\text{eff}}_{c, t'} = \tilde{P}_{c, t'}$, ensuring zero permanent imputation drift.

### 4.3 Expenditure Basket Weights ($s_{c, b_k}$)
CPI upper-level aggregation weights represent **expenditure shares** ($p_0 q_0 / \sum p_0 q_0$) rather than raw unit counts:

- **New Basket ($d = \text{NEW}$):** Trailing 12-month ANDEMOS registrations $Q^{\text{ANDEMOS}}_{b,m,p}$ times base representative price $\tilde{P}_{c, b_k}$, normalized to $s^{\text{NEW}}_{c, b_k}$ ($\sum_{c \in \text{NEW}} s^{\text{NEW}}_{c, b_k} = 1$).
- **Used Basket ($d = \text{USED}$):** Model unit relevance $Q^{\text{ANDEMOS}}_{b,m,p}$ distributed across active used age strata $a \in \{1..5+\}$ proportionally to empirical unique-listing liquidity shares, multiplied by $\tilde{P}_{c, b_k}$, and normalized to $s^{\text{USED}}_{c, b_k}$ ($\sum_{c \in \text{USED}} s^{\text{USED}}_{c, b_k} = 1$).
- **Composite Split ($\alpha_{\text{NEW}}$):** Combined via $s_{c, b_k} = \alpha_{\text{NEW}} s^{\text{NEW}}_{c, b_k}$ for new strata and $(1 - \alpha_{\text{NEW}}) s^{\text{USED}}_{c, b_k}$ for used strata ($\sum_{c \in \mathcal{C}} s_{c, b_k} = 1$). Standalone `NEW` ($\alpha_{\text{NEW}} = 1$) and `USED` ($\alpha_{\text{NEW}} = 0$) indices are always published alongside the composite headline series.

### 4.4 Stage 2: Multi-Layer Chained Modified Laspeyres Aggregation
For any node $G \subseteq \mathcal{C}$ at **any** hierarchical layer—`Layer 2 (Model)`, `Layer 1 (Brand)`, `Layer 0 (Headline)`, or parallel `Powertrain` and `Condition` partitions—with total basket share $W_{G, b_k} = \sum_{c \in G} s_{c, b_k}$:

$$R_{G, t / b_k} = \sum_{c \in G} \left(\frac{s_{c, b_k}}{W_{G, b_k}}\right) R_{c, t / b_k}, \qquad I_{G, t} = I_{G, b_k} \times R_{G, t / b_k} \quad \left(I_{G, b_0} = 100.0\right)$$

#### Exact Multi-Layer Rollup Theorem
Because relative conditional weights telescope across nested partitions ($\mathcal{C} = \bigsqcup_b B_b = \bigsqcup_b \bigsqcup_{m \in B_b} M_{b,m}$), aggregating Layer 3 strata $\to$ Layer 2 Models $\to$ Layer 1 Brands $\to$ Layer 0 Headline produces the **exact same** index value as aggregating atomic strata directly or rolling up Powertrain (`BEV + PHEV + HEV`) or Condition (`NEW + USED`) sub-indices:

$$R_{\text{TOTAL}, t / b_k} = \sum_{b} W_{B_b} R_{B_b, t / b_k} = \sum_{b} W_{B_b} \sum_{m \in B_b} W_{M_{b,m} \mid B_b} R_{M_{b,m}, t / b_k} = \sum_{p \in \{\text{BEV, PHEV, HEV}\}} W_p R_{p, t / b_k}$$

#### Exact Inflation Contribution ("Incidencia" in Percentage Points)
For any partition $\{G_1, \dots, G_L\}$ of $\mathcal{C}$, each group's exact additive contribution (in percentage points) to period-over-period headline inflation $\pi_{\text{TOTAL}, t} = 100 \cdot (I_{\text{TOTAL}, t} / I_{\text{TOTAL}, t-1} - 1)$ is:

$$\text{Contribution}_{G_l, t} = 100 \times \frac{W_{G_l, b_k} \left(R_{G_l, t / b_k} - R_{G_l, t-1 / b_k}\right)}{R_{\text{TOTAL}, t-1 / b_k}}, \qquad \sum_{l=1}^{L} \text{Contribution}_{G_l, t} \equiv \pi_{\text{TOTAL}, t}$$

---

## 5. Limitations & Ongoing Research Extensions

1. **Asking Prices vs. Closed Transaction Prices:** Classified listings on MercadoLibre/TuCarro capture retail *asking* prices rather than final negotiated RUNT/invoice prices. Assuming a stable average negotiation discount over short horizons, percentage changes in quality-adjusted asking prices track underlying transaction inflation closely, and tend to lead wholesale adjustments.
2. **Trim-Level Hedonic Controls:** Within a canonical `(Brand, Model, Powertrain)` line, shifts between entry and flagship trims (e.g., standard-range vs. extended-range battery packs) can introduce residual mix effects. Future releases can augment $\ln \tilde{P}_{i,t}$ with battery capacity ($\text{kWh}$) controls where reported.

---

## 6. References

- **IMF, ILO, OECD, Eurostat, UNECE, & World Bank (2020).** *Consumer Price Index Manual: Concepts and Methods*. International Monetary Fund, Washington, D.C.
- **DANE (2019).** *Metodología General Índice de Precios al Consumidor (IPC) — Base Diciembre 2018 = 100*. Departamento Administrativo Nacional de Estadística, Bogotá, Colombia.
- **Cox Automotive / Manheim.** *Manheim Used Vehicle Value Index Methodology*.
- **ANDEMOS & FENALCO-ANDI.** *Informes Mensuales del Sector Automotor y Vehículos Eléctricos e Híbridos en Colombia* (RUNT statistics).

# Cohort Depreciation & Age-Retention Curves (`DEP-VEH`)

While **`IPC-VEH`** holds vehicle age and mileage constant to isolate pure macroeconomic price inflation, **`DEP-VEH`** measures physical value retention across vehicle age cohorts ($a = 0, 1, \dots, 5+$ years) and tracks longitudinal `model_year` cohorts over time.

---

## Cross-Sectional Value Retention by Powertrain (`BEV` vs. `PHEV` vs. `HEV`)

For each model $m$ and vehicle age $a$ (normalized to reference mileage $\overline{\text{km}}_a = 12{,}000 \times a\text{ km}$), the cross-sectional retention ratio is:

$$R_{m, a, t} = \frac{\tilde{P}_{m, \text{age}=a, t}}{\tilde{P}_{m, \text{NEW}, t}}$$

with implied annualized geometric depreciation rate $1 - \left(R_{m, a, t}\right)^{1/a}$:

<iframe src="../assets/charts/depreciation_retention.html" width="100%" height="460" style="border:1px solid #e2e8f0; border-radius:8px;"></iframe>

---

## Interpreting Inflation vs. Cohort Depreciation

For an insurance actuary, fleet manager, or lender valuing a specific `model_year` cohort $y$ between $t-1$ and $t$, total expected nominal value change combines **Layer 2 Model Inflation** ($\pi_{m,t}$) and **Real Aging/Mileage Depreciation** ($\delta_{m,a,\Delta\text{km}}$):

$$\Delta \ln P_{m, y, t} \approx \underbrace{\pi_{m, t}}_{\text{IPC-VEH Layer 2}} - \underbrace{\delta_{m, a, \Delta\text{km}}}_{\text{DEP-VEH Retention Slope}}$$

Both components are published directly in `data/public/depreciation_curves.csv`.

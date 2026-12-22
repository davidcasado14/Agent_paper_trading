# Marco de analisis financiero del agente

Este documento transforma las slides S5 Project Valuation 1 y S6 Project Valuation 2 en reglas operativas para el agente.

## 1. Valoracion de empresa

La decision no debe mirar solo el precio de mercado. Debe comparar el precio con un valor razonable estimado.

Metodos incluidos como marco conceptual:

- Book Value / Balance Sheet: util como referencia de activos y solvencia, pero limitado porque mira pasado y presente.
- PBV: Market capitalization / shareholders' equity. Es una comparacion relativa; PBV bajo puede aportar margen de seguridad.
- PE: Market capitalization / net profit. Debe revisarse la calidad del beneficio y si es recurrente.
- EV/EBITDA: Enterprise value / EBITDA. Es util porque incorpora deuda y cash, y es menos dependiente de la estructura de capital que el PE.
- DCF: valor presente de free cash flows futuros descontados por WACC, mas valor terminal y cash. Es el metodo preferente cuando hay business plan creible.

## 2. WACC

WACC es la tasa minima de retorno exigida por proveedores de capital. En DCF, si WACC sube, el valor intrinseco baja; si WACC baja, el valor intrinseco sube.

Formula full model:

WACC = E/V * Re + D/V * Rd * (1 - tax rate)

Donde:

- Re / Ke: cost of equity.
- Rd / Kd / Ki: cost of debt.
- E: market value of equity.
- D: market value of debt.
- V: E + D.

Cost of equity por CAPM:

Re = risk-free rate + beta * market risk premium

## 3. Reglas de calidad de negocio

Las slides S6 resumen estos criterios:

- Revenue growth > 10% anual.
- EBITDA margin mejorando.
- Net profit margin mejorando.
- ROA > 6%.
- ROE > 10%.
- Financial leverage > 1.2 y < 4.0.
- Financial debt / total assets < 50%.
- Moats / competitive advantage significativo.
- Intrinsic value per share al menos 25% por encima del precio.

## 4. Regla de decision principal

De las slides:

- Si el upside al target es > 25%, BUY.
- Si esta entre 10% y 25%, HOLD.
- Si es < 10%, SELL.

El agente no aplica esta regla aislada. La combina con:

- Calidad del negocio.
- Riesgo de balance.
- Momentum y volatilidad de precio.
- Limites de posicion, stop loss y take profit.

## 5. Como alimentar el agente

Para cada ticker, puedes completar en `config.json`:

- `intrinsic_value_eur` o `target_price_eur`.
- `expected_upside_pct` si no tienes target exacto.
- `revenue_growth_pct`.
- `ebitda_margin_trend`: improving, stable, declining.
- `net_margin_trend`: improving, stable, declining.
- `roa_pct`.
- `roe_pct`.
- `financial_leverage`.
- `debt_to_assets_pct`.
- `wacc_pct`.
- `moat`: none, weak, moderate, significant.

Cuantos mas datos reales metas, mas se acercara a un analisis fundamental. Si faltan campos, el agente baja la confianza.

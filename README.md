# Agente IA Paper Trading

App local para simular un agente de trading con capital inicial de 1000 EUR. El agente usa reglas de analisis financiero inspiradas en las slides S5 y S6 de Project Valuation, precios de mercado desde Yahoo Finance Chart API y una cartera paper trading persistida en SQLite.

Ahora incluye dos agentes paper separados:

- `Conservador`: usa las reglas de valoracion de las slides S5/S6 y mantiene el enfoque fundamental.
- `Short term agresivo`: empieza con otros 1000 EUR, no usa las slides y toma decisiones tecnicas de corto plazo con mas riesgo.

## Ejecutar

```bash
cd "/Users/david/Desktop/Agente IA Paper trading"
python3 app.py
```

Luego abre:

```text
http://localhost:8000
```

## Ejecutar una ronda sin dashboard

Para automatizaciones o ejecuciones puntuales:

```bash
./run_tick.sh conservative
./run_tick.sh short_term
./run_tick.sh all
```

Cada ronda actualiza precios, toma decisiones, ejecuta paper trades si procede y guarda snapshots en `data/paper_trading.sqlite3`.

## Arranque automatico local

El proyecto esta instalado como LaunchAgents de macOS:

- `com.david.papertrading.conservative`: comprueba cada 5 minutos si toca una ronda conservadora; la ejecuta como maximo una vez por hora.
- `com.david.papertrading.shortterm`: ejecuta el short term cada 5 minutos.
- `com.david.papertrading.dashboard`: arranca y mantiene disponible el dashboard local.

Se cargan al iniciar sesion y siguen funcionando mientras el Mac este despierto. Si el portatil esta apagado o dormido, no ejecutan rondas; al despertar y volver a tener la sesion activa, macOS retoma los intervalos.

Los plist fuente estan en `launchd/` y la copia activa esta en `~/Library/LaunchAgents/`. Los logs se guardan en `logs/`.

El dashboard no necesita estar abierto. Cuando lo abras, leera la SQLite con el historico acumulado.

## Que hace

- Arranca con 1000 EUR de cash paper.
- Descubre un universo dinamico: posiciones abiertas, tickers detectados en noticias financieras y una cesta amplia rotativa de acciones grandes.
- Actualiza precios reales cuando hay internet.
- Si no puede obtener datos, usa precios demo para que el dashboard siga funcionando.
- No ejecuta compras ni ventas fuera del horario de mercado del ticker; en fin de semana solo observa y guarda decisiones.
- Al abrir el dashboard, refresca los precios reales de las posiciones abiertas y calcula el P/L contra el precio medio de compra.
- Si no puede obtener precio real, no ejecuta operaciones con datos demo; mantiene el ultimo precio real cacheado.
- El conservador usa fuentes publicas sin API key para fundamentales: SEC EDGAR en acciones USA y filings ESEF de `filings.xbrl.org` en las europeas mapeadas por LEI.
- Compra, vende o mantiene segun reglas de valoracion, calidad de negocio, momentum y riesgo.
- Guarda operaciones, posiciones, decisiones y snapshots en `data/paper_trading.sqlite3`.
- Mantiene cash, cartera, operaciones y curva de equity por agente.

## Reglas inspiradas en las slides

La logica esta documentada en `knowledge/financial_analysis_framework.md` y parametrizada en `config.json`.

Resumen:

- Upside estimado > 25%: candidato a compra.
- Upside entre 10% y 25%: mantener / vigilar.
- Upside < 10%: vender o evitar nuevas compras.
- Crecimiento de ingresos > 10% anual suma calidad.
- ROA > 6% y ROE > 10% suman calidad.
- Financial leverage entre 1.2 y 4.0 se considera razonable.
- Financial debt / total assets < 50% reduce riesgo.
- WACC mayor reduce el valor intrinseco en DCF y penaliza el score.
- Moats / ventaja competitiva significativa mejora la conviccion.

## Configuracion

Edita `config.json` para cambiar:

- Agentes disponibles y capital inicial de cada uno.
- Universo dinamico: tamano maximo por ciclo, cesta amplia, fuentes RSS de noticias y aliases de empresas.
- Capital inicial.
- Intervalo de analisis.
- Limites de riesgo.
- Supuestos manuales de valoracion por empresa.

Los campos `intrinsic_value_eur`, `target_price_eur` o `expected_upside_pct` son importantes si quieres que el agente tome decisiones mas fundamentales. Si no los das, el agente usa una combinacion conservadora de calidad y tendencia, pero tendra menos conviccion.

Para acciones USA, el agente intenta rellenar esos datos automaticamente con SEC EDGAR. Para Europa, usa un mapeo inicial `ticker -> LEI` en `config.json` y extrae conceptos IFRS desde `filings.xbrl.org` cuando el filing publica datos estandar suficientes.

Para precargar fundamentales sin esperar a las rondas:

```bash
./preload_fundamentals.py --limit 80
```

## Agente short term

El agente `short_term` es de paper trading agresivo. No se basa en las slides. Mira momentum reciente, breakout de maximos de corto plazo y volatilidad. Sus parametros por defecto son:

- Stop loss: -2.5%.
- Take profit: +3.5%.
- Hasta 40% del equity por posicion.
- Hasta 55% del cash disponible por entrada.
- Maximo 8 posiciones abiertas.

Esto aumenta la rotacion y el riesgo. Es una simulacion educativa, no una garantia de beneficios.

## Universo dinamico

El agente ya no depende de una watchlist fija. En cada ciclo construye una lista activa con:

- Acciones que ya tienes en cartera, para poder vender o mantener.
- Tickers detectados en titulares RSS recientes.
- Una cesta amplia y rotativa de acciones grandes de EE. UU., Europa y Espana.
- Los mercados abiertos tienen prioridad para evitar ciclos mirando solo bolsas cerradas.

El limite por defecto es `35` simbolos por ciclo para mantenerlo rapido. Puedes cambiarlo en `dynamic_universe.max_symbols_per_cycle`.

Si una noticia menciona una empresa por nombre y no por ticker, el agente usa `news_aliases` y aliases internos como Microsoft -> MSFT, Inditex -> ITX.MC, Santander -> SAN.MC.

## Aviso

Esto es paper trading y material educativo, no asesoramiento financiero. Las fuentes publicas pueden fallar o tener retrasos. Antes de usar una estrategia con dinero real, hace falta validarla con datos historicos, costes, liquidez, impuestos y control de riesgo mucho mas estricto.

## Ejecucion cloud sin el portatil

El proyecto incluye workflows para GitHub Actions y GitHub Pages. El workflow de agentes se despierta cada cinco minutos; ejecuta el short term en cada ronda y el conservador solo cuando han pasado 3600 segundos. El estado se guarda en una fila JSON de Supabase para que las posiciones, operaciones, decisiones y snapshots sobrevivan entre ejecuciones.

Configuracion necesaria:

1. Crea un proyecto gratuito de Supabase y ejecuta `supabase/schema.sql` en el SQL Editor.
2. En GitHub, crea estos Secrets del repositorio: `SUPABASE_URL`, `SUPABASE_SECRET_KEY` y `SUPABASE_ANON_KEY`. En proyectos antiguos también se acepta `SUPABASE_SERVICE_ROLE_KEY` en lugar de `SUPABASE_SECRET_KEY`.
3. Ejecuta manualmente `Paper trading agents` una primera vez desde la pestaña Actions.
4. Activa GitHub Pages con la fuente `GitHub Actions` y ejecuta `Publish paper trading dashboard`.

No subas `data/paper_trading.sqlite3`, logs ni claves. El `.gitignore` ya excluye esos archivos. El repositorio debe mantenerse publico para usar gratuitamente los runners estandar de GitHub Actions; el contenido de paper trading no contiene credenciales.

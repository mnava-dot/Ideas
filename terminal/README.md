# Terminal tipo Bloomberg con IA

Implementación de la guía *Build Your Own Bloomberg Terminal With AI*: datos
públicos en una base que tú controlas, un analista de IA que solo responde con
números de tus herramientas, y una pantalla con brief diario.

**Tus datos son tuyos. El modelo lo rentas.**

```
SEC EDGAR   FRED   Precios   Feed de filings
     \        |       |        /
      COLECTORES  (Python, programados)        collectors/
              |
      BASE  (DuckDB, cada fila con fecha)      store/terminal.duckdb
              |
      SERVIDOR MCP  (6 herramientas, solo lectura)   tools/mcp_server.py
              |
      ANALISTA IA  (cualquier modelo, cita cada número)  analyst/
          /       |        \
     Screener   Brief    Alertas               screens/  briefs/
```

| Tecla | En Bloomberg | Tu capa | Fuente | Comando |
|---|---|---|---|---|
| DES FA | Perfil, financieros | Fundamentales | SEC EDGAR | `collect edgar` |
| ECO | Datos económicos | Macro | FRED, ALFRED | `collect fred` |
| GP WEI | Gráficas, índices | Precios | Alpaca, Massive | `collect prices` |
| CN TOP | Noticias de empresas | Feed de eventos | Filings de EDGAR | `watch` |
| EQS | Screening | Screener | Tu propia base | herramienta `screen` |
| &lt;GO&gt; | Cualquier comando | Analista IA | MCP, cualquier modelo | `ask`, `mcp` |

## Pruébalo ya, sin claves (datos ficticios)

```bash
cd terminal
pip install -r requirements.txt
python cli.py demo                        # base DEMO con empresas ficticias ZZ*
TERMINAL_DEMO=1 python cli.py serve       # http://127.0.0.1:8000
```

La pantalla muestra una etiqueta **DEMO · datos ficticios** mientras usas esa base.

## Tu primer fin de semana (datos reales)

1. `cp .env.example .env` y llena:
   - `SEC_USER_AGENT="Tu Nombre tu@correo.com"` (la SEC lo exige; no hay clave)
   - `FRED_API_KEY` gratis en fredaccount.stlouisfed.org/apikeys
   - `ALPACA_KEY_ID` / `ALPACA_SECRET_KEY` (plan Basic gratis) o `MASSIVE_API_KEY` (massive.com, plan gratis: cierres diarios, 2 años, 5 llamadas/min; `MASSIVE_PER_MIN` si tienes plan de pago). Con precios, la pantalla calcula valor de mercado, P/U y P/Ventas usando las acciones en circulación de la portada del último filing.
   - Para el analista: `ant auth login` o `ANTHROPIC_API_KEY`
2. Edita `watchlist.txt` (empieza con diez nombres) e `indices.txt`.
3. Construye capa por capa. Cada paso funciona solo:

```bash
python cli.py collect edgar     # 1 · hechos de la SEC, nunca sobreescritos
python cli.py collect fred      # 2 · macro + primera impresión + calendario
python cli.py collect prices    # 3 · barras diarias crudas + splits/dividendos
python cli.py collect texts     #     texto de 8-K/10-Q/10-K para search_filing
python cli.py watch             # 4 · alertas de filings cada minuto (Ctrl+C para salir)
python cli.py ask "¿Cómo se movió el margen bruto de AAPL en los últimos cuatro trimestres?"   # 5
python cli.py brief --ai        # 6 · brief matutino -> briefs/AAAA-MM-DD.md
python cli.py serve             # 6 · la pantalla
```

4. Prográmalo: `python cli.py schedule` imprime las líneas de crontab
   (EDGAR de noche, FRED en la mañana, precios después del cierre, brief a las 8:00 ET,
   `watch` como proceso continuo).

## Conectar el analista a Claude u otro modelo (MCP)

Claude Code:

```bash
claude mcp add terminal -- python /ruta/a/terminal/tools/mcp_server.py
```

Claude Desktop (`claude_desktop_config.json`):

```json
{ "mcpServers": { "terminal": { "command": "python", "args": ["/ruta/a/terminal/tools/mcp_server.py"] } } }
```

El servidor manda `analyst/rules.md` como instrucciones. Para otro cliente por
HTTP: `python cli.py mcp --http 8765`.

| Herramienta MCP | Qué devuelve |
|---|---|
| `get_financials` | Hechos de tu base con fecha de presentación, TTM y trimestres |
| `get_filings` | Filings de una empresa, con enlaces |
| `search_filing` | Pasajes que coinciden en el texto de los filings |
| `get_macro` | Último valor, primera impresión, revisión y próxima publicación |
| `get_prices` | Barras de tu base (ajustadas por splits al leer) |
| `screen` | Muestra el SQL y luego lo corre (solo SELECT) |

## Lo que hace bien cada capa (y que la mayoría hace mal)

- **Fecha en cada número.** `facts` guarda forma, periodo, `filed` y número de
  acceso; nunca se sobreescribe. `as_of="first"` = lo que se sabía entonces;
  `"latest"` = lo que es cierto hoy.
- **TTM correcto.** Los 10-Q vienen acumulados en el año:
  `TTM = último año completo + YTD actual − YTD del año anterior`
  (`store/fundamentals.py`). Las partidas de balance usan el último valor.
- **Primera impresión.** Por cada observación macro se guarda el valor de hoy (FRED)
  y el primero publicado (ALFRED). `revisión = último − primera impresión`.
  `T10Y2Y < 0` = curva invertida; la pantalla lo marca.
- **UTC al guardar, ET al mostrar.** Precios crudos; splits y dividendos en
  su propia tabla, ajustando al leer.
- **La noticia más rápida es el filing.** `watch` sondea el feed de EDGAR de
  8-K y Form 4 cada minuto, de 6 a.m. a 10 p.m. ET en días hábiles, deduplica por
  número de acceso, filtra tu watchlist y manda una línea:
  empresa, item, qué cambió y el enlace. Con `--ai`, Claude lee el filing y
  resume qué cambió. Para recibirla en el teléfono pon `ALERT_WEBHOOK_URL`
  (p. ej. un tema de ntfy.sh o un webhook de Slack).
- **Ver, nunca tocar.** Las herramientas abren DuckDB en modo solo lectura y
  `screen` rechaza todo lo que no sea un SELECT.
- **La revisión de los viernes.** `python cli.py friday --verify` toma 10 números
  al azar y los compara contra la API de la SEC. Diez de diez = confianza ganada.

## La pantalla

Seis paneles y una barra de preguntas. La barra acepta preguntas en lenguaje
natural o comandos estilo Bloomberg: `AAPL GP`, `AAPL FA`, `ECO`, `TOP`,
`EQS SELECT ...`. En la gráfica, cada ■ es una fecha de filing (clic = abrir).

## Estructura

```
terminal/
  cli.py            todos los comandos
  config.py         claves (.env), watchlist, series
  collectors/       edgar, fred, prices, filings
  store/            schema.sql, terminal.duckdb, cálculos de fundamentales
  tools/            core.py (6 herramientas), mcp_server.py
  analyst/          rules.md, llm.py (Claude), brief.py
  screens/          app.py + static/index.html
  briefs/           un brief.md por mañana
  tests/            pruebas sin red (python -m pytest tests)
```

## Costo

| | Bloomberg | Tu terminal |
|---|---|---|
| Costo al año | $33,840 | $0 (plan gratis) o $1,188 (Alpaca Algo Trader Plus) + IA |
| Base de datos | Suya | Tuya, cada fila |
| Modelo de IA | El que elijan | Cualquiera: cambia `ANALYST_MODEL` |
| Bonos, chat | Sí | Todavía no |

## Notas

- Uso justo de la SEC: máximo 10 solicitudes/segundo (aquí 8) con User-Agent
  declarado. Para el mercado completo usa el ZIP nocturno de `companyfacts`.
- El feed gratis de Alpaca es IEX (un solo exchange: precios reales, volumen
  parcial). Cambia `ALPACA_FEED=sip` al pagar el feed completo; el código no cambia.
- Siguientes pasos de la guía: posiciones de tu broker como panel, cadenas de
  opciones, alertas al teléfono y memoria de preguntas anteriores.

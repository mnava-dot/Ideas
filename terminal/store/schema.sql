-- Un solo archivo DuckDB. Cada fila lleva fecha y fuente. Nunca se sobreescribe.

CREATE TABLE IF NOT EXISTS companies (
    ticker      VARCHAR PRIMARY KEY,
    cik         VARCHAR NOT NULL,          -- 10 dígitos con ceros a la izquierda
    name        VARCHAR,
    updated_at  TIMESTAMP                  -- UTC
);

-- facts: un número reportado y su fecha de presentación (SEC XBRL companyfacts)
CREATE TABLE IF NOT EXISTS facts (
    fact_id       VARCHAR PRIMARY KEY,     -- cik|taxonomy|tag|unit|start|end|accn
    cik           VARCHAR NOT NULL,
    ticker        VARCHAR,
    taxonomy      VARCHAR NOT NULL,        -- us-gaap, ifrs-full, dei
    tag           VARCHAR NOT NULL,        -- p.ej. Revenues
    label         VARCHAR,
    unit          VARCHAR NOT NULL,        -- USD, shares, USD/shares
    period_start  DATE,                    -- NULL en partidas de balance (un solo día)
    period_end    DATE NOT NULL,
    value         DOUBLE NOT NULL,
    fy            INTEGER,
    fp            VARCHAR,                 -- FY, Q1, Q2, Q3
    form          VARCHAR,                 -- 10-K, 10-Q, 20-F...
    filed         DATE NOT NULL,           -- cuándo se hizo público
    accn          VARCHAR NOT NULL,        -- número de acceso del filing
    frame         VARCHAR,
    source        VARCHAR DEFAULT 'SEC EDGAR companyfacts',
    collected_at  TIMESTAMP                -- UTC
);

-- observations: un valor macro y su vintage (FRED = último, ALFRED = primera impresión)
CREATE TABLE IF NOT EXISTS series (
    series_id     VARCHAR PRIMARY KEY,
    title         VARCHAR,
    units         VARCHAR,
    frequency     VARCHAR,
    release_id    INTEGER,
    release_name  VARCHAR,
    last_updated  VARCHAR
);

CREATE TABLE IF NOT EXISTS observations (
    series_id       VARCHAR NOT NULL,
    date            DATE NOT NULL,         -- periodo observado
    value           DOUBLE,                -- NULL si FRED publica "."
    vintage         VARCHAR NOT NULL,      -- 'latest' o 'first'
    realtime_start  DATE NOT NULL,         -- desde cuándo el mundo vio este valor
    realtime_end    DATE,
    source          VARCHAR,               -- FRED / ALFRED
    collected_at    TIMESTAMP,
    PRIMARY KEY (series_id, date, vintage, realtime_start)
);

CREATE TABLE IF NOT EXISTS release_dates (
    release_id    INTEGER NOT NULL,
    release_name  VARCHAR,
    date          DATE NOT NULL,
    PRIMARY KEY (release_id, date)
);

-- bars: un día de precios crudos para un ticker
CREATE TABLE IF NOT EXISTS bars (
    ticker        VARCHAR NOT NULL,
    date          DATE NOT NULL,           -- día de sesión (America/New_York)
    ts_utc        TIMESTAMP,               -- marca de la barra, UTC
    open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE,
    volume        DOUBLE,
    vwap          DOUBLE,
    source        VARCHAR NOT NULL,        -- alpaca / massive
    feed          VARCHAR,                 -- iex / sip
    collected_at  TIMESTAMP,
    PRIMARY KEY (ticker, date, source)
);

-- splits y dividendos en su propia tabla; se ajusta al leer, nunca al guardar
CREATE TABLE IF NOT EXISTS corporate_actions (
    ticker      VARCHAR NOT NULL,
    ex_date     DATE NOT NULL,
    kind        VARCHAR NOT NULL,          -- split / dividend
    ratio       DOUBLE,                    -- split: nuevas/anteriores (4 = 4x1)
    amount      DOUBLE,                    -- dividendo en efectivo por acción
    source      VARCHAR,
    collected_at TIMESTAMP,
    PRIMARY KEY (ticker, ex_date, kind)
);

-- filings: un filing, su forma y número de acceso
CREATE TABLE IF NOT EXISTS filings (
    accn          VARCHAR PRIMARY KEY,
    cik           VARCHAR,
    ticker        VARCHAR,
    company       VARCHAR,
    form          VARCHAR,
    items         VARCHAR,                 -- '2.02,9.01' para 8-K
    filing_date   DATE,
    accepted_at   TIMESTAMP,               -- UTC
    report_date   DATE,
    url           VARCHAR,
    primary_doc   VARCHAR,
    source        VARCHAR,                 -- submissions / latest-feed
    collected_at  TIMESTAMP
);

CREATE TABLE IF NOT EXISTS filing_text (
    accn      VARCHAR NOT NULL,
    chunk_no  INTEGER NOT NULL,
    text      VARCHAR,
    PRIMARY KEY (accn, chunk_no)
);

CREATE TABLE IF NOT EXISTS alerts (
    accn        VARCHAR PRIMARY KEY,       -- dedupe por número de acceso
    line        VARCHAR,
    score       DOUBLE,
    created_at  TIMESTAMP
);

-- métricas derivadas para el screener; cada una cita su filing de origen
CREATE TABLE IF NOT EXISTS metrics (
    ticker      VARCHAR NOT NULL,
    metric      VARCHAR NOT NULL,
    value       DOUBLE,
    unit        VARCHAR,                   -- USD, TWD... (NULL en razones)
    period_end  DATE,
    filed       DATE,
    accn        VARCHAR,
    form        VARCHAR,
    note        VARCHAR,
    computed_at TIMESTAMP,
    PRIMARY KEY (ticker, metric)
);

-- vista ancha para que el screener escriba SQL simple
CREATE OR REPLACE VIEW screen_universe AS
SELECT ticker,
       max(CASE WHEN metric='revenue_ttm'        THEN unit END)  AS currency,
       max(CASE WHEN metric='revenue_ttm'        THEN value END) AS revenue_ttm,
       max(CASE WHEN metric='revenue_growth_yoy' THEN value END) AS revenue_growth_yoy,
       max(CASE WHEN metric='net_income_ttm'     THEN value END) AS net_income_ttm,
       max(CASE WHEN metric='gross_margin_ttm'   THEN value END) AS gross_margin_ttm,
       max(CASE WHEN metric='operating_margin_ttm' THEN value END) AS operating_margin_ttm,
       max(CASE WHEN metric='total_liabilities'  THEN value END) AS total_liabilities,
       max(CASE WHEN metric='stockholders_equity' THEN value END) AS stockholders_equity,
       max(CASE WHEN metric='debt_to_equity'     THEN value END) AS debt_to_equity,
       max(CASE WHEN metric='eps_diluted_ttm'    THEN value END) AS eps_diluted_ttm,
       max(filed) AS latest_filed
FROM metrics GROUP BY ticker;

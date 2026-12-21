"""Las seis herramientas del analista. Para el modelo, ESTO es toda la terminal.

Todas abren la base en modo solo lectura: no pueden escribir, tocar una cuenta
ni colocar una orden. Cada número que devuelven trae su fuente y su fecha.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta

import duckdb

from collectors.filings import ITEM_INFO, score
from store import db
from store import fundamentals as fx

NOT_IN_DATA = "not in my data"


def _ticker(t: str) -> str:
    return (t or "").strip().upper()


# 1 ---------------------------------------------------------------------------
def get_financials(ticker: str, concepts: list[str] | None = None, as_of: str = "latest",
                   n_quarters: int = 4) -> dict:
    """Fundamentales de una empresa desde tu base (SEC XBRL).

    Devuelve por concepto: TTM (o último balance), los últimos trimestres y las
    fuentes (forma, filed, accn). as_of='first' usa el primer valor presentado
    (lo que se sabía entonces); 'latest' usa la última versión (lo que es cierto hoy).
    Conceptos: revenue, cost_of_revenue, gross_profit, operating_income, net_income,
    eps_diluted, total_liabilities, stockholders_equity, total_assets, long_term_debt, cash.
    """
    t = _ticker(ticker)
    concepts = concepts or ["revenue", "gross_profit", "operating_income", "net_income",
                            "eps_diluted", "total_liabilities", "stockholders_equity", "cash"]
    with db.read() as con:
        facts = db.rows(con, "SELECT * FROM facts WHERE ticker=? AND taxonomy IN ('us-gaap','ifrs-full')", [t])
        company = db.rows(con, "SELECT * FROM companies WHERE ticker=?", [t])
        metrics = db.rows(con, "SELECT metric, value, unit, period_end, filed, accn, form, note FROM metrics WHERE ticker=?", [t])
    if not facts:
        return {"ticker": t, "result": NOT_IN_DATA}
    facts = fx.dedupe(facts, as_of)
    out: dict = {"ticker": t, "company": company[0] if company else None, "as_of": as_of,
                 "source": "SEC EDGAR companyfacts (XBRL)", "concepts": {}}
    for c in concepts:
        if c not in fx.CONCEPTS:
            out["concepts"][c] = {"result": f"concepto desconocido; usa uno de {list(fx.CONCEPTS)}"}
            continue
        rows = fx.pick_tag(facts, c)
        rows = fx.money_rows(rows, c == "eps_diluted")
        unit = rows[0]["unit"] if rows else None
        if not rows:
            out["concepts"][c] = {"result": NOT_IN_DATA}
            continue
        entry: dict = {"tag": rows[0]["tag"], "unit": unit}
        if c in fx.FLOW:
            entry["ttm"] = fx.ttm(rows) or NOT_IN_DATA
            entry["quarters"] = fx.quarters(rows, n_quarters) or NOT_IN_DATA
        else:
            entry["latest"] = fx.latest_instant(rows) or NOT_IN_DATA
        out["concepts"][c] = entry
    out["derived_metrics"] = [{**m, "note": json.loads(m["note"])["method"] if m.get("note") else None}
                              for m in metrics]
    return out


# 2 ---------------------------------------------------------------------------
def get_filings(ticker: str | None = None, forms: list[str] | None = None, since: str | None = None,
                limit: int = 20) -> dict:
    """Filings de una empresa (o de toda la watchlist si ticker es None), con enlace,
    forma, items del 8-K y hora de aceptación en UTC."""
    sql = "SELECT ticker, company, form, items, filing_date, accepted_at, accn, url, source FROM filings WHERE 1=1"
    params: list = []
    if ticker:
        sql += " AND ticker=?"
        params.append(_ticker(ticker))
    if forms:
        sql += f" AND form IN ({','.join('?' * len(forms))})"
        params += forms
    if since:
        sql += " AND coalesce(accepted_at, filing_date::TIMESTAMP) >= ?::TIMESTAMP"
        params.append(since)
    sql += " ORDER BY coalesce(accepted_at, filing_date::TIMESTAMP) DESC LIMIT ?"
    params.append(min(int(limit), 200))
    with db.read() as con:
        rows = db.rows(con, sql, params)
    for r in rows:
        codes = [c for c in (r.get("items") or "").split(",") if c]
        r["item_labels"] = [f"{c} {ITEM_INFO.get(c, ('', 0))[0]}".strip() for c in codes]
    return {"source": "SEC EDGAR", "filings": rows or NOT_IN_DATA}


# 3 ---------------------------------------------------------------------------
def search_filing(query: str, ticker: str | None = None, form: str | None = None, limit: int = 8) -> dict:
    """Pasajes del texto de los filings que contienen TODAS las palabras de la consulta."""
    terms = [w for w in re.findall(r"[\w.%-]+", query.lower()) if len(w) > 2][:6]
    if not terms:
        return {"result": "consulta vacía"}
    sql = ("SELECT f.ticker, f.form, f.filing_date, f.accn, f.url, t.chunk_no, t.text "
           "FROM filing_text t JOIN filings f USING (accn) WHERE " +
           " AND ".join("lower(t.text) LIKE ?" for _ in terms))
    params: list = [f"%{w}%" for w in terms]
    if ticker:
        sql += " AND f.ticker=?"
        params.append(_ticker(ticker))
    if form:
        sql += " AND f.form=?"
        params.append(form)
    sql += " ORDER BY f.filing_date DESC LIMIT ?"
    params.append(min(int(limit), 30))
    with db.read() as con:
        rows = db.rows(con, sql, params)
    for r in rows:
        text = r.pop("text")
        i = text.lower().find(terms[0])
        r["passage"] = ("…" if i > 200 else "") + text[max(0, i - 200): i + 400] + "…"
    return {"source": "Texto de filings SEC guardado en tu base", "query": query, "matches": rows or NOT_IN_DATA}


# 4 ---------------------------------------------------------------------------
def get_macro(series_ids: list[str], history: int = 0) -> dict:
    """Para cada serie: último valor, primera impresión (ALFRED), revisión, cambio
    contra la observación anterior y próxima fecha de publicación."""
    out = {}
    with db.read() as con:
        for sid in [s.upper() for s in series_ids]:
            meta = db.rows(con, "SELECT * FROM series WHERE series_id=?", [sid])
            latest = db.rows(con, """
                SELECT date, arg_max(value, realtime_start) AS value, max(realtime_start) AS vintage_date
                FROM observations WHERE series_id=? AND vintage='latest' AND value IS NOT NULL
                GROUP BY date ORDER BY date DESC LIMIT ?""", [sid, max(2, history + 1)])
            if not latest:
                out[sid] = NOT_IN_DATA
                continue
            cur, prev = latest[0], latest[1] if len(latest) > 1 else None
            first = db.rows(con, """SELECT value, realtime_start FROM observations
                WHERE series_id=? AND vintage='first' AND date=? ORDER BY realtime_start LIMIT 1""",
                            [sid, cur["date"]])
            nxt = db.rows(con, "SELECT min(date) AS d FROM release_dates WHERE release_id=? AND date>=current_date",
                          [meta[0]["release_id"] if meta else -1])
            entry = {
                "title": meta[0]["title"] if meta else None, "units": meta[0]["units"] if meta else None,
                "date": cur["date"], "latest": cur["value"], "source": "FRED", "vintage_date": cur["vintage_date"],
                "change": None if not prev else cur["value"] - prev["value"],
                "previous": prev,
                "first_print": first[0]["value"] if first else None,
                "first_print_date": first[0]["realtime_start"] if first else None,
                "revision": (cur["value"] - first[0]["value"]) if first and first[0]["value"] is not None else None,
                "next_release": nxt[0]["d"] if nxt and nxt[0]["d"] else None,
            }
            if history:
                entry["history"] = latest
            out[sid] = entry
    return {"source": "FRED / ALFRED (Fed de St. Louis)", "series": out}


# 5 ---------------------------------------------------------------------------
def get_prices(ticker: str, start: str | None = None, end: str | None = None, adjusted: bool = True) -> dict:
    """Barras diarias de tu base. Precios crudos ajustados por splits AL LEER
    (adjusted=True); la base nunca se reescribe."""
    t = _ticker(ticker)
    start = start or str(date.today() - timedelta(days=365))
    end = end or str(date.today())
    with db.read() as con:
        bars = db.rows(con, """SELECT date, open, high, low, close, volume, source, feed FROM bars
            WHERE ticker=? AND date BETWEEN ? AND ?
            QUALIFY row_number() OVER (PARTITION BY date ORDER BY source='alpaca' DESC) = 1
            ORDER BY date""", [t, start, end])
        splits = db.rows(con, "SELECT ex_date, ratio FROM corporate_actions WHERE ticker=? AND kind='split'", [t])
    if not bars:
        return {"ticker": t, "result": NOT_IN_DATA}
    if adjusted and splits:
        for b in bars:
            f = 1.0
            for s in splits:
                if s["ex_date"] > b["date"] and s["ratio"]:
                    f *= s["ratio"]
            if f != 1.0:
                for k in ("open", "high", "low", "close"):
                    b[k] = b[k] / f
                b["volume"] = b["volume"] * f
    first, last = bars[0], bars[-1]
    step = max(1, len(bars) // 400)  # no saturar al modelo
    return {"ticker": t, "source": f"{last['source']} ({last['feed']})", "adjusted_for_splits": adjusted,
            "first": {"date": first["date"], "close": first["close"]},
            "last": {"date": last["date"], "close": last["close"]},
            "change_pct": (last["close"] / first["close"] - 1) * 100 if first["close"] else None,
            "high": max(b["high"] for b in bars), "low": min(b["low"] for b in bars),
            "bars": bars[::step] if step > 1 else bars, "sampled_every_n_days": step}


# 6 ---------------------------------------------------------------------------
SCREEN_HELP = """Tablas y vistas (DuckDB, solo lectura):
- screen_universe(ticker, currency [USD, TWD...: no compares montos de distinta moneda], revenue_ttm, revenue_growth_yoy [0.2 = 20%], net_income_ttm, gross_margin_ttm,
  operating_margin_ttm, total_liabilities, stockholders_equity, debt_to_equity, eps_diluted_ttm, latest_filed)
- metrics(ticker, metric, value, unit, period_end, filed, accn, form, note)
- facts(ticker, taxonomy, tag, unit, period_start, period_end, value, fy, fp, form, filed, accn)
- bars(ticker, date, open, high, low, close, volume, source, feed)
- observations(series_id, date, value, vintage['latest'|'first'], realtime_start)
- filings(ticker, form, items, filing_date, accepted_at, accn, url)
- companies(ticker, cik, name)"""

FORBIDDEN = re.compile(r"\b(insert|update|delete|drop|create|alter|attach|detach|copy|export|import|install|load|"
                       r"pragma|set|call|checkpoint|vacuum)\b|read_\w+\(|\bhttp", re.I)


def screen(sql: str, limit: int = 200) -> dict:
    q = sql.strip().rstrip(";")
    if ";" in q or not re.match(r"(?is)^\s*(select|with)\b", q) or FORBIDDEN.search(q):
        return {"sql": sql, "error": "Solo se permite una consulta SELECT/WITH de lectura."}
    try:
        with db.read() as con:
            cur = con.execute(f"SELECT * FROM ({q}) LIMIT {min(int(limit), 500)}")
            cols = [d[0] for d in cur.description]
            data = [{c: db._jsonable(v) for c, v in zip(cols, r)} for r in cur.fetchall()]
    except duckdb.Error as exc:
        return {"sql": sql, "error": str(exc).splitlines()[0]}
    return {"sql": q, "columns": cols, "rows": data or NOT_IN_DATA,
            "source": "Tu base DuckDB (métricas derivadas de SEC EDGAR)"}


screen.__doc__ = ("Ejecuta un SELECT sobre tu base y devuelve el SQL junto con el resultado. "
                  "Solo lectura: se rechaza cualquier otra cosa.\n" + SCREEN_HELP)


# --- ayudantes para pantalla y brief (no son herramientas del modelo) -------
def top_filings(since: str | None = None, limit: int = 15) -> list[dict]:
    import config
    wl = set(config.watchlist())
    since = since or str(date.today() - timedelta(days=3))
    rows = get_filings(None, None, since, 200)["filings"]
    if rows == NOT_IN_DATA:
        return []
    for r in rows:
        r["score"] = score(r["form"] or "", r.get("items"), r["ticker"] in wl)
    rows = [r for r in rows if r["form"] in ("8-K", "8-K/A", "4", "10-K", "10-Q", "6-K", "20-F")]
    return sorted(rows, key=lambda r: (r["score"], str(r.get("accepted_at") or r["filing_date"])), reverse=True)[:limit]


def release_calendar(days: int = 14) -> list[dict]:
    with db.read() as con:
        return db.rows(con, """SELECT r.date, r.release_name, string_agg(DISTINCT s.series_id, ', ') AS series
            FROM release_dates r LEFT JOIN series s USING (release_id)
            WHERE r.date BETWEEN current_date AND current_date + ?::INTEGER
            GROUP BY 1, 2 ORDER BY 1""", [days])


TOOLS = {f.__name__: f for f in (get_financials, get_filings, search_filing, get_macro, get_prices, screen)}

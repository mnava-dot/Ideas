"""Una pantalla: seis paneles y una barra de preguntas.

    python cli.py serve        ->  http://127.0.0.1:8000

Cada panel lee de la misma base que el analista, así que la pantalla y las
respuestas siempre coinciden, hasta el último decimal.
"""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import Body, FastAPI  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse  # noqa: E402

import config  # noqa: E402
from tools import core  # noqa: E402

app = FastAPI(title="Terminal")
STATIC = Path(__file__).with_name("static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/classic")
def classic():
    return FileResponse(STATIC / "classic.html")


@app.get("/api/snapshot")
def snapshot():
    from screens.snapshot import build
    return build()


@app.get("/api/brief")
def brief():
    p = config.BRIEFS_DIR / "latest.md"
    return {"markdown": p.read_text() if p.exists() else "", "path": str(p)}


def _series(t: str, days: int):
    p = core.get_prices(t, start=str(date.today() - timedelta(days=days)))
    return p if isinstance(p.get("bars"), list) else None


@app.get("/api/watchlist")
def watchlist(days: int = 90):
    out = []
    for t in config.watchlist():
        p = _series(t, days)
        if not p:
            out.append({"ticker": t, "missing": True})
            continue
        b = p["bars"]
        prev = b[-2]["close"] if len(b) > 1 else None
        out.append({"ticker": t, "close": b[-1]["close"], "date": b[-1]["date"], "source": p["source"],
                    "pct": (b[-1]["close"] / prev - 1) * 100 if prev else None,
                    "spark": [x["close"] for x in b]})
    return out


def _annual_revenue(ticker: str) -> list[dict]:
    """Ingresos anuales (empresas extranjeras con 20-F no reportan trimestres en XBRL)."""
    from store import db, fundamentals as fx
    with db.read() as con:
        facts = db.rows(con, "SELECT * FROM facts WHERE ticker=? AND taxonomy IN ('us-gaap','ifrs-full')", [ticker.upper()])
    rows = [f for f in fx.dedupe(fx.money_rows(fx.pick_tag(facts, "revenue"))) if f["period_start"]
            and 340 <= (date.fromisoformat(str(f["period_end"])[:10]) - date.fromisoformat(str(f["period_start"])[:10])).days <= 380]
    rows = sorted(rows, key=lambda f: str(f["period_end"]))[-8:]
    return [{"period_end": str(f["period_end"])[:10], "value": f["value"], "method": "año fiscal reportado",
             "annual": True, "sources": [fx.cite(f)]} for f in rows]


@app.get("/api/chart/{ticker}")
def chart(ticker: str, days: int = 365):
    p = _series(ticker, days)
    if not p:
        # sin precios: ingresos trimestrales reales de la SEC, con sus filings
        fin = core.get_financials(ticker, ["revenue"], n_quarters=12)
        q = fin.get("concepts", {}).get("revenue", {}).get("quarters")
        if not isinstance(q, list) or len(q) < 2:  # p.ej. 20-F: solo cifras anuales
            q = _annual_revenue(ticker)
        if not isinstance(q, list) or not q:
            return {"ticker": ticker.upper(), "missing": True}
        f = core.get_filings(ticker, ["10-K", "10-Q"], q[0]["period_end"], 200)["filings"]
        f = [] if f == core.NOT_IN_DATA else f
        unit = fin["concepts"]["revenue"].get("unit") or "USD"
        annual = bool(q[0].get("annual"))
        return {"ticker": ticker.upper(), "kind": "revenue", "unit": unit,
                "label": "Ingresos del año" if annual else "Ingresos del trimestre",
                "source": "SEC EDGAR (XBRL)", "bars": [{"d": x["period_end"], "c": x["value"],
                "src": f"{x['sources'][0]['form']}, filed {x['sources'][0]['filed']}", "method": x["method"]} for x in q],
                "filings": [{"d": x["filing_date"], "form": x["form"], "items": x["item_labels"], "url": x["url"],
                             "accn": x["accn"]} for x in f]}
    f = core.get_filings(ticker, None, str(date.today() - timedelta(days=days)), 200)["filings"]
    f = [] if f == core.NOT_IN_DATA else [x for x in f if x["form"] in ("8-K", "10-K", "10-Q", "4", "8-K/A")]
    return {"ticker": ticker.upper(), "source": p["source"], "bars": [{"d": b["date"], "c": b["close"]} for b in p["bars"]],
            "filings": [{"d": x["filing_date"], "form": x["form"], "items": x["item_labels"], "url": x["url"],
                         "accn": x["accn"]} for x in f]}


@app.get("/api/markets")
def markets():
    idx = []
    for t in config.indices():
        p = _series(t, 10)
        if p and len(p["bars"]) > 1:
            a, b = p["bars"][-2], p["bars"][-1]
            idx.append({"ticker": t, "close": b["close"], "date": b["date"], "source": p["source"],
                        "pct": (b["close"] / a["close"] - 1) * 100})
        else:
            idx.append({"ticker": t, "missing": True})
    rates = core.get_macro(["DGS2", "DGS10", "T10Y2Y"])["series"]
    return {"indices": idx, "rates": rates}


@app.get("/api/macro")
def macro():
    return {"series": core.get_macro(config.FRED_SERIES)["series"], "calendar": core.release_calendar(21)}


@app.get("/api/filings")
def filings(days: int = 7):
    return core.top_filings(since=str(date.today() - timedelta(days=days)), limit=25)


@app.post("/api/screen")
def screen(payload: dict = Body(...)):
    return core.screen(payload.get("sql", ""))


@app.post("/api/ask")
def ask(payload: dict = Body(...)):
    from analyst.llm import NoClaude, ask as run_ask
    calls = []
    try:
        answer, _ = run_ask(payload.get("question", ""), on_tool=lambda n, a: calls.append({"tool": n, "input": a}))
    except NoClaude as exc:
        return JSONResponse({"answer": f"Analista IA no configurado: {exc}", "calls": []}, status_code=200)
    return {"answer": answer, "calls": calls}


_LIVE: dict = {"at": 0.0, "data": {}}


@app.get("/api/live")
def live():
    """Último trade de cada símbolo. Caché de 3 s: aunque haya varias pestañas abiertas,
    no se pasa del límite del plan gratis (200 llamadas/min)."""
    import time
    from collectors.prices import snapshot
    if time.monotonic() - _LIVE["at"] > 3:
        try:
            _LIVE["data"] = snapshot((config.watchlist() + config.indices())[:30])  # plan Basic: 30 símbolos
        except Exception:
            _LIVE["data"] = {}
        _LIVE["at"] = time.monotonic()
    return {"enabled": bool(config.ALPACA_KEY_ID), "feed": config.ALPACA_FEED, "quotes": _LIVE["data"]}


@app.get("/api/intraday/{ticker}")
def intraday(ticker: str, minutes: int = 5):
    from collectors.prices import intraday as _intraday
    try:
        return {"ticker": ticker.upper(), "bars": _intraday(ticker.upper(), minutes=minutes)}
    except Exception:
        return {"ticker": ticker.upper(), "bars": []}


@app.get("/api/status")
def status():
    from store import db
    with db.read() as con:
        counts = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                  for t in ("facts", "observations", "bars", "filings", "alerts", "metrics")}
        demo = con.execute("SELECT count(*) FROM facts WHERE source='DEMO'").fetchone()[0] > 0
    return {"db": str(config.DB_PATH), "counts": counts, "demo": demo}


@app.get("/api/fa/{ticker}")
def fa(ticker: str):
    return core.get_financials(ticker)

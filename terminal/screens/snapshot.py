"""Todo lo que la pantalla necesita, en un solo JSON (sale de las mismas herramientas
del analista, así que la pantalla y las respuestas siempre coinciden)."""
from __future__ import annotations

from datetime import date, timedelta

import config
from store import db
from store import fundamentals as fx
from tools import core
from timeutil import now_et

SERIES = ["revenue", "gross_profit", "operating_income", "net_income"]
FORMS = ("8-K", "8-K/A", "10-K", "10-Q", "20-F", "6-K", "4", "DEF 14A", "S-1", "424B2", "SC 13G", "SCHEDULE 13G")


def _annual(facts: list[dict], concept: str, n: int = 8) -> list[dict]:
    rows = fx.money_rows(fx.pick_tag(facts, concept))
    out = []
    for f in fx.dedupe(rows):
        if f["period_start"] and 340 <= (fx._d(f["period_end"]) - fx._d(f["period_start"])).days <= 380:
            out.append({"d": str(f["period_end"])[:10], "v": f["value"], "src": fx.cite(f)})
    return sorted(out, key=lambda x: x["d"])[-n:]


def _quarters(facts: list[dict], concept: str, n: int = 12) -> list[dict]:
    rows = fx.money_rows(fx.pick_tag(facts, concept))
    return [{"d": q["period_end"], "v": q["value"], "src": q["sources"][-1], "method": q["method"]}
            for q in fx.quarters(rows, n)]


def company(t: str, con) -> dict:
    facts = db.rows(con, "SELECT * FROM facts WHERE ticker=? AND taxonomy IN ('us-gaap','ifrs-full')", [t])
    info = db.rows(con, "SELECT name, cik FROM companies WHERE ticker=?", [t])
    metrics = {m["metric"]: m for m in db.rows(con, "SELECT * FROM metrics WHERE ticker=?", [t])}
    for m in metrics.values():
        m.pop("note", None)
    out = {"ticker": t, "name": info[0]["name"] if info else t, "cik": info[0]["cik"] if info else None,
           "metrics": metrics, "quarterly": {}, "annual": {}}
    for c in SERIES:
        q = _quarters(facts, c)
        if len(q) >= 2:
            out["quarterly"][c] = q
        a = _annual(facts, c)
        if a:
            out["annual"][c] = a
    cur = fx.money_rows(fx.pick_tag(facts, "revenue"))
    out["currency"] = fx.currency(cur) or "USD"
    for c in ("cash", "total_assets"):
        v = fx.concept_value(facts, c)
        if v:
            out["metrics"][c] = {"metric": c, "value": v["value"], "unit": v.get("unit"),
                                 "period_end": v["period_end"], **{k: v["sources"][-1][k] for k in ("form", "filed", "accn")}}
    fl = db.rows(con, """SELECT form, items, filing_date, accepted_at, accn, url FROM filings
        WHERE ticker=? ORDER BY coalesce(accepted_at, filing_date::TIMESTAMP) DESC LIMIT 60""", [t])
    for f in fl:
        f["labels"] = [f"{c} {core.ITEM_INFO.get(c, ('', 0))[0]}".strip()
                       for c in (f.get("items") or "").split(",") if c and c != "9.01"]
        f["score"] = core.score(f["form"] or "", f.get("items"), True)
    out["filings"] = [f for f in fl if (f["form"] or "").startswith(FORMS)][:25]
    bars = db.rows(con, """SELECT date AS d, close AS v, source, feed FROM bars WHERE ticker=? AND date >= ?
        QUALIFY row_number() OVER (PARTITION BY date ORDER BY source='alpaca' DESC)=1 ORDER BY date""",
                   [t, str(date.today() - timedelta(days=400))])
    out["prices"] = bars or None
    return out


def build() -> dict:
    with db.read() as con:
        holdings = [company(t, con) for t in config.watchlist()]
        idx = [company(t, con) for t in config.indices()]
        alerts = db.rows(con, "SELECT line, score, created_at FROM alerts ORDER BY created_at DESC LIMIT 20")
    brief = config.BRIEFS_DIR / "latest.md"
    macro = core.get_macro(config.FRED_SERIES)["series"]
    return {
        "generated_et": now_et().strftime("%Y-%m-%d %H:%M"),
        "holdings": holdings, "indices": [{"ticker": i["ticker"], "name": i["name"], "prices": i["prices"]} for i in idx],
        "top": core.top_filings(since=str(date.today() - timedelta(days=45)), limit=12),
        "macro": macro, "calendar": core.release_calendar(21), "alerts": alerts,
        "brief": brief.read_text() if brief.exists() else "",
        "demo": config.DEMO,
    }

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
    splits = db.rows(con, "SELECT ex_date, ratio FROM corporate_actions WHERE ticker=? AND kind='split' AND ratio IS NOT NULL", [t])
    for b in bars:  # crudos en la base, ajustados por split al leer
        f = 1.0
        for sp in splits:
            if str(sp["ex_date"]) > str(b["d"]):
                f *= sp["ratio"]
        b["v"] = b["v"] / f
        b["d"] = str(b["d"])
    out["prices"] = bars or None
    cover = db.rows(con, "SELECT * FROM facts WHERE ticker=? AND tag='EntityCommonStockSharesOutstanding'", [t])
    out["quote"] = quote(t, bars, out, cover)
    return out


def quote(t: str, bars: list[dict], co: dict, facts: list[dict]) -> dict | None:
    """Último cierre + valuación. Valuación solo cuando precio y fundamentales están en la
    misma moneda y por la misma acción (no ADRs que reportan en otra moneda)."""
    if not bars:
        return None
    last, prev = bars[-1], bars[-2] if len(bars) > 1 else None
    yr = [b["v"] for b in bars if b["d"] >= str(date.fromisoformat(last["d"]) - timedelta(days=365))]
    q = {"price": last["v"], "date": last["d"], "prev": prev["v"] if prev else None,
         "change": (last["v"] / prev["v"] - 1) if prev else None,
         "hi52": max(yr), "lo52": min(yr), "source": f"Massive · cierre del {last['d']}" if last["source"] == "massive"
         else f"{last['source']} ({last['feed']}) · {last['d']}"}
    sh = [f for f in facts if f["tag"] == "EntityCommonStockSharesOutstanding" and f["unit"] == "shares"]
    usd = co.get("currency") == "USD"
    if sh and usd:
        f = max(sh, key=lambda x: (str(x["period_end"]), str(x["filed"])))
        same = [x for x in sh if x["period_end"] == f["period_end"] and x["accn"] == f["accn"]]
        shares = sum(x["value"] for x in same)  # varias clases de acción en la portada se suman
        m = co["metrics"]
        q.update({"shares": shares, "shares_src": {"form": f["form"], "filed": str(f["filed"]), "accn": f["accn"],
                                                   "date": str(f["period_end"])}})
        q["mcap"] = last["v"] * shares
        eps = (m.get("eps_diluted_ttm") or {}).get("value")
        q["pe"] = last["v"] / eps if eps and eps > 0 else None
        rev = (m.get("revenue_ttm") or {}).get("value")
        q["ps"] = q["mcap"] / rev if rev else None
    elif not usd:
        q["valuation_note"] = f"Reporta en {co.get('currency')} y cotiza como ADR: no calculo P/U para no mezclar monedas."
    return q


def build() -> dict:
    with db.read() as con:
        holdings = [company(t, con) for t in config.watchlist()]
        idx = [company(t, con) for t in config.indices()]
        alerts = db.rows(con, "SELECT line, score, created_at FROM alerts ORDER BY created_at DESC LIMIT 20")
    brief = config.BRIEFS_DIR / "latest.md"
    macro = core.get_macro(config.FRED_SERIES)["series"]
    return {
        "generated_et": now_et().strftime("%Y-%m-%d %H:%M"),
        "holdings": holdings, "indices": [{"ticker": i["ticker"], "name": i["name"], "prices": i["prices"], "quote": i["quote"]} for i in idx],
        "top": core.top_filings(since=str(date.today() - timedelta(days=45)), limit=12),
        "macro": macro, "calendar": core.release_calendar(21), "alerts": alerts,
        "brief": brief.read_text() if brief.exists() else "",
        "demo": config.DEMO,
    }

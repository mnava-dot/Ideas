"""Capa 1 · Fundamentales (DES / FA) desde SEC EDGAR.

- Mapea cada ticker de la watchlist a su CIK de 10 dígitos.
- Descarga companyfacts y guarda TODOS los hechos con forma, periodo, fecha de
  presentación y número de acceso. Nunca sobreescribe: cada versión se queda.
- Descarga submissions (historial de filings) para get_filings.
- Recalcula las métricas del screener (TTM, márgenes, deuda/capital).

Límite SEC: 10 solicitudes por segundo con User-Agent declarado. Usamos 8.
"""
from __future__ import annotations

import json
import sys
from datetime import date

import requests

import config
from collectors.http import RateLimiter, get
from store import db
from store.fundamentals import compute_metrics
from timeutil import to_utc_from_et

DATA = "https://data.sec.gov"
WWW = "https://www.sec.gov"
LIMITER = RateLimiter(8)


def session() -> requests.Session:
    if not config.SEC_USER_AGENT or "@" not in config.SEC_USER_AGENT:
        sys.exit("Falta SEC_USER_AGENT en .env (\"Tu Nombre tu-correo@ejemplo.com\"). La SEC lo exige.")
    s = requests.Session()
    s.headers.update({"User-Agent": config.SEC_USER_AGENT, "Accept-Encoding": "gzip, deflate"})
    return s


def cik10(cik: int | str) -> str:
    return str(int(cik)).zfill(10)


def map_tickers(s: requests.Session, tickers: list[str]) -> dict[str, tuple[str, str]]:
    """ticker -> (CIK de 10 dígitos, nombre)."""
    data = get(s, f"{WWW}/files/company_tickers.json", limiter=LIMITER).json()
    table = {row["ticker"].upper(): (cik10(row["cik_str"]), row["title"]) for row in data.values()}
    found = {t: table[t] for t in tickers if t in table}
    missing = [t for t in tickers if t not in table]
    if missing:
        print(f"  ! sin CIK en la SEC: {', '.join(missing)}")
    with db.write() as con:
        for t, (cik, name) in found.items():
            con.execute("INSERT OR REPLACE INTO companies VALUES (?, ?, ?, ?)", [t, cik, name, db.utcnow()])
    return found


def fetch_companyfacts(s: requests.Session, cik: str) -> dict | None:
    r = get(s, f"{DATA}/api/xbrl/companyfacts/CIK{cik}.json", limiter=LIMITER)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


def facts_rows(payload: dict, ticker: str) -> list[tuple]:
    cik = cik10(payload["cik"])
    now = db.utcnow()
    out = []
    for taxonomy, tags in payload.get("facts", {}).items():
        for tag, body in tags.items():
            label = body.get("label")
            for unit, items in body.get("units", {}).items():
                for it in items:
                    if it.get("val") is None or not it.get("filed") or not it.get("accn"):
                        continue
                    start = it.get("start")
                    fid = "|".join([cik, taxonomy, tag, unit, start or "", it["end"], it["accn"]])
                    out.append((fid, cik, ticker, taxonomy, tag, label, unit, start, it["end"],
                                float(it["val"]), it.get("fy"), it.get("fp"), it.get("form"),
                                it["filed"], it["accn"], it.get("frame"), "SEC EDGAR companyfacts", now))
    return out


def store_facts(rows: list[tuple]) -> int:
    if not rows:
        return 0
    with db.write() as con:
        before = con.execute("SELECT count(*) FROM facts").fetchone()[0]
        con.executemany(
            "INSERT OR IGNORE INTO facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        return con.execute("SELECT count(*) FROM facts").fetchone()[0] - before


def fetch_submissions(s: requests.Session, cik: str, ticker: str, name: str) -> list[tuple]:
    r = get(s, f"{DATA}/submissions/CIK{cik}.json", limiter=LIMITER)
    r.raise_for_status()
    recent = r.json().get("filings", {}).get("recent", {})
    now = db.utcnow()
    out = []
    n = len(recent.get("accessionNumber", []))
    for i in range(n):
        accn = recent["accessionNumber"][i]
        doc = recent.get("primaryDocument", [""] * n)[i]
        folder = f"{WWW}/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}"
        accepted = recent.get("acceptanceDateTime", [None] * n)[i]
        out.append((accn, cik, ticker, name, recent["form"][i],
                    recent.get("items", [""] * n)[i] or None,
                    recent.get("filingDate", [None] * n)[i],
                    to_utc_from_et(accepted) if accepted else None,
                    recent.get("reportDate", [None] * n)[i] or None,
                    f"{folder}/{doc}" if doc else f"{folder}/", doc or None, "submissions", now))
    return out


def store_filings(rows: list[tuple]) -> None:
    if not rows:
        return
    with db.write() as con:
        con.executemany("INSERT OR IGNORE INTO filings VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)


def recompute_metrics(tickers: list[str] | None = None) -> int:
    with db.write() as con:
        if tickers is None:
            tickers = [r[0] for r in con.execute("SELECT DISTINCT ticker FROM facts WHERE ticker IS NOT NULL").fetchall()]
        n = 0
        for t in tickers:
            facts = db.rows(con, "SELECT * FROM facts WHERE ticker = ? AND taxonomy = 'us-gaap'", [t])
            metrics = compute_metrics(facts)
            con.execute("DELETE FROM metrics WHERE ticker = ?", [t])
            for name, m in metrics.items():
                src = m["sources"][0]
                latest_src = max(m["sources"], key=lambda x: x["filed"])
                con.execute("INSERT INTO metrics VALUES (?,?,?,?,?,?,?,?,?)",
                            [t, name, m["value"], m["period_end"], latest_src["filed"], src["accn"],
                             src["form"], json.dumps({"method": m["method"], "sources": m["sources"]}),
                             db.utcnow()])
                n += 1
        return n


def run(tickers: list[str] | None = None) -> None:
    tickers = tickers or config.watchlist()
    s = session()
    print(f"EDGAR · {len(tickers)} tickers")
    mapping = map_tickers(s, tickers)
    for t, (cik, name) in mapping.items():
        payload = fetch_companyfacts(s, cik)
        added = store_facts(facts_rows(payload, t)) if payload else 0
        store_filings(fetch_submissions(s, cik, t, name))
        print(f"  {t:6} CIK{cik}  +{added} hechos nuevos")
    n = recompute_metrics(list(mapping))
    print(f"  métricas recalculadas: {n}  ({date.today()})")

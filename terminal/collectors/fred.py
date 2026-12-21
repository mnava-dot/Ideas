"""Capa 2 · Macro (ECO) desde FRED y ALFRED (Fed de St. Louis).

Para cada serie guarda dos vintages de cada observación:
  latest -> el valor de hoy (FRED)
  first  -> la primera impresión, lo que el mercado operó (ALFRED, output_type=4
            con realtime_start/realtime_end abiertos a todo el historial)
y el calendario de próximas publicaciones de cada serie.

revisión = valor actual - primer valor impreso
"""
from __future__ import annotations

import sys
from datetime import date, timedelta

import requests

import config
from collectors.http import RateLimiter, get
from store import db

API = "https://api.stlouisfed.org/fred"
LIMITER = RateLimiter(2)  # FRED permite ~120 solicitudes/minuto
ALL_TIME = {"realtime_start": "1776-07-04", "realtime_end": "9999-12-31"}


def _call(s: requests.Session, path: str, **params) -> dict:
    params.update(api_key=config.FRED_API_KEY, file_type="json")
    r = get(s, f"{API}/{path}", limiter=LIMITER, params=params)
    r.raise_for_status()
    return r.json()


def _num(v: str):
    return None if v in (".", "", None) else float(v)


def collect_series(s: requests.Session, sid: str, start: str) -> tuple[int, int]:
    meta = _call(s, "series", series_id=sid)["seriess"][0]
    rel = _call(s, "series/release", series_id=sid).get("releases", [{}])[0]
    now = db.utcnow()
    latest = _call(s, "series/observations", series_id=sid, observation_start=start)["observations"]
    first = _call(s, "series/observations", series_id=sid, observation_start=start,
                  output_type=4, **ALL_TIME)["observations"]
    with db.write() as con:
        con.execute("INSERT OR REPLACE INTO series VALUES (?,?,?,?,?,?,?)",
                    [sid, meta.get("title"), meta.get("units_short"), meta.get("frequency_short"),
                     rel.get("id"), rel.get("name"), meta.get("last_updated")])
        before = con.execute("SELECT count(*) FROM observations").fetchone()[0]
        # 'latest' solo se guarda si el valor cambió: así queda el historial de revisiones
        known = dict(con.execute(
            "SELECT date::VARCHAR, arg_max(value, realtime_start) FROM observations "
            "WHERE series_id=? AND vintage='latest' GROUP BY 1", [sid]).fetchall())
        rows = [(sid, o["date"], _num(o["value"]), "latest", o["realtime_start"], o["realtime_end"], "FRED", now)
                for o in latest if o["date"] not in known or known[o["date"]] != _num(o["value"])]
        rows += [(sid, o["date"], _num(o["value"]), "first", o["realtime_start"], o["realtime_end"], "ALFRED", now)
                 for o in first]
        con.executemany("INSERT OR IGNORE INTO observations VALUES (?,?,?,?,?,?,?,?)", rows)
        added = con.execute("SELECT count(*) FROM observations").fetchone()[0] - before
    return added, rel.get("id")


def collect_calendar(s: requests.Session, release_ids: set[int]) -> int:
    """Próximas fechas de publicación (el panel ECO sabe qué sale antes de que salga)."""
    today = date.today()
    n = 0
    with db.write() as con:
        for rid in sorted(r for r in release_ids if r):
            data = _call(s, "release/dates", release_id=rid, realtime_start=str(today),
                         realtime_end=str(today + timedelta(days=60)),
                         include_release_dates_with_no_data="true", sort_order="asc")
            name = con.execute("SELECT release_name FROM series WHERE release_id=? LIMIT 1", [rid]).fetchone()
            for d in data.get("release_dates", []):
                con.execute("INSERT OR IGNORE INTO release_dates VALUES (?,?,?)",
                            [rid, name[0] if name else d.get("release_name"), d["date"]])
                n += 1
    return n


def run(series: list[str] | None = None, years: int = 5) -> None:
    if not config.FRED_API_KEY:
        sys.exit("Falta FRED_API_KEY en .env (gratis en fredaccount.stlouisfed.org/apikeys).")
    series = series or config.FRED_SERIES
    start = str(date.today().replace(year=date.today().year - years))
    s = requests.Session()
    print(f"FRED · {len(series)} series desde {start}")
    rels = set()
    for sid in series:
        added, rid = collect_series(s, sid, start)
        rels.add(rid)
        print(f"  {sid:14} +{added} observaciones")
    print(f"  calendario: {collect_calendar(s, rels)} fechas próximas")

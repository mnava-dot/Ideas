"""Capa 3a · Precios (GP / WEI) desde Alpaca, con Massive (antes Polygon.io) como respaldo.

Hábitos de la guía:
- Hora en UTC al guardar; la fecha de sesión se calcula en hora del Este.
- Precios CRUDOS. Splits y dividendos van en su propia tabla y se ajusta al leer:
  un split nunca reescribe tu historia.
- Plan gratis de Alpaca = feed 'iex' (un solo exchange, volumen parcial). Al pasar
  a Algo Trader Plus cambia ALPACA_FEED=sip; el código es el mismo.
"""
from __future__ import annotations

import sys
from datetime import date, datetime, timedelta, timezone

import requests

import config
from collectors.http import RateLimiter, get
from store import db
from timeutil import ET

ALPACA = "https://data.alpaca.markets"
LIMITER = RateLimiter(3)
# Plan gratis de Massive: 5 llamadas por minuto. Con plan de pago sube MASSIVE_PER_MIN.
MASSIVE_LIMITER = RateLimiter(config.MASSIVE_PER_MIN / 60)


def _massive_session() -> requests.Session:
    """La clave va en el header Authorization (no en la URL, así no queda en logs)."""
    s = requests.Session()
    s.headers["Authorization"] = f"Bearer {config.MASSIVE_API_KEY}"
    return s


def _alpaca_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"APCA-API-KEY-ID": config.ALPACA_KEY_ID,
                      "APCA-API-SECRET-KEY": config.ALPACA_SECRET_KEY})
    return s


def _session_date(ts: datetime) -> date:
    return ts.astimezone(ET).date()


def alpaca_bars(symbols: list[str], start: str) -> list[tuple]:
    s = _alpaca_session()
    now = db.utcnow()
    out, token = [], None
    while True:
        params = {"symbols": ",".join(symbols), "timeframe": "1Day", "start": start, "limit": 10000,
                  "adjustment": "raw", "feed": config.ALPACA_FEED}
        if token:
            params["page_token"] = token
        r = get(s, f"{ALPACA}/v2/stocks/bars", limiter=LIMITER, params=params)
        r.raise_for_status()
        body = r.json()
        for sym, bars in (body.get("bars") or {}).items():
            for b in bars:
                ts = datetime.fromisoformat(b["t"].replace("Z", "+00:00"))
                out.append((sym, _session_date(ts), ts.astimezone(timezone.utc).replace(tzinfo=None),
                            b["o"], b["h"], b["l"], b["c"], b["v"], b.get("vw"), "alpaca", config.ALPACA_FEED, now))
        token = body.get("next_page_token")
        if not token:
            return out


def alpaca_actions(symbols: list[str], start: str) -> list[tuple]:
    s = _alpaca_session()
    now = db.utcnow()
    r = get(s, f"{ALPACA}/v1/corporate-actions", limiter=LIMITER,
            params={"symbols": ",".join(symbols), "types": "forward_split,reverse_split,cash_dividend",
                    "start": start, "end": str(date.today()), "limit": 1000})
    if r.status_code != 200:
        print(f"  ! acciones corporativas Alpaca: HTTP {r.status_code}")
        return []
    ca = r.json().get("corporate_actions", {})
    out = []
    for kind in ("forward_splits", "reverse_splits"):
        for a in ca.get(kind, []):
            out.append((a["symbol"], a["ex_date"], "split", a["new_rate"] / a["old_rate"], None, "alpaca", now))
    for a in ca.get("cash_dividends", []):
        out.append((a["symbol"], a["ex_date"], "dividend", None, a["rate"], "alpaca", now))
    return out


def massive_bars(symbol: str, start: str) -> list[tuple]:
    s = _massive_session()
    now = db.utcnow()
    url = f"{config.MASSIVE_BASE_URL}/v2/aggs/ticker/{symbol}/range/1/day/{start}/{date.today()}"
    r = get(s, url, limiter=MASSIVE_LIMITER, params={"adjusted": "false", "sort": "asc", "limit": 50000})
    r.raise_for_status()
    out = []
    for b in r.json().get("results", []) or []:
        ts = datetime.fromtimestamp(b["t"] / 1000, tz=timezone.utc)
        # La barra diaria de Massive arranca cerca de medianoche (a veces unas horas antes en ET):
        # se redondea al día de sesión más cercano.
        out.append((symbol, _session_date(ts + timedelta(hours=12)), ts.replace(tzinfo=None), b["o"], b["h"], b["l"], b["c"],
                    b["v"], b.get("vw"), "massive", "eod", now))
    return out


def massive_actions(symbol: str, dividends: bool = False) -> list[tuple]:
    s = _massive_session()
    now = db.utcnow()
    out = []
    key = {"ticker": symbol, "limit": 1000}
    r = get(s, f"{config.MASSIVE_BASE_URL}/v3/reference/splits", limiter=MASSIVE_LIMITER, params=key)
    if r.ok:
        for a in r.json().get("results", []):
            out.append((symbol, a["execution_date"], "split", a["split_to"] / a["split_from"], None, "massive", now))
    if not dividends:
        return out
    r = get(s, f"{config.MASSIVE_BASE_URL}/v3/reference/dividends", limiter=MASSIVE_LIMITER, params=key)
    if r.ok:
        for a in r.json().get("results", []):
            out.append((symbol, a["ex_dividend_date"], "dividend", None, a.get("cash_amount"), "massive", now))
    return out


def snapshot(symbols: list[str]) -> dict:
    """Último precio en vivo (no se guarda). Usado por la pantalla."""
    if not (config.ALPACA_KEY_ID and symbols):
        return {}
    r = get(_alpaca_session(), f"{ALPACA}/v2/stocks/snapshots", limiter=LIMITER,
            params={"symbols": ",".join(symbols), "feed": config.ALPACA_FEED}, retries=1, timeout=10)
    if not r.ok:
        return {}
    out = {}
    for sym, snap in r.json().items():
        trade, prev = snap.get("latestTrade") or {}, snap.get("prevDailyBar") or {}
        out[sym] = {"price": trade.get("p"), "time_utc": trade.get("t"), "prev_close": prev.get("c"),
                    "feed": config.ALPACA_FEED, "source": "Alpaca snapshot"}
    return out


def run(symbols: list[str] | None = None, years: int = 3) -> None:
    symbols = symbols or (config.watchlist() + config.indices())
    start = str(date.today() - timedelta(days=365 * years))
    if config.ALPACA_KEY_ID:
        print(f"Precios · Alpaca feed={config.ALPACA_FEED} · {len(symbols)} símbolos desde {start}")
        bars, actions = [], []
        for i in range(0, len(symbols), 50):
            chunk = symbols[i:i + 50]
            bars += alpaca_bars(chunk, start)
            actions += alpaca_actions(chunk, start)
    elif config.MASSIVE_API_KEY:
        start = max(start, str(date.today() - timedelta(days=730)))  # plan gratis: 2 años
        print(f"Precios · Massive EOD · {len(symbols)} símbolos desde {start} "
              f"(~{len(symbols) * 2 * 60 // config.MASSIVE_PER_MIN // 60 + 1} min con {config.MASSIVE_PER_MIN} llamadas/min)")
        bars, actions = [], []
        for sym in symbols:
            got = massive_bars(sym, start)
            bars += got
            actions += massive_actions(sym)
            print(f"  {sym}: {len(got)} días" + (f", último cierre {got[-1][6]} ({got[-1][1]})" if got else ""), flush=True)
    else:
        sys.exit("Falta ALPACA_KEY_ID/ALPACA_SECRET_KEY (o MASSIVE_API_KEY) en .env.")
    with db.write() as con:
        before = con.execute("SELECT count(*) FROM bars").fetchone()[0]
        db.bulk_insert(con, "bars", bars, "OR REPLACE")
        db.bulk_insert(con, "corporate_actions", actions)
        after = con.execute("SELECT count(*) FROM bars").fetchone()[0]
    print(f"  barras: {len(bars)} recibidas, {after - before} nuevas · acciones corporativas: {len(actions)}")

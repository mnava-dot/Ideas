"""Datos SINTÉTICOS para probar la terminal sin internet ni claves.

Empresas ficticias (Acme, Globex, Initech, Umbrella) con tickers ZZ*, en una base
separada (store/demo.duckdb). Todas las filas llevan source='DEMO'. Nada de esto
es real: solo sirve para ver la terminal funcionando.
"""
from __future__ import annotations

import math
import random
from datetime import date, datetime, timedelta

import config
from store import db

COMPANIES = {
    # ticker: (cik, nombre, ingreso trimestral base $, crecimiento anual, margen bruto, deuda/capital)
    "ZZACM": ("0009900001", "Acme Corp (FICTICIA)", 2.0e9, 0.28, 0.62, 0.4),
    "ZZGLB": ("0009900002", "Globex Corp (FICTICIA)", 5.5e9, 0.06, 0.38, 1.6),
    "ZZINI": ("0009900003", "Initech Inc (FICTICIA)", 0.8e9, 0.35, 0.71, 0.2),
    "ZZUMB": ("0009900004", "Umbrella Co (FICTICIA)", 3.1e9, -0.04, 0.29, 0.9),
}
TODAY = date(2026, 12, 21) if date.today() < date(2026, 12, 21) else date.today()


def _accn(cik: str, n: int) -> str:
    return f"{cik}-{n // 1000 % 100:02d}-{n:06d}"


def _quarter_rev(base, g, year, q):
    t = (year - 2023) + (q - 1) / 4
    return base * (1 + g) ** t * (1 + 0.03 * math.sin(q))


def seed() -> None:
    random.seed(7)
    path = config.DB_PATH
    if path.exists():
        path.unlink()
    db.init()
    now = db.utcnow()
    facts, filings, texts = [], [], []
    with db.write() as con:
        for t, (cik, name, base, g, gm, de) in COMPANIES.items():
            con.execute("INSERT INTO companies VALUES (?,?,?,?)", [t, cik, name, now])
            n = 100
            for year in (2023, 2024, 2025, 2026):
                for q in (1, 2, 3, 4):
                    pend = [date(year, 3, 31), date(year, 6, 30), date(year, 9, 30), date(year, 12, 31)][q - 1]
                    form = "10-K" if q == 4 else "10-Q"
                    filed = pend + timedelta(days=55 if q == 4 else 35)
                    if filed > TODAY:
                        continue
                    n += 1
                    accn = _accn(cik, n)
                    fp = "FY" if q == 4 else f"Q{q}"
                    url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}/"

                    def add(tag, unit, start, end, val, fy=year, accn=accn, filed=filed, form=form, fp=fp):
                        fid = "|".join([cik, "us-gaap", tag, unit, str(start or ""), str(end), accn])
                        facts.append((fid, cik, t, "us-gaap", tag, tag, unit, start, end, float(val), fy, fp,
                                      form, filed, accn, None, "DEMO", now))

                    ytd = sum(_quarter_rev(base, g, year, k) for k in range(1, q + 1))
                    q3m = _quarter_rev(base, g, year, q)
                    for yy, mult in ((year, 1.0), (year - 1, 1.0)):  # periodo actual + comparativo
                        if yy < 2023:
                            continue
                        y_ytd = sum(_quarter_rev(base, g, yy, k) for k in range(1, q + 1))
                        # reexpresión: Acme corrigió FY2024 a la baja en su 10-K de 2025
                        if t == "ZZACM" and yy == 2024 and q == 4 and year == 2025:
                            y_ytd *= 0.98
                        start = date(yy, 1, 1)
                        end = pend.replace(year=yy)
                        add("Revenues", "USD", start, end, y_ytd * mult, fy=year)
                        add("GrossProfit", "USD", start, end, y_ytd * gm, fy=year)
                        add("OperatingIncomeLoss", "USD", start, end, y_ytd * (gm - 0.25), fy=year)
                        add("NetIncomeLoss", "USD", start, end, y_ytd * (gm - 0.31), fy=year)
                        add("EarningsPerShareDiluted", "USD/shares", start, end, y_ytd * (gm - 0.31) / 1e9, fy=year)
                    if q in (2, 3):
                        add("Revenues", "USD", pend - timedelta(days=90), pend, q3m)
                    equity = base * 6 * (1 + g) ** (year - 2023)
                    add("StockholdersEquity", "USD", None, pend, equity)
                    add("Liabilities", "USD", None, pend, equity * (de + 0.5))
                    add("LongTermDebt", "USD", None, pend, equity * de)
                    add("CashAndCashEquivalentsAtCarryingValue", "USD", None, pend, equity * 0.2)
                    accepted = datetime.combine(filed, datetime.min.time()) + timedelta(hours=21, minutes=5)
                    filings.append((accn, cik, t, name, form, None, filed, accepted, pend, url + "primary.htm",
                                    "primary.htm", "DEMO", now))
                    texts.append((accn, 0, f"{name} {form} for the period ended {pend}. Revenue grew driven by "
                                           f"demand. Risk factors include supply chain, competition and interest rates."))
            # 8-K y Form 4 recientes
            events = [("5.02", "Chief Financial Officer resigned effective immediately; the board appointed an interim CFO."),
                      ("1.01", "Entered into a material definitive agreement with a supplier for five years."),
                      ("2.02,9.01", "Announced results of operations for the quarter.")]
            for k, (items, txt) in enumerate(events):
                n += 1
                accn = _accn(cik, n)
                d = TODAY - timedelta(days=[1, 6, 40][k] + list(COMPANIES).index(t))
                accepted = datetime.combine(d, datetime.min.time()) + timedelta(hours=13 + k, minutes=30)
                filings.append((accn, cik, t, name, "8-K", items, d, accepted, d,
                                f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}/",
                                "ev.htm", "DEMO", now))
                texts.append((accn, 0, f"Item {items.split(',')[0]}. {txt}"))
            n += 1
            accn = _accn(cik, n)
            d = TODAY - timedelta(days=2)
            filings.append((accn, cik, t, name, "4", None, d, datetime.combine(d, datetime.min.time()) + timedelta(hours=20),
                            None, f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}/",
                            "form4.xml", "DEMO", now))
        con.executemany("INSERT OR IGNORE INTO facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", facts)
        con.executemany("INSERT OR IGNORE INTO filings VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", filings)
        con.executemany("INSERT OR IGNORE INTO filing_text VALUES (?,?,?)", texts)

        # precios: caminata aleatoria en días hábiles; ZZINI hace split 2x1
        bars = []
        for t, px in [("ZZACM", 120), ("ZZGLB", 60), ("ZZINI", 300), ("ZZUMB", 45), ("ZZIDX", 500)]:
            d = TODAY - timedelta(days=500)
            while d <= TODAY - timedelta(days=1):
                if d.weekday() < 5:
                    if t == "ZZINI" and d == date(2026, 6, 15):
                        px /= 2
                    o = px
                    px *= math.exp(random.gauss(0.0004, 0.016))
                    ts = datetime.combine(d, datetime.min.time()) + timedelta(hours=5)
                    bars.append((t, d, ts, o, max(o, px) * 1.005, min(o, px) * 0.995, px,
                                 random.randint(2, 9) * 1e6, (o + px) / 2, "alpaca", "DEMO", now))
                d += timedelta(days=1)
        con.executemany("INSERT INTO bars VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", bars)
        con.execute("INSERT INTO corporate_actions VALUES ('ZZINI','2026-06-15','split',2,NULL,'DEMO',?)", [now])

        # macro: valores ficticios con primera impresión y revisión
        rel = {"CPIAUCSL": (10, "Consumer Price Index", "M"), "UNRATE": (50, "Employment Situation", "M"),
               "PAYEMS": (50, "Employment Situation", "M"), "DFF": (18, "H.15 Selected Interest Rates", "D"),
               "DGS2": (18, "H.15 Selected Interest Rates", "D"), "DGS10": (18, "H.15 Selected Interest Rates", "D"),
               "T10Y2Y": (18, "H.15 Selected Interest Rates", "D"), "BAMLH0A0HYM2": (209, "ICE BofA Indexes", "D"),
               "VIXCLS": (195, "CBOE Market Statistics", "D")}
        level = {"CPIAUCSL": 320.0, "UNRATE": 4.3, "PAYEMS": 160000, "DFF": 3.6, "DGS2": 3.5, "DGS10": 4.1,
                 "T10Y2Y": 0.55, "BAMLH0A0HYM2": 3.1, "VIXCLS": 16.0}
        obs = []
        for sid, (rid, rname, freq) in rel.items():
            con.execute("INSERT INTO series VALUES (?,?,?,?,?,?,?)",
                        [sid, f"{sid} (DEMO)", "", freq, rid, rname, str(TODAY)])
            if freq == "M":
                y, mth, dates = TODAY.year, TODAY.month, []
                for _ in range(12):
                    mth -= 1
                    if mth == 0:
                        y, mth = y - 1, 12
                    dates.append(date(y, mth, 1))
            else:
                dates = [TODAY - timedelta(days=k) for k in range(60, 0, -1) if (TODAY - timedelta(days=k)).weekday() < 5]
            v = level[sid]
            for i, d in enumerate(sorted(set(dates))):
                v *= 1 + random.gauss(0, 0.004)
                first = v * (1 + (0.01 if sid == "PAYEMS" else 0.002))
                obs.append((sid, d, first, "first", min(TODAY, d + timedelta(days=30 if freq == "M" else 1)), None, "DEMO", now))
                obs.append((sid, d, v, "latest", min(TODAY, d + timedelta(days=60 if freq == "M" else 1)), None, "DEMO", now))
        con.executemany("INSERT OR IGNORE INTO observations VALUES (?,?,?,?,?,?,?,?)", obs)
        for rid, name in {(10, "Consumer Price Index"), (50, "Employment Situation"), (18, "H.15 Selected Interest Rates")}:
            for k in (0, 3, 9, 17):
                con.execute("INSERT OR IGNORE INTO release_dates VALUES (?,?,?)", [rid, name, TODAY + timedelta(days=k + rid % 5)])
    from collectors.edgar import recompute_metrics
    recompute_metrics(list(COMPANIES))
    print(f"Base DEMO creada en {path} (datos ficticios).")

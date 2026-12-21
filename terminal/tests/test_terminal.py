"""Pruebas sin red: usan la base DEMO (datos ficticios). Corre: python -m pytest tests"""
import os
import sys
from pathlib import Path

os.environ["TERMINAL_DEMO"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from store import demo_seed, fundamentals as fx  # noqa: E402
from tools import core  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def demo_db():
    demo_seed.seed()


def f(start, end, val, filed, accn="a", tag="Revenues"):
    return {"tag": tag, "unit": "USD", "period_start": start, "period_end": end, "value": val,
            "filed": filed, "accn": accn, "form": "10-Q"}


def test_ttm_figure3():
    # Figura 3 de la guía: 100 - 72 + 81 = 109
    facts = [f("2025-01-01", "2025-12-31", 100, "2026-02-20", "k"),
             f("2025-01-01", "2025-09-30", 72, "2025-11-01", "q24"),
             f("2026-01-01", "2026-09-30", 81, "2026-11-01", "q25")]
    assert fx.ttm(facts)["value"] == 109


def test_restatement_first_vs_latest():
    facts = [f("2024-01-01", "2024-12-31", 100, "2025-02-01", "old"),
             f("2024-01-01", "2024-12-31", 98, "2026-02-01", "new")]
    assert fx.dedupe(facts, "first")[0]["value"] == 100
    assert fx.dedupe(facts, "latest")[0]["value"] == 98


def test_screen_is_read_only():
    assert "error" in core.screen("DELETE FROM facts")
    assert "error" in core.screen("SELECT 1; DROP TABLE facts")
    assert "error" in core.screen("SELECT * FROM read_csv('x')")
    assert core.screen("SELECT count(*) AS n FROM facts")["rows"][0]["n"] > 0


def test_every_number_has_source():
    r = core.get_financials("ZZACM")
    ttm = r["concepts"]["revenue"]["ttm"]
    assert all(s["accn"] and s["filed"] and s["form"] for s in ttm["sources"])


def test_no_data_no_guess():
    assert core.get_financials("NOPE")["result"] == core.NOT_IN_DATA
    assert core.get_prices("NOPE")["result"] == core.NOT_IN_DATA


def test_split_adjusted_on_read_only():
    adj = core.get_prices("ZZINI", "2026-06-11", "2026-06-16", adjusted=True)["bars"]
    raw = core.get_prices("ZZINI", "2026-06-11", "2026-06-16", adjusted=False)["bars"]
    assert abs(adj[0]["close"] / adj[-1]["close"] - 1) < 0.2   # sin salto
    assert raw[0]["close"] / raw[-1]["close"] > 1.6            # el crudo conserva el salto


def test_macro_revision():
    m = core.get_macro(["PAYEMS"])["series"]["PAYEMS"]
    assert m["revision"] == pytest.approx(m["latest"] - m["first_print"])


def test_edgar_facts_rows():
    from collectors.edgar import facts_rows
    payload = {"cik": 320193, "facts": {"us-gaap": {"Revenues": {"label": "Revenues", "units": {"USD": [
        {"start": "2026-01-01", "end": "2026-03-31", "val": 5, "accn": "x-1", "fy": 2026, "fp": "Q1",
         "form": "10-Q", "filed": "2026-05-01"}]}}}}}
    row = facts_rows(payload, "AAPL")[0]
    assert row[1] == "0000320193" and row[13] == "2026-05-01" and row[14] == "x-1"


def test_live_change_uses_right_previous_close():
    """Snapshot de Alpaca: después del cierre el cambio es contra el día anterior; en el
    pre-market del lunes, contra el cierre del viernes."""
    from collectors.prices import _parse_snapshot
    day = {"t": "2026-12-18T05:00:00Z", "o": 850, "h": 860, "l": 800, "c": 806.37, "v": 1}
    prev = {"t": "2026-12-17T05:00:00Z", "c": 859.81}
    friday = _parse_snapshot("MU", {"latestTrade": {"t": "2026-12-18T21:59:58Z", "p": 806.37},
                                    "dailyBar": day, "prevDailyBar": prev})
    assert friday["prev_close"] == 859.81 and friday["session"] == "2026-12-18"
    monday = _parse_snapshot("MU", {"latestTrade": {"t": "2026-12-21T12:30:00Z", "p": 812.0},
                                    "dailyBar": day, "prevDailyBar": prev})
    assert monday["prev_close"] == 806.37 and monday["session"] == "2026-12-21"

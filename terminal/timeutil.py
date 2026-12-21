"""Hora: guardar en UTC, mostrar en hora del Este (America/New_York)."""
from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


def to_utc_from_et(value: str) -> datetime:
    """Normaliza una hora de EDGAR a UTC (sin tzinfo).
    - Con 'Z' u offset (submissions, feed Atom): se respeta tal cual.
      Verificado: acceptanceDateTime '...T21:30:40.000Z' = 'Accepted 16:30:40' (ET) en el índice.
    - Sin zona (páginas índice de EDGAR): es hora del Este."""
    dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ET)
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def utc_to_et_str(dt: datetime | str | None) -> str:
    if dt is None:
        return ""
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt.replace("Z", ""))
    return dt.replace(tzinfo=timezone.utc).astimezone(ET).strftime("%Y-%m-%d %H:%M ET")


def now_et() -> datetime:
    return datetime.now(ET)


def edgar_is_open(now: datetime | None = None) -> bool:
    """EDGAR acepta filings de 6 a.m. a 10 p.m. ET en días hábiles."""
    now = now or now_et()
    return now.weekday() < 5 and 6 <= now.hour < 22


def today_et() -> date:
    return now_et().date()

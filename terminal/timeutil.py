"""Hora: guardar en UTC, mostrar en hora del Este (America/New_York)."""
from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


def to_utc_from_et(value: str) -> datetime:
    """EDGAR fecha la aceptación en hora del Este. Algunos endpoints añaden una 'Z'
    aunque el reloj es ET; se interpreta como ET y se guarda en UTC sin tzinfo."""
    value = value.strip()
    if not value.endswith("Z") and ("+" in value[10:] or value[10:].count("-") > 0):
        return datetime.fromisoformat(value).astimezone(timezone.utc).replace(tzinfo=None)  # trae su offset
    dt = datetime.fromisoformat(value.replace("Z", "").split(".")[0])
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

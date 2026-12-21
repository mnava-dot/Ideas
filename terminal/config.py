"""Configuración central: rutas, claves y listas. Lee .env si existe."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


_load_dotenv(ROOT / ".env")


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


DEMO = env("TERMINAL_DEMO") == "1"
DEMO_WATCHLIST = ["ZZACM", "ZZGLB", "ZZINI", "ZZUMB"]  # empresas ficticias
DEMO_INDICES = ["ZZIDX"]

DB_PATH = Path(env("TERMINAL_DB", str(ROOT / "store" / ("demo.duckdb" if DEMO else "terminal.duckdb"))))
if not DB_PATH.is_absolute():
    DB_PATH = ROOT / DB_PATH
BRIEFS_DIR = ROOT / "briefs" / ("demo" if DEMO else "")
RULES_PATH = ROOT / "analyst" / "rules.md"

SEC_USER_AGENT = env("SEC_USER_AGENT")
FRED_API_KEY = env("FRED_API_KEY")
ALPACA_KEY_ID = env("ALPACA_KEY_ID")
ALPACA_SECRET_KEY = env("ALPACA_SECRET_KEY")
ALPACA_FEED = env("ALPACA_FEED", "iex")
MASSIVE_API_KEY = env("MASSIVE_API_KEY")
MASSIVE_PER_MIN = float(env("MASSIVE_PER_MIN", "5"))
MASSIVE_BASE_URL = env("MASSIVE_BASE_URL", "https://api.massive.com").rstrip("/")
ANALYST_MODEL = env("ANALYST_MODEL", "claude-opus-5-5")
ALERT_WEBHOOK_URL = env("ALERT_WEBHOOK_URL")

# Serie de arranque de la guía (tabla 7)
FRED_SERIES = [
    "CPIAUCSL", "UNRATE", "PAYEMS", "DFF",
    "DGS2", "DGS10", "T10Y2Y", "BAMLH0A0HYM2", "VIXCLS",
]


def _read_list(name: str) -> list[str]:
    path = ROOT / name
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        line = line.split("#", 1)[0].strip().upper()
        if line:
            out.append(line)
    return out


def watchlist() -> list[str]:
    return DEMO_WATCHLIST if DEMO else _read_list("watchlist.txt")


def indices() -> list[str]:
    return DEMO_INDICES if DEMO else _read_list("indices.txt")

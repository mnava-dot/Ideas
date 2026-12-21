"""Acceso a la base DuckDB. Escritura solo para colectores; lectura para todo lo demás."""
from __future__ import annotations

import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import duckdb

import config

SCHEMA = Path(__file__).with_name("schema.sql")


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def init(path: Path | None = None) -> None:
    path = path or config.DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(path))
    try:
        con.execute(SCHEMA.read_text())
    finally:
        con.close()


@contextmanager
def write():
    """Conexión de escritura (colectores). Crea el esquema si falta."""
    init()
    con = duckdb.connect(str(config.DB_PATH))
    try:
        yield con
    finally:
        con.close()


@contextmanager
def read():
    """Conexión de solo lectura: el analista y las pantallas nunca escriben."""
    if not config.DB_PATH.exists():
        init()
    last = None
    for _ in range(10):  # un colector puede tener el archivo un instante
        try:
            con = duckdb.connect(str(config.DB_PATH), read_only=True)
            break
        except duckdb.IOException as exc:
            last = exc
            time.sleep(0.5)
    else:
        raise last  # type: ignore[misc]
    try:
        yield con
    finally:
        con.close()


def rows(con, sql: str, params: list | tuple = ()) -> list[dict]:
    cur = con.execute(sql, params)
    cols = [d[0] for d in cur.description]
    out = []
    for r in cur.fetchall():
        out.append({c: _jsonable(v) for c, v in zip(cols, r)})
    return out


def _jsonable(v):
    if isinstance(v, datetime):
        return v.isoformat(timespec="seconds") + ("Z" if v.tzinfo is None else "")
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v


def bulk_insert(con, table: str, rows: list[tuple], mode: str = "OR IGNORE") -> None:
    """Inserción masiva rápida (executemany en DuckDB va fila por fila)."""
    if not rows:
        return
    import pandas as pd
    cols = [r[0] for r in con.execute(f"DESCRIBE {table}").fetchall()]
    df = pd.DataFrame(rows, columns=cols)
    con.register("_bulk", df)
    try:
        con.execute(f"INSERT {mode} INTO {table} SELECT * FROM _bulk")
    finally:
        con.unregister("_bulk")

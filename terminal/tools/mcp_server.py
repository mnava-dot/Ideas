"""Servidor MCP: seis herramientas, solo lectura, sobre tu base DuckDB.

Conéctalo a Claude (Claude Code / Claude Desktop) o a cualquier cliente MCP:
    python tools/mcp_server.py               # stdio
    python tools/mcp_server.py --http 8765   # streamable-http
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
from tools import core  # noqa: E402

try:  # mcp 2.x
    from mcp.server.mcpserver import MCPServer as Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as Server

RULES = config.RULES_PATH.read_text() if config.RULES_PATH.exists() else ""

mcp = Server("terminal", instructions=RULES)

try:
    from mcp.types import ToolAnnotations
    READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
except Exception:  # versiones sin anotaciones
    READ_ONLY = None


def _register(fn):
    kwargs = {"description": core.TOOLS[fn.__name__].__doc__}
    if READ_ONLY is not None:
        kwargs["annotations"] = READ_ONLY
    return mcp.tool(**kwargs)(fn)


@_register
def get_financials(ticker: str, concepts: list[str] | None = None, as_of: str = "latest",
                   n_quarters: int = 4) -> dict:
    return core.get_financials(ticker, concepts, as_of, n_quarters)


@_register
def get_filings(ticker: str | None = None, forms: list[str] | None = None, since: str | None = None,
                limit: int = 20) -> dict:
    return core.get_filings(ticker, forms, since, limit)


@_register
def search_filing(query: str, ticker: str | None = None, form: str | None = None, limit: int = 8) -> dict:
    return core.search_filing(query, ticker, form, limit)


@_register
def get_macro(series_ids: list[str], history: int = 0) -> dict:
    return core.get_macro(series_ids, history)


@_register
def get_prices(ticker: str, start: str | None = None, end: str | None = None, adjusted: bool = True) -> dict:
    return core.get_prices(ticker, start, end, adjusted)


@_register
def screen(sql: str, limit: int = 200) -> dict:
    return core.screen(sql, limit)


if __name__ == "__main__":
    if "--http" in sys.argv:
        port = int(sys.argv[sys.argv.index("--http") + 1])
        mcp.run(transport="streamable-http", port=port) if "mcpserver" in Server.__module__ else mcp.run(transport="streamable-http")
    else:
        mcp.run()

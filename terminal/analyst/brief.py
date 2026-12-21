"""Brief matutino: una página antes de la apertura, cada número citado.

Modo base (sin IA): se arma directo de las herramientas, sin huecos.
Modo --ai: el analista lo redacta con las mismas herramientas y reglas.
"""
from __future__ import annotations

from datetime import date, timedelta

import config
from tools import core
from timeutil import now_et, utc_to_et_str

BRIEF_PROMPT = """Escribe el brief matutino de hoy ({today}) usando SOLO mis herramientas:
1. Movimientos de la noche en mi watchlist ({watchlist}): último cierre vs cierre anterior.
2. Cada filing desde el último cierre, en una línea cada uno.
3. Publicaciones económicas programadas para hoy (usa get_macro para la próxima fecha).
4. Las tres cosas que más valen mi tiempo hoy, y por qué.
Cita cada número con fuente y fecha. Si falta un dato, di que no está en mis datos.
Formato: Markdown, una página, títulos cortos."""


def _fmt_pct(x):
    return "n/d" if x is None else f"{x:+.2f}%"


def moves() -> list[dict]:
    out = []
    start = str(date.today() - timedelta(days=10))
    for t in config.watchlist() + config.indices():
        p = core.get_prices(t, start=start)
        bars = p.get("bars") if isinstance(p.get("bars"), list) else []
        if len(bars) < 2:
            out.append({"ticker": t, "missing": True})
            continue
        a, b = bars[-2], bars[-1]
        out.append({"ticker": t, "close": b["close"], "date": b["date"], "prev": a["close"],
                    "prev_date": a["date"], "pct": (b["close"] / a["close"] - 1) * 100, "source": p["source"]})
    return out


def base_brief() -> str:
    today = now_et().date()
    lines = [f"# Brief matutino · {today:%Y-%m-%d}", "",
             f"_Generado {now_et():%H:%M} ET desde tu base local. Cada número lleva fuente y fecha._", ""]

    # 1. movimientos
    mv = moves()
    lines += ["## Movimientos de la noche", ""]
    if any(not m.get("missing") for m in mv):
        lines += ["| Ticker | Cierre | Cambio | Fuente |", "|---|---:|---:|---|"]
    for m in sorted([m for m in mv if not m.get("missing")], key=lambda m: -abs(m["pct"])):
        lines.append(f"| {m['ticker']} | ${m['close']:,.2f} | {_fmt_pct(m['pct'])} | "
                     f"{m['source']}, {m['prev_date']} → {m['date']} |")
    missing = [m["ticker"] for m in mv if m.get("missing")]
    if missing:
        lines.append(f"\nNo está en mis datos: {', '.join(missing)}.")

    # fundamentales de la watchlist (SEC)
    lines += ["", "## Fundamentales de tu watchlist", "",
              "| Ticker | Ingresos 12m | Crecimiento | Margen bruto | Utilidad neta 12m | Último filing |",
              "|---|---:|---:|---:|---:|---|"]
    for t in config.watchlist():
        r = core.screen(f"SELECT * FROM metrics WHERE ticker = '{t}'")["rows"]
        if r == core.NOT_IN_DATA:
            lines.append(f"| {t} | no está en mis datos | | | | |")
            continue
        m = {x["metric"]: x for x in r}
        g = lambda k, f: f(m[k]["value"]) if k in m else "n/d"  # noqa: E731
        cur = (m.get("revenue_ttm") or {}).get("unit") or "USD"
        money = lambda v: ("-" if v < 0 else "") + ("$" if cur == "USD" else cur + " ") + (  # noqa: E731
            f"{abs(v)/1e9:,.1f} B" if abs(v) >= 1e9 else f"{abs(v)/1e6:,.0f} M")
        src = max(r, key=lambda x: x["filed"] or "")
        lines.append(f"| {t} | {g('revenue_ttm', money)} | "
                     f"{g('revenue_growth_yoy', lambda v: f'{v*100:+.1f}%')} | {g('gross_margin_ttm', lambda v: f'{v*100:.1f}%')} | "
                     f"{g('net_income_ttm', money)} | {src['form']}, filed {src['filed']}, periodo al {src['period_end']} |")

    # 2. filings desde el último cierre (16:00 ET del día hábil anterior)
    last_close = today - timedelta(days=3 if today.weekday() == 0 else 1)
    since = f"{last_close} 21:00:00"  # 16:00 ET ≈ 21:00 UTC
    fl = core.get_filings(None, None, since, 100)["filings"]
    lines += ["", "## Filings desde el último cierre", ""]
    if fl == core.NOT_IN_DATA:
        lines.append("Ninguno en mis datos.")
    else:
        for f in fl:
            if f["ticker"] not in config.watchlist():
                continue
            labels = "; ".join(f["item_labels"]) or ""
            lines.append(f"- **{f['ticker']}** {f['form']} {labels} · {utc_to_et_str(f['accepted_at']) or f['filing_date']}"
                         f" · [{f['accn']}]({f['url']})")

    # 3. publicaciones de hoy
    cal = core.release_calendar(days=0)
    lines += ["", "## Publicaciones programadas hoy", ""]
    lines += [f"- {c['release_name']} ({c['series'] or 's/serie'}) · FRED calendario" for c in cal] or \
             ["Ninguna en mi calendario para hoy."]
    macro = core.get_macro(config.FRED_SERIES)["series"]
    lines += ["", "## Macro", "", "| Serie | Último | Fecha | 1ª impresión | Revisión | Próxima |",
              "|---|---:|---|---:|---:|---|"]
    for sid, m in macro.items():
        if m == core.NOT_IN_DATA:
            lines.append(f"| {sid} | no está en mis datos | | | | |")
            continue
        fp = "" if m["first_print"] is None else f"{m['first_print']:,.2f}"
        rv = "" if m["revision"] is None else f"{m['revision']:+,.2f}"
        lines.append(f"| {sid} | {m['latest']:,.2f} | {m['date']} | {fp} | {rv} | {m['next_release'] or ''} |")

    # 4. tres cosas
    top = core.top_filings(since=str(last_close), limit=3) or core.top_filings(since=str(today - timedelta(days=30)), limit=3)
    movers = sorted([m for m in mv if not m.get("missing") and m["ticker"] in config.watchlist()],
                    key=lambda m: -abs(m["pct"]))[:3]
    lines += ["", "## Las tres cosas que más valen tu tiempo", ""]
    picks = []
    for f in top:
        picks.append(f"**{f['ticker']} {f['form']}** {'; '.join(f['item_labels'])} "
                     f"(score {f['score']:.0f}, [{f['accn']}]({f['url']}))")
    for m in movers:
        picks.append(f"**{m['ticker']}** se movió {_fmt_pct(m['pct'])} ({m['source']}, {m['date']})")
    lines += [f"{i}. {p}" for i, p in enumerate(picks[:3], 1)] or ["Nada destacado en mis datos."]
    return "\n".join(lines) + "\n"


def ai_brief() -> str:
    from analyst.llm import ask
    text, _ = ask(BRIEF_PROMPT.format(today=now_et().date(), watchlist=", ".join(config.watchlist())))
    return text + "\n"


def write(use_ai: bool = False) -> str:
    text = None
    if use_ai:
        try:
            text = ai_brief()
        except Exception as exc:
            print(f"  ! analista IA no disponible ({exc}); uso el brief base")
    text = text or base_brief()
    config.BRIEFS_DIR.mkdir(parents=True, exist_ok=True)
    path = config.BRIEFS_DIR / f"{now_et().date()}.md"
    path.write_text(text)
    (config.BRIEFS_DIR / "latest.md").write_text(text)
    return str(path)

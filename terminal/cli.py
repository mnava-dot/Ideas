"""Terminal tipo Bloomberg con IA · línea de comandos.

    python cli.py init                  crea la base
    python cli.py collect edgar         capa 1: fundamentales (DES/FA)
    python cli.py collect fred          capa 2: macro (ECO)
    python cli.py collect prices        capa 3: precios (GP/WEI)
    python cli.py collect texts         texto de filings para search_filing
    python cli.py collect all           todo lo anterior
    python cli.py watch [--ai]          capa 4: alertas de filings cada minuto (CN/TOP)
    python cli.py ask "pregunta"        capa 5: el analista con herramientas (<GO>)
    python cli.py brief [--ai]          brief matutino -> briefs/AAAA-MM-DD.md
    python cli.py serve [--port 8000]   capa 6: una pantalla
    python cli.py mcp [--http 8765]     servidor MCP para Claude u otro modelo
    python cli.py friday [--verify]     revisión de los viernes: 10 números vs su filing
    python cli.py schedule              líneas de crontab sugeridas
    python cli.py demo                  base de prueba con datos FICTICIOS

Antepón TERMINAL_DEMO=1 para usar la base de prueba en cualquier comando.
"""
from __future__ import annotations

import argparse
import os
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def cmd_collect(args):
    from collectors import edgar, filings, fred, prices
    what = args.what
    if what in ("edgar", "all"):
        edgar.run()
    if what in ("fred", "all"):
        fred.run()
    if what in ("prices", "all"):
        prices.run()
    if what in ("texts", "all"):
        print(f"Textos de filings descargados: {filings.index_texts(args.limit)}")


def cmd_watch(args):
    from collectors import filings
    filings.run(loop=not args.once, use_ai=args.ai, interval=args.interval, ignore_hours=args.ignore_hours)


def cmd_ask(args):
    from analyst.llm import NoClaude, ask
    try:
        answer, _ = ask(" ".join(args.question), on_tool=lambda n, a: print(f"  · {n} {a}", file=sys.stderr))
    except NoClaude as exc:
        sys.exit(str(exc))
    print(answer)


def cmd_brief(args):
    from analyst.brief import write
    print(f"Brief escrito en {write(args.ai)}")


def cmd_serve(args):
    import uvicorn
    uvicorn.run("screens.app:app", host=args.host, port=args.port, app_dir=str(ROOT))


def cmd_mcp(args):
    cmd = [sys.executable, str(ROOT / "tools" / "mcp_server.py")] + (["--http", str(args.http)] if args.http else [])
    os.execvp(cmd[0], cmd)


def cmd_friday(args):
    """Toma 10 números al azar de la base y los rastrea a su filing."""
    from store import db
    with db.read() as con:
        facts = db.rows(con, """SELECT ticker, cik, taxonomy, tag, unit, period_start, period_end, value, form, filed, accn
            FROM facts WHERE taxonomy IN ('us-gaap','ifrs-full') AND form IN ('10-K','10-Q','20-F','40-F')
            AND tag IN ('Revenues','RevenueFromContractWithCustomerExcludingAssessedTax','NetIncomeLoss','Revenue','ProfitLoss','Equity',
                        'GrossProfit','OperatingIncomeLoss','StockholdersEquity','Liabilities','Assets')
            AND filed >= current_date - INTERVAL 400 DAY""")
    if not facts:
        sys.exit("No hay hechos recientes en la base.")
    sample = random.sample(facts, min(10, len(facts)))
    ok = 0
    session = None
    if args.verify:
        from collectors.edgar import DATA, LIMITER, session as sec_session
        from collectors.http import get
        session = sec_session()
    for f in sample:
        url = f"https://www.sec.gov/Archives/edgar/data/{int(f['cik'])}/{f['accn'].replace('-', '')}/"
        status = ""
        if session:
            r = get(session, f"{DATA}/api/xbrl/companyconcept/CIK{f['cik']}/{f['taxonomy']}/{f['tag']}.json", limiter=LIMITER)
            match = r.ok and any(it.get("accn") == f["accn"] and it.get("end") == f["period_end"]
                                 and (it.get("start") or None) == f["period_start"] and float(it["val"]) == f["value"]
                                 for it in r.json().get("units", {}).get(f["unit"], []))
            ok += bool(match)
            status = "✔ coincide" if match else "✘ NO coincide"
        print(f"{f['ticker']:6} {f['tag'][:32]:32} {f['value']:>20,.0f} {f['unit']:5} "
              f"{f['period_end']} {f['form']} filed {f['filed']} {status}\n       {url}")
    if session:
        print(f"\nResultado: {ok}/{len(sample)} coinciden con la SEC.")
    else:
        print("\nAbre cada enlace y confirma el número (o corre con --verify para checarlo contra la API de la SEC).")


def cmd_schedule(args):
    py, here = sys.executable, ROOT
    print(f"""# crontab -e   (hora del servidor; ajusta si no está en ET)
# Fundamentales: cada noche (la SEC republica el bulk ~3 a.m. ET)
30 3 * * *     cd {here} && {py} cli.py collect edgar  >> store/cron.log 2>&1
# Macro y calendario: cada mañana hábil
15 7 * * 1-5   cd {here} && {py} cli.py collect fred   >> store/cron.log 2>&1
# Precios diarios: después del cierre
30 17 * * 1-5  cd {here} && {py} cli.py collect prices >> store/cron.log 2>&1
# Texto de filings nuevos
45 17 * * 1-5  cd {here} && {py} cli.py collect texts  >> store/cron.log 2>&1
# Brief matutino antes de la apertura
0 8 * * 1-5    cd {here} && {py} cli.py brief --ai     >> store/cron.log 2>&1
# Alertas de filings: proceso continuo (respeta 6 a.m.-10 p.m. ET)
@reboot        cd {here} && {py} cli.py watch          >> store/watch.log 2>&1""")


def cmd_demo(args):
    from store import demo_seed  # TERMINAL_DEMO=1 ya fijado en main()
    demo_seed.seed()
    from analyst.brief import write
    print(f"Brief de prueba: {write(False)}")
    print("Ahora: TERMINAL_DEMO=1 python cli.py serve   ->  http://127.0.0.1:8000")


def cmd_init(args):
    import config
    from store import db
    db.init()
    print(f"Base lista en {config.DB_PATH}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init").set_defaults(fn=cmd_init)
    c = sub.add_parser("collect")
    c.add_argument("what", choices=["edgar", "fred", "prices", "texts", "all"])
    c.add_argument("--limit", type=int, default=50)
    c.set_defaults(fn=cmd_collect)
    w = sub.add_parser("watch")
    w.add_argument("--ai", action="store_true", help="la IA resume qué cambió en cada filing")
    w.add_argument("--once", action="store_true")
    w.add_argument("--interval", type=int, default=60)
    w.add_argument("--ignore-hours", action="store_true")
    w.set_defaults(fn=cmd_watch)
    a = sub.add_parser("ask")
    a.add_argument("question", nargs="+")
    a.set_defaults(fn=cmd_ask)
    b = sub.add_parser("brief")
    b.add_argument("--ai", action="store_true")
    b.set_defaults(fn=cmd_brief)
    s = sub.add_parser("serve")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.set_defaults(fn=cmd_serve)
    m = sub.add_parser("mcp")
    m.add_argument("--http", type=int)
    m.set_defaults(fn=cmd_mcp)
    f = sub.add_parser("friday")
    f.add_argument("--verify", action="store_true")
    f.set_defaults(fn=cmd_friday)
    sub.add_parser("schedule").set_defaults(fn=cmd_schedule)
    sub.add_parser("demo").set_defaults(fn=cmd_demo)
    args = p.parse_args()
    if args.cmd == "demo":
        os.environ["TERMINAL_DEMO"] = "1"  # antes de importar config
    args.fn(args)


if __name__ == "__main__":
    main()

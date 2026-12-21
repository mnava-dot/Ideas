"""Capa 3b · Feed de eventos (CN / TOP): el filing es la noticia más rápida.

Ciclo: sondear el feed -> saltar filings vistos -> filtrar watchlist ->
       leer el filing -> una línea de alerta.

- Sondea el feed "latest filings" de EDGAR para 8-K y Form 4 una vez por minuto,
  solo de 6 a.m. a 10 p.m. ET en días hábiles (horario de aceptación de EDGAR).
- Deduplica por número de acceso (tabla alerts).
- Guarda el texto del filing para search_filing.
"""
from __future__ import annotations

import html
import re
import time

import requests

import config
from collectors.edgar import LIMITER, WWW, session
from collectors.http import get
from store import db
from timeutil import edgar_is_open, to_utc_from_et, utc_to_et_str

FEED = f"{WWW}/cgi-bin/browse-edgar"
FORMS = ["8-K", "4"]

# Qué tan raro / importante es cada evento (tabla 9 de la guía y otros clave)
ITEM_INFO: dict[str, tuple[str, float]] = {
    "1.01": ("Firmó un acuerdo material", 6),
    "1.02": ("Terminó un acuerdo material", 6),
    "1.03": ("Quiebra o administración judicial", 10),
    "1.05": ("Incidente de ciberseguridad material", 9),
    "2.01": ("Cerró una adquisición o venta de activos", 7),
    "2.02": ("Resultados de operación", 5),
    "2.03": ("Nueva obligación financiera directa", 5),
    "2.04": ("Evento que acelera una obligación", 8),
    "2.05": ("Costos de salida o reestructura", 7),
    "2.06": ("Deterioro material", 7),
    "3.01": ("Aviso de deslistado", 9),
    "3.02": ("Venta no registrada de acciones", 4),
    "4.01": ("Cambio de auditor", 8),
    "4.02": ("Los estados financieros previos ya no son confiables", 10),
    "5.01": ("Cambio de control", 9),
    "5.02": ("Llega o se va un director o directivo", 7),
    "5.03": ("Cambio de estatutos o año fiscal", 3),
    "5.07": ("Votación de accionistas", 2),
    "7.01": ("Reg FD: divulgación", 2),
    "8.01": ("Otro evento que la empresa decidió reportar", 3),
    "9.01": ("Estados financieros y anexos", 0.5),
}
FORM4_WEIGHT = 4.0
TX_CODES = {"P": "compró", "S": "vendió", "A": "recibió (otorgamiento)", "M": "ejerció opciones",
            "F": "entregó para impuestos", "G": "donó"}


def score(form: str, items: str | None, on_watchlist: bool) -> float:
    if form.startswith("4"):
        base = FORM4_WEIGHT
    else:
        codes = [i.strip() for i in (items or "").split(",") if i.strip()]
        base = max((ITEM_INFO.get(c, ("", 2))[1] for c in codes), default=2)
    return base * (3 if on_watchlist else 1)


# --- feed -------------------------------------------------------------------

ENTRY = re.compile(r"<entry>(.*?)</entry>", re.S)


def parse_feed(xml: str) -> list[dict]:
    out = []
    for body in ENTRY.findall(xml):
        title = html.unescape(re.search(r"<title>(.*?)</title>", body, re.S).group(1))
        m = re.match(r"(?P<form>.+?) - (?P<name>.+) \((?P<cik>\d{10})\) \((?P<role>[^)]+)\)", title)
        if not m:
            continue
        summary = html.unescape(re.search(r"<summary[^>]*>(.*?)</summary>", body, re.S).group(1))
        accn = re.search(r"accession-number=([\d-]+)", body)
        link = re.search(r'href="([^"]+)"', body)
        updated = re.search(r"<updated>(.*?)</updated>", body)
        filed = re.search(r"Filed:</b>\s*([\d-]+)", summary)
        out.append({
            "form": m["form"].strip(), "company": m["name"], "cik": m["cik"], "role": m["role"],
            "accn": accn.group(1) if accn else None, "index_url": link.group(1) if link else None,
            "items": ",".join(re.findall(r"Item (\d+\.\d+)", summary)) or None,
            "filed": filed.group(1) if filed else None,
            "updated": updated.group(1) if updated else None,
        })
    return [e for e in out if e["accn"]]


def poll_feed(s: requests.Session, form: str, count: int = 100) -> list[dict]:
    r = get(s, FEED, limiter=LIMITER, params={"action": "getcurrent", "type": form, "company": "",
                                              "dateb": "", "owner": "include", "start": 0,
                                              "count": count, "output": "atom"})
    r.raise_for_status()
    return [e for e in parse_feed(r.text) if e["form"] == form or e["form"].startswith(form + "/")]


# --- leer el filing ---------------------------------------------------------

def primary_documents(s: requests.Session, index_url: str) -> list[tuple[str, str]]:
    """(url, tipo) de cada documento de la tabla del índice, en orden de secuencia.
    El documento principal es la fila cuyo tipo es la forma (8-K, 4...)."""
    page = get(s, index_url, limiter=LIMITER).text
    out = []
    for row in re.findall(r"<tr>(.*?)</tr>", page, re.S):
        link = re.search(r'href="(?:/ix\?doc=)?(/Archives/edgar/data/[^"]+)"', row)
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        if link and len(cells) >= 4:
            out.append(("https://www.sec.gov" + link.group(1), html_to_text(cells[3])))
    return out


def _main_doc(docs: list[tuple[str, str]], form: str, ext: tuple[str, ...]) -> str | None:
    docs = [(u, t) for u, t in docs if u.endswith(ext)]
    for u, t in docs:
        if t.upper().startswith(form.upper()):
            return u
    return docs[0][0] if docs else None


def html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(raw)).strip()


def read_8k(s: requests.Session, index_url: str) -> tuple[str | None, str]:
    doc = _main_doc(primary_documents(s, index_url), "8-K", (".htm", ".html", ".txt"))
    if not doc:
        return None, ""
    return doc, html_to_text(get(s, doc, limiter=LIMITER).text)


def read_form4(s: requests.Session, index_url: str) -> tuple[str | None, str]:
    # la tabla enlaza la vista con estilo (.../xslF345X06/form4.xml); el XML crudo es la misma ruta sin esa carpeta
    docs = [(re.sub(r"/xsl[^/]+/", "/", u), t) for u, t in primary_documents(s, index_url)]
    doc = _main_doc(docs, "4", (".xml",))
    if not doc:
        return None, ""
    xml = get(s, doc, limiter=LIMITER).text
    owner = re.search(r"<rptOwnerName>(.*?)</rptOwnerName>", xml, re.S)
    parts = []
    for tx in re.findall(r"<nonDerivativeTransaction>(.*?)</nonDerivativeTransaction>", xml, re.S):
        code = re.search(r"<transactionCode>(\w)</transactionCode>", tx)
        shares = re.search(r"<transactionShares>\s*<value>([\d.]+)</value>", tx)
        price = re.search(r"<transactionPricePerShare>\s*<value>([\d.]+)</value>", tx)
        if code and shares:
            verb = TX_CODES.get(code.group(1), f"código {code.group(1)}")
            p = f" a ${float(price.group(1)):,.2f}" if price else ""
            parts.append(f"{verb} {float(shares.group(1)):,.0f} acciones{p}")
    who = html.unescape(owner.group(1).strip()) if owner else "Un insider"
    return doc, f"{who}: " + ("; ".join(parts) if parts else "sin transacciones directas")


def chunks(text: str, size: int = 2000) -> list[str]:
    return [text[i:i + size] for i in range(0, min(len(text), 200_000), size)]


# --- alerta de una línea ----------------------------------------------------

def excerpt_for_item(text: str, item: str) -> str:
    m = re.search(rf"Item\s+{re.escape(item)}\.?\s*(.{{0,400}})", text, re.I | re.S)
    if not m:
        return ""
    sent = [x for x in re.split(r"(?<=[.!?])\s", m.group(1).strip()) if x]
    out = ""
    for snt in sent[1:] if len(sent) > 1 else sent:  # salta el título del item
        out = f"{out} {snt}".strip()
        if len(out) >= 90:
            break
    return out[:220]


def ai_line(text: str, ticker: str, form: str, items: str | None) -> str | None:
    """Que la IA lea el filing y diga qué cambió en una frase. Opcional."""
    try:
        from analyst.llm import one_shot
    except Exception:
        return None
    prompt = (f"Filing {form} de {ticker} (items {items or 'n/a'}). En UNA frase en español "
              f"de máximo 25 palabras di qué cambió. Usa solo el texto; si no queda claro, "
              f"responde 'no está claro en el texto'.\n\n{text[:12000]}")
    return one_shot(prompt, max_tokens=300)


def alert_line(ticker: str, form: str, items: str | None, what: str, url: str, accepted_utc) -> str:
    if form.startswith("4"):
        label = "Form 4 · Un insider compró o vendió"
    else:
        codes = [c for c in (items or "").split(",") if c and c != "9.01"] or ["9.01"]
        label = f"{form} " + " ".join(f"{c} ({ITEM_INFO.get(c, ('evento', 0))[0]})" for c in codes)
    when = utc_to_et_str(accepted_utc)
    return f"{ticker} · {label} · {what or 'ver filing'} · {when} · {url}"


def send(line: str) -> None:
    print("  ▶", line)
    if not config.ALERT_WEBHOOK_URL:
        return
    try:
        if "hooks.slack.com" in config.ALERT_WEBHOOK_URL:
            requests.post(config.ALERT_WEBHOOK_URL, json={"text": line}, timeout=10)
        else:
            requests.post(config.ALERT_WEBHOOK_URL, data=line.encode(), timeout=10)
    except requests.RequestException as exc:
        print(f"  ! webhook falló: {exc}")


# --- ciclo ------------------------------------------------------------------

def watch_ciks() -> dict[str, str]:
    with db.read() as con:
        return {cik: t for t, cik in con.execute("SELECT ticker, cik FROM companies").fetchall()
                if t in set(config.watchlist())}


def poll_once(s: requests.Session, use_ai: bool = False) -> int:
    ciks = watch_ciks()
    if not ciks:
        print("  ! sin CIKs: corre primero `python cli.py collect edgar`")
        return 0
    with db.read() as con:
        seen = {r[0] for r in con.execute("SELECT accn FROM alerts").fetchall()}
    new = 0
    for form in FORMS:
        for e in poll_feed(s, form):
            if e["accn"] in seen or e["cik"] not in ciks:
                continue
            if form == "4" and e["role"] != "Issuer":
                continue  # el mismo Form 4 aparece por emisor y por insider
            seen.add(e["accn"])
            ticker = ciks[e["cik"]]
            accepted = to_utc_from_et(e["updated"]) if e["updated"] else db.utcnow()
            try:
                doc, text = (read_form4 if form == "4" else read_8k)(s, e["index_url"])
            except requests.RequestException:
                doc, text = None, ""
            what = text if form == "4" else ""
            if form != "4":
                main = next((c for c in (e["items"] or "").split(",") if c and c != "9.01"), None)
                what = (use_ai and ai_line(text, ticker, form, e["items"])) or (excerpt_for_item(text, main) if main else "")
            line = alert_line(ticker, e["form"], e["items"], what, doc or e["index_url"], accepted)
            sc = score(e["form"], e["items"], True)
            with db.write() as con:
                con.execute("INSERT OR IGNORE INTO filings VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            [e["accn"], e["cik"], ticker, e["company"], e["form"], e["items"], e["filed"],
                             accepted, None, doc or e["index_url"], doc.rsplit("/", 1)[-1] if doc else None,
                             "latest-feed", db.utcnow()])
                con.executemany("INSERT OR IGNORE INTO filing_text VALUES (?,?,?)",
                                [(e["accn"], i, c) for i, c in enumerate(chunks(text))])
                con.execute("INSERT OR IGNORE INTO alerts VALUES (?,?,?,?)", [e["accn"], line, sc, db.utcnow()])
            send(line)
            new += 1
    return new


def index_texts(limit: int = 50) -> int:
    """Descarga el texto de los 8-K/10-K/10-Q ya conocidos que aún no tienen texto."""
    s = session()
    with db.read() as con:
        todo = con.execute(
            "SELECT f.accn, f.url FROM filings f LEFT JOIN filing_text t ON t.accn=f.accn "
            "WHERE t.accn IS NULL AND f.form IN ('8-K','10-K','10-Q','20-F','6-K') AND f.primary_doc IS NOT NULL "
            "ORDER BY f.filing_date DESC LIMIT ?", [limit]).fetchall()
    for accn, url in todo:
        text = html_to_text(get(s, url, limiter=LIMITER).text)
        with db.write() as con:
            con.executemany("INSERT OR IGNORE INTO filing_text VALUES (?,?,?)",
                            [(accn, i, c) for i, c in enumerate(chunks(text))])
    return len(todo)


def run(loop: bool = False, use_ai: bool = False, interval: int = 60, ignore_hours: bool = False) -> None:
    s = session()
    while True:
        if ignore_hours or edgar_is_open():
            n = poll_once(s, use_ai)
            print(f"[{time.strftime('%H:%M:%S')}] filings nuevos de tu watchlist: {n}")
            wait = interval
        else:
            print("EDGAR cerrado (6 a.m.-10 p.m. ET, días hábiles); descansando.")
            wait = 900
        if not loop:
            return
        time.sleep(wait)


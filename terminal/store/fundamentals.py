"""Cálculos sobre la tabla facts: TTM, trimestres y métricas del screener.

Regla de la guía: los 10-Q reportan ingresos acumulados en el año (YTD), no
trimestres sueltos. Los últimos doce meses salen de tres hechos que ya tienes:

    TTM = último año completo + YTD de este año - YTD del año pasado

Cada resultado conserva las fuentes (forma, filed, accn) de los hechos que usó.
"""
from __future__ import annotations

from datetime import date, timedelta

# Concepto lógico -> etiquetas candidatas, en orden de preferencia.
# us-gaap para empresas de EE.UU.; ifrs-full para extranjeras que presentan 20-F (TSM, NU...).
CONCEPTS: dict[str, list[str]] = {
    "revenue": [
        "Revenues",
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
        "SalesRevenueNet",
        "Revenue",                                   # ifrs-full
        "RevenueFromContractsWithCustomers",         # ifrs-full
    ],
    "cost_of_revenue": ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfSales"],
    "gross_profit": ["GrossProfit"],
    "operating_income": ["OperatingIncomeLoss", "ProfitLossFromOperatingActivities"],
    "net_income": ["NetIncomeLoss", "ProfitLoss", "ProfitLossAttributableToOwnersOfParent"],
    "eps_diluted": ["EarningsPerShareDiluted", "DilutedEarningsLossPerShare"],
    "total_liabilities": ["Liabilities"],
    "stockholders_equity": [
        "StockholdersEquity",
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
        "EquityAttributableToOwnersOfParent", "Equity",
    ],
    "total_assets": ["Assets"],
    "long_term_debt": ["LongTermDebt", "LongTermDebtNoncurrent", "NoncurrentPortionOfNoncurrentBorrowings"],
    "cash": ["CashAndCashEquivalentsAtCarryingValue", "CashAndCashEquivalents"],
}

FLOW = {"revenue", "cost_of_revenue", "gross_profit", "operating_income", "net_income", "eps_diluted"}
TOL = 10  # días de tolerancia al emparejar periodos


def _d(x) -> date | None:
    if x is None or isinstance(x, date):
        return x
    return date.fromisoformat(str(x)[:10])


def _days(f) -> int | None:
    s, e = _d(f["period_start"]), _d(f["period_end"])
    return (e - s).days if s and e else None


def _near(a: date | None, b: date | None, tol: int = TOL) -> bool:
    return a is not None and b is not None and abs((a - b).days) <= tol


def cite(f: dict) -> dict:
    return {"form": f.get("form"), "filed": str(f.get("filed")), "accn": f.get("accn"),
            "tag": f.get("tag"), "period_start": _s(f.get("period_start")),
            "period_end": _s(f.get("period_end")), "value": f.get("value")}


def _s(x):
    return None if x is None else str(x)[:10]


def dedupe(facts: list[dict], as_of: str = "latest") -> list[dict]:
    """Un valor por periodo. as_of='latest' = lo que es cierto hoy (última versión
    presentada); as_of='first' = lo que se sabía entonces (primera presentación)."""
    best: dict[tuple, dict] = {}
    for f in facts:
        key = (f["tag"], f["unit"], _s(f["period_start"]), _s(f["period_end"]))
        cur = best.get(key)
        newer = cur is None or (str(f["filed"]), f["accn"]) > (str(cur["filed"]), cur["accn"])
        if cur is None or (newer if as_of == "latest" else not newer):
            best[key] = f
    return list(best.values())


def pick_tag(facts: list[dict], concept: str) -> list[dict]:
    """Elige la etiqueta candidata con el periodo más reciente."""
    by_tag: dict[str, list[dict]] = {}
    for f in facts:
        if f["tag"] in CONCEPTS[concept]:
            by_tag.setdefault(f["tag"], []).append(f)
    if not by_tag:
        return []
    tag = max(by_tag, key=lambda t: (max(str(f["period_end"]) for f in by_tag[t]),
                                     -CONCEPTS[concept].index(t)))
    return by_tag[tag]


def money_rows(rows: list[dict], per_share: bool = False) -> list[dict]:
    """Filtra a una sola moneda: la principal de la empresa (USD, TWD, ...).
    per_share=True para valores por acción (USD/shares)."""
    rows = [f for f in rows if ("/shares" in f["unit"]) == per_share and (per_share or f["unit"] not in ("shares", "pure"))]
    if not rows:
        return []
    # la moneda con más datos (un 20-F trae una conversión a USD de un solo año; no se mezcla)
    counts: dict[str, int] = {}
    for f in rows:
        counts[f["unit"]] = counts.get(f["unit"], 0) + 1
    latest = max(rows, key=lambda f: (str(f["period_end"]), str(f["filed"])))["unit"]
    unit = max(counts, key=lambda u: (counts[u], u == latest))
    return [f for f in rows if f["unit"] == unit]


def currency(rows: list[dict]) -> str | None:
    return rows[0]["unit"].split("/")[0] if rows else None


def ttm(facts: list[dict]) -> dict | None:
    """TTM de un concepto de flujo. facts = filas ya filtradas a una etiqueta/unidad."""
    facts = [f for f in dedupe(facts) if _days(f) is not None]
    if not facts:
        return None
    annual = [f for f in facts if 340 <= _days(f) <= 380]
    latest_end = max(_d(f["period_end"]) for f in facts)
    latest_annual = max(annual, key=lambda f: _d(f["period_end"]), default=None)
    if latest_annual and _d(latest_annual["period_end"]) >= latest_end - timedelta(days=TOL):
        return {"value": latest_annual["value"], "period_end": _s(latest_annual["period_end"]),
                "method": "último año fiscal completo", "sources": [cite(latest_annual)]}
    # YTD más reciente (el periodo más largo que termina en latest_end y es < 1 año)
    ytds = [f for f in facts if _near(_d(f["period_end"]), latest_end, 0) and 80 <= _days(f) < 340]
    if not ytds:
        return None
    cur = max(ytds, key=_days)
    s, e = _d(cur["period_start"]), _d(cur["period_end"])
    fy = next((f for f in annual if _near(_d(f["period_end"]), s - timedelta(days=1))), None)
    prior = next((f for f in facts if _near(_d(f["period_start"]), s - timedelta(days=365))
                  and _near(_d(f["period_end"]), e - timedelta(days=365))), None)
    if not fy or not prior:
        return None
    return {"value": fy["value"] + cur["value"] - prior["value"], "period_end": _s(e),
            "method": "último año completo + YTD actual - YTD año anterior",
            "sources": [cite(fy), cite(cur), cite(prior)]}


def ttm_year_ago(facts: list[dict]) -> dict | None:
    """El mismo TTM pero terminando un año antes (para crecimiento interanual)."""
    deduped = [f for f in dedupe(facts) if _days(f) is not None]
    if not deduped:
        return None
    target = max(_d(f["period_end"]) for f in deduped) - timedelta(days=365)
    older = [f for f in deduped if _d(f["period_end"]) <= target + timedelta(days=TOL)]
    res = ttm(older) if older else None
    return res if res and _near(_d(res["period_end"]), target) else None


def quarters(facts: list[dict], n: int = 4) -> list[dict]:
    """Trimestres sueltos: hechos de ~3 meses; el Q4 se deriva como año - 9 meses."""
    facts = [f for f in dedupe(facts) if _days(f) is not None]
    out: dict[str, dict] = {}
    for f in facts:
        if 80 <= _days(f) <= 100:
            out[_s(f["period_end"])] = {"period_end": _s(f["period_end"]), "value": f["value"],
                                        "method": "reportado (3 meses)", "sources": [cite(f)]}
    for fy in (f for f in facts if 340 <= _days(f) <= 380):
        e = _s(fy["period_end"])
        if e in out:
            continue
        nine = next((f for f in facts if _near(_d(f["period_start"]), _d(fy["period_start"]))
                     and 250 <= _days(f) <= 290), None)
        if nine:
            out[e] = {"period_end": e, "value": fy["value"] - nine["value"],
                      "method": "Q4 = año completo - 9 meses YTD", "sources": [cite(fy), cite(nine)]}
    return sorted(out.values(), key=lambda q: q["period_end"])[-n:]


def latest_instant(facts: list[dict]) -> dict | None:
    """Partidas de balance: describen un solo día, el último valor es la respuesta."""
    inst = [f for f in dedupe(facts) if f["period_start"] is None]
    if not inst:
        return None
    f = max(inst, key=lambda f: (str(f["period_end"]), str(f["filed"])))
    return {"value": f["value"], "period_end": _s(f["period_end"]), "method": "último balance",
            "sources": [cite(f)]}


def concept_value(facts: list[dict], concept: str) -> dict | None:
    rows = pick_tag(facts, concept)
    if not rows:
        return None
    rows = money_rows(rows, concept == "eps_diluted")
    if not rows:
        return None
    res = ttm(rows) if concept in FLOW else latest_instant(rows)
    if res:
        res["unit"] = rows[0]["unit"]
    return res


def compute_metrics(facts: list[dict]) -> dict[str, dict]:
    """Métricas del screener para una empresa. Cada una con sus fuentes."""
    m: dict[str, dict] = {}
    rev_rows = money_rows(pick_tag(facts, "revenue"))
    rev = ttm(rev_rows)
    if rev:
        rev["unit"] = rev_rows[0]["unit"]
        m["revenue_ttm"] = rev
        prev = ttm_year_ago(rev_rows)
        if prev and prev["value"]:
            m["revenue_growth_yoy"] = {
                "value": rev["value"] / prev["value"] - 1, "period_end": rev["period_end"],
                "method": "TTM / TTM de hace un año - 1", "sources": rev["sources"] + prev["sources"]}
    for concept, key in [("net_income", "net_income_ttm"), ("operating_income", "operating_income_ttm"),
                         ("eps_diluted", "eps_diluted_ttm"), ("total_liabilities", "total_liabilities"),
                         ("stockholders_equity", "stockholders_equity"), ("long_term_debt", "long_term_debt")]:
        v = concept_value(facts, concept)
        if v:
            m[key] = v
    gp = concept_value(facts, "gross_profit")
    if not gp and rev:
        cor = concept_value(facts, "cost_of_revenue")
        if cor and cor["period_end"] == rev["period_end"]:
            gp = {"value": rev["value"] - cor["value"], "period_end": rev["period_end"],
                  "method": "ingresos - costo de ventas", "sources": rev["sources"] + cor["sources"]}
    if gp and rev and rev["value"]:
        m["gross_margin_ttm"] = {"value": gp["value"] / rev["value"], "period_end": rev["period_end"],
                                 "method": "utilidad bruta TTM / ingresos TTM",
                                 "sources": gp["sources"] + rev["sources"]}
    if "operating_income_ttm" in m and rev and rev["value"]:
        oi = m.pop("operating_income_ttm")
        m["operating_margin_ttm"] = {"value": oi["value"] / rev["value"], "period_end": rev["period_end"],
                                     "method": "utilidad operativa TTM / ingresos TTM",
                                     "sources": oi["sources"] + rev["sources"]}
    eq = m.get("stockholders_equity")
    debt = m.pop("long_term_debt", None)
    if eq and eq["value"] and eq["value"] > 0:
        base, label = (debt, "deuda de largo plazo") if debt else (m.get("total_liabilities"), "pasivo total")
        if base:
            m["debt_to_equity"] = {"value": base["value"] / eq["value"], "period_end": eq["period_end"],
                                   "method": f"{label} / capital contable",
                                   "sources": base["sources"] + eq["sources"]}
    return m

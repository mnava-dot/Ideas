"""El analista: cualquier modelo con uso de herramientas. Aquí, Claude vía la API.

Cambiar de modelo = cambiar ANALYST_MODEL en .env. La base, las herramientas y
las reglas son lo que conservas.
"""
from __future__ import annotations

import json

import config
from tools import core

TOOL_SCHEMAS = [
    {"name": "get_financials", "description": core.get_financials.__doc__,
     "input_schema": {"type": "object", "properties": {
         "ticker": {"type": "string"},
         "concepts": {"type": "array", "items": {"type": "string"}},
         "as_of": {"type": "string", "enum": ["latest", "first"]},
         "n_quarters": {"type": "integer"}}, "required": ["ticker"]}},
    {"name": "get_filings", "description": core.get_filings.__doc__,
     "input_schema": {"type": "object", "properties": {
         "ticker": {"type": "string"}, "forms": {"type": "array", "items": {"type": "string"}},
         "since": {"type": "string", "description": "YYYY-MM-DD o timestamp UTC"},
         "limit": {"type": "integer"}}}},
    {"name": "search_filing", "description": core.search_filing.__doc__,
     "input_schema": {"type": "object", "properties": {
         "query": {"type": "string"}, "ticker": {"type": "string"}, "form": {"type": "string"},
         "limit": {"type": "integer"}}, "required": ["query"]}},
    {"name": "get_macro", "description": core.get_macro.__doc__,
     "input_schema": {"type": "object", "properties": {
         "series_ids": {"type": "array", "items": {"type": "string"}},
         "history": {"type": "integer"}}, "required": ["series_ids"]}},
    {"name": "get_prices", "description": core.get_prices.__doc__,
     "input_schema": {"type": "object", "properties": {
         "ticker": {"type": "string"}, "start": {"type": "string"}, "end": {"type": "string"},
         "adjusted": {"type": "boolean"}}, "required": ["ticker"]}},
    {"name": "screen", "description": core.screen.__doc__,
     "input_schema": {"type": "object", "properties": {
         "sql": {"type": "string"}, "limit": {"type": "integer"}}, "required": ["sql"]}},
]


class NoClaude(RuntimeError):
    pass


def _client():
    try:
        import anthropic
    except ImportError as exc:
        raise NoClaude("Instala el SDK: pip install anthropic") from exc
    try:
        return anthropic.Anthropic()
    except Exception as exc:  # sin credenciales
        raise NoClaude("Sin credenciales de Claude: `ant auth login` o ANTHROPIC_API_KEY en .env") from exc


def _create(client, **kw):
    # Respaldo del lado del servidor si el modelo declina una solicitud.
    return client.beta.messages.create(
        model=config.ANALYST_MODEL, max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        output_config={"effort": "high"}, **kw)


def _text(resp) -> str:
    return "".join(b.text for b in resp.content if b.type == "text").strip()


def run_tool(name: str, args: dict) -> tuple[str, bool]:
    fn = core.TOOLS.get(name)
    if not fn:
        return f"herramienta desconocida: {name}", True
    try:
        return json.dumps(fn(**args), ensure_ascii=False, default=str)[:60000], False
    except Exception as exc:
        return f"error: {exc}", True


def ask(question: str, history: list | None = None, on_tool=None, max_turns: int = 20) -> tuple[str, list]:
    """Una pregunta, de inicio a fin: el modelo elige herramientas, las filas
    regresan fechadas, y la respuesta cita cada número."""
    import anthropic

    client = _client()
    system = config.RULES_PATH.read_text()
    messages = list(history or []) + [{"role": "user", "content": question}]
    try:
        for _ in range(max_turns):
            resp = _create(client, system=system, tools=TOOL_SCHEMAS, messages=messages)
            messages.append({"role": "assistant", "content": resp.content})
            if resp.stop_reason == "refusal":
                return "El modelo declinó esta solicitud.", messages
            if resp.stop_reason == "pause_turn":
                continue
            calls = [b for b in resp.content if b.type == "tool_use"]
            if resp.stop_reason != "tool_use" or not calls:
                return _text(resp), messages
            results = []
            for c in calls:
                if on_tool:
                    on_tool(c.name, c.input)
                out, err = run_tool(c.name, c.input)
                results.append({"type": "tool_result", "tool_use_id": c.id, "content": out, "is_error": err})
            messages.append({"role": "user", "content": results})
    except anthropic.AuthenticationError as exc:
        raise NoClaude("Credenciales de Claude inválidas") from exc
    except TypeError as exc:  # el SDK no encontró ninguna credencial
        if "authentication" in str(exc).lower():
            raise NoClaude("Sin credenciales de Claude: `ant auth login` o ANTHROPIC_API_KEY en .env") from exc
        raise
    except anthropic.APIError as exc:
        return f"Error de la API de Claude: {exc}", messages
    return "Se alcanzó el límite de pasos sin respuesta final.", messages


def one_shot(prompt: str, max_tokens: int = 1000) -> str | None:
    try:
        client = _client()
        resp = client.beta.messages.create(
            model=config.ANALYST_MODEL, max_tokens=max_tokens,
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            output_config={"effort": "low"}, messages=[{"role": "user", "content": prompt}])
    except Exception:
        return None
    return None if resp.stop_reason == "refusal" else _text(resp)

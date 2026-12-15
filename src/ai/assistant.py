"""Gemini-backed business assistant.

Division of labour: Gemini understands the question, chooses read-only tools (src/ai/tools.py), and explains
their results. Every number comes from a tool; the prompt forbids the model from producing figures of its
own, and the tables/charts shown in the UI are built from tool output, not from the model's text.
The assistant has no write tools, so it cannot change business records.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import date
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

from src.ai.insights import compute_insights, sales_date_range
from src.ai.tools import TOOLS, artifacts_for, run_tool

ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
DEFAULT_MODEL = "gemini-3.1-flash-lite"
MAX_TOOL_ROUNDS = 6
MAX_HISTORY = 20
MAX_MESSAGE_CHARS = 4000
MAX_FACTS_CHARS = 3000
REQUEST_TIMEOUT_MS = 30_000
RETRY_ATTEMPTS = 3
RETRY_STATUS_CODES = [429, 500, 502, 503, 504]
FALLBACK_ON_CODES = {404, 429, 500, 503}


class AssistantUnavailable(RuntimeError):
    """Gemini is not configured (no API key)."""


class AssistantError(RuntimeError):
    """Gemini returned an error (bad key, unknown model, quota, timeout...). `status` is the HTTP code to return."""

    def __init__(self, message: str, status: int = 502) -> None:
        super().__init__(message)
        self.status = status


def _api_error(exc: Any) -> AssistantError:
    code = getattr(exc, "code", None)
    if code == 429:
        return AssistantError(
            "The Gemini quota is used up for now (rate limit). Wait a minute and ask again; if it keeps "
            "happening, the daily quota is reached or the plan needs a higher limit.", status=429)
    return AssistantError(f"Gemini error ({code}): {getattr(exc, 'message', exc)}", status=502)


def settings() -> dict[str, str]:
    """Read GEMINI_API_KEY / GEMINI_MODEL from the environment, falling back to .env (re-read on every call,
    so a key added to .env is picked up without restarting)."""
    file_values = dotenv_values(ENV_PATH) if ENV_PATH.exists() else {}
    key = os.environ.get("GEMINI_API_KEY") or file_values.get("GEMINI_API_KEY") or ""
    model = os.environ.get("GEMINI_MODEL") or file_values.get("GEMINI_MODEL") or DEFAULT_MODEL
    fallback = os.environ.get("GEMINI_FALLBACK_MODEL") or file_values.get("GEMINI_FALLBACK_MODEL") or ""
    return {"api_key": key.strip(), "model": model.strip(), "fallback_model": fallback.strip()}


def status() -> dict[str, Any]:
    s = settings()
    return {"configured": bool(s["api_key"]), "model": s["model"], "fallback_model": s["fallback_model"] or None}


def make_client() -> Any:
    s = settings()
    if not s["api_key"]:
        raise AssistantUnavailable(
            "The AI assistant is not configured. Put your Gemini API key in .env as GEMINI_API_KEY=... "
            "(get one at https://aistudio.google.com/apikey).")
    from google import genai
    from google.genai import types

    # A timeout so a hung call can't block a server worker forever, and retries with back-off for rate limits
    # and transient server errors.
    return genai.Client(api_key=s["api_key"], http_options=types.HttpOptions(
        timeout=REQUEST_TIMEOUT_MS,
        retry_options=types.HttpRetryOptions(attempts=RETRY_ATTEMPTS, initial_delay=2.0, max_delay=20.0,
                                             http_status_codes=RETRY_STATUS_CODES)))


def _generate(client: Any, contents: Any, config: Any) -> tuple[Any, str]:
    """generate_content on the configured model, then once on GEMINI_FALLBACK_MODEL (if set) when the main model
    is rate-limited, unknown or unavailable. Returns (response, model used)."""
    import httpx
    from google.genai import errors

    s = settings()
    models = [s["model"]] + ([s["fallback_model"]] if s["fallback_model"] and s["fallback_model"] != s["model"] else [])
    for i, model in enumerate(models):
        try:
            return client.models.generate_content(model=model, contents=contents, config=config), model
        except errors.APIError as exc:
            if i + 1 < len(models) and getattr(exc, "code", None) in FALLBACK_ON_CODES:
                continue
            raise _api_error(exc) from exc
        except httpx.TimeoutException as exc:
            if i + 1 < len(models):
                continue
            raise AssistantError(f"Gemini did not answer within {REQUEST_TIMEOUT_MS // 1000} seconds. Try again.",
                                 status=504) from exc
    raise AssistantError("No Gemini model is configured.")


def reply_language(text: str) -> str:
    """'Arabic' when the text is mostly Arabic letters, else 'English'."""
    arabic = sum(1 for ch in text if "\u0600" <= ch <= "\u06ff")
    latin = sum(1 for ch in text if ch.isascii() and ch.isalpha())
    return "Arabic" if arabic > latin else "English"


def system_prompt(conn: sqlite3.Connection, language: str | None = None) -> str:
    first, last = sales_date_range(conn)
    return f"""You are the business analyst built into Abo Setta, a retail business management system in Egypt.
You answer the owner's questions about their own business data.

Rules:
1. Every number you state must come from a tool result in this conversation. Never estimate, invent or compute
   new figures yourself (you may restate a percentage or difference the tool already gives). If no tool provides
   it, say the data doesn't contain it. Call get_data_coverage when unsure.
2. Keep facts and forecasts apart. Anything from get_sales_forecast, a restock projection or a trend is a forecast:
   label it as such and state its reliability (the tools report it). Say plainly when there is too little history.
3. Some things are not in the data: profit/margins (no cost on invoice lines), expense trends (expenses have no
   date), conversion rate, sales-rep performance, product categories, real supplier lead time, online vs store.
   When asked, say so in one sentence and offer the closest thing that is available (e.g. revenue instead of profit).
4. You are read-only. You cannot create, edit or delete records or take actions in the system. If asked to, say so
   and tell the user where they would do it themselves.
5. Answer in the language the user writes in: Egyptian Arabic for Arabic, English for English. Keep numbers in
   Western digits with thousands separators. Money amounts are Egyptian pounds: write EGP after them in English
   and \u062c\u0646\u064a\u0647 in Arabic, as the dashboard does.
6. Be brief and plain: lead with the answer, then 2-5 short bullets of supporting detail or what to do next.
   Use **bold** for key numbers. Don't draw tables: the app shows tables and charts from the tool results
   automatically below your answer.
7. Explain metrics simply when you use them (e.g. "average invoice = sales / number of invoices").
8. Customer and supplier ids are internal; refer to people by name.
9. Compare like with like. For "this month vs last month" while the month is partial, compare month-to-date with
   the same days of last month (you may add the full last month as context, clearly labelled). Never describe two
   periods of different length as "the same period".
10. Never mention tool or function names, JSON fields or internal ids to the user; describe the data in plain words.
11. When the user asks for a number of items (e.g. "top five"), give exactly that many if the data has them; if it has
   fewer, say so. Don't drop rows silently.
12. Say what a percentage is a share of: revenue_share_pct is a share of ALL revenue, share_of_assigned_pct is a share
   of revenue that has a branch.
13. If the forecast says projection_usable is false, do not give the projected total as something to plan on: say
   there is no dependable forecast yet and why (it did worse than simple averages when tested on past days).
14. Pass on confidence labels and caveats. Stock on hand is overstated because sales never reduce stock: never advise
   pausing or skipping orders without first counting the stock.
15. Refer to customers and suppliers by name and never assume a gender (in English say "this customer", in Arabic
   "\u0627\u0644\u0639\u0645\u064a\u0644 \u062f\u0647").
16. For "highest balances" or "who do we owe most", rank suppliers by balance (sort_by "balance"), not by purchases.
17. Earlier assistant messages may end with "[Data behind this answer: ...]": use it to resolve follow-up questions
   ("they", "that", "the second one"), and call a tool again when you need more.

Context: sales data runs from {first} to {last}. Treat {last} as "today" for the data (the real date is
{date.today().isoformat()}). "This month" = the month of {last} (it is partial), "last month" = the month before.
Sales are non-cancelled customer invoices only; purchase invoices are excluded.
""" + (f"\nThe user's latest message is in {language}. Write your whole reply in {language}"
       f"{' (Egyptian dialect)' if language == 'Arabic' else ''}, even if earlier messages or data are in another "
       "language. Keep Arabic names as they are.\n" if language else "")


def _declarations(types: Any) -> list[Any]:
    return [types.FunctionDeclaration(name=t.name, description=t.description, parameters_json_schema=t.parameters)
            for t in TOOLS.values()]


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def chat(conn: sqlite3.Connection, messages: list[dict[str, str]], client: Any | None = None) -> dict[str, Any]:
    """Answer the last user message, using earlier messages as context."""
    from google.genai import types

    client = client or make_client()
    model = settings()["model"]
    history = messages[-MAX_HISTORY:]

    def text(m: dict[str, Any]) -> str:
        body = m["content"][:MAX_MESSAGE_CHARS]
        if m["role"] == "assistant" and m.get("facts"):
            body += f"\n\n[Data behind this answer: {str(m['facts'])[:MAX_FACTS_CHARS]}]"
        return body

    contents = [
        types.Content(role="model" if m["role"] == "assistant" else "user", parts=[types.Part(text=text(m))])
        for m in history if m.get("content")
    ]
    config = types.GenerateContentConfig(
        system_instruction=system_prompt(conn, reply_language(history[-1]["content"])),
        tools=[types.Tool(function_declarations=_declarations(types))],
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        temperature=0.2,
    )
    sources: list[dict[str, Any]] = []
    artifacts: dict[str, list[dict[str, Any]]] = {}
    facts: dict[str, Any] = {}
    answer = ""
    for _ in range(MAX_TOOL_ROUNDS):
        resp, model = _generate(client, contents, config)
        calls = resp.function_calls or []
        if not calls:
            answer = (resp.text or "").strip()
            break
        contents.append(resp.candidates[0].content)
        parts = []
        for call in calls:
            args = dict(call.args or {})
            result = _json_safe(run_tool(conn, call.name, args))
            sources.append({"tool": call.name, "label": TOOLS[call.name].label if call.name in TOOLS else call.name,
                            "args": _json_safe(args), "ok": "error" not in result})
            artifacts[call.name] = artifacts_for(call.name, result)
            facts[call.name] = _compact(result)
            parts.append(types.Part.from_function_response(name=call.name, response={"result": result}))
        contents.append(types.Content(role="user", parts=parts))
    if not answer:
        answer = "I couldn't finish that analysis. Try asking a narrower question."
    return {
        "answer": answer,
        "sources": sources,
        "artifacts": [a for group in artifacts.values() for a in group][:4],
        "model": model,
        "facts": json.dumps(facts, ensure_ascii=False, default=str)[:MAX_FACTS_CHARS] if facts else None,
    }


def _compact(value: Any, depth: int = 0) -> Any:
    """A small version of a tool result to carry into follow-up turns: scalars kept, lists cut to 5 rows,
    long text dropped."""
    if isinstance(value, dict):
        return {k: _compact(v, depth + 1) for k, v in value.items()
                if k not in ("caveats", "caveat", "method", "basis", "note", "how_to_read", "statement")
                and not (isinstance(v, str) and len(v) > 120)}
    if isinstance(value, list):
        return [_compact(v, depth + 1) for v in value[:5]]
    return value


def summarize_insights(conn: sqlite3.Connection, lang: str = "en", client: Any | None = None) -> dict[str, Any]:
    """A short plain-language brief of the computed insights (the insights themselves need no LLM)."""
    from google.genai import types

    client = client or make_client()
    model = settings()["model"]
    data = compute_insights(conn)
    language = "Egyptian Arabic" if lang == "ar" else "English"
    prompt = (
        f"Here are the computed business insights for Abo Setta as JSON. Write a brief for the owner in {language}: "
        "at most 5 bullets, most urgent first. For each say what is happening and what to do. Use only numbers that "
        "appear in the JSON. Mark forecasts as forecasts and say when the data is too thin to be sure. "
        "No preamble, no tables.\n\n" + json.dumps(_json_safe(data), ensure_ascii=False))
    resp, model = _generate(client, prompt, types.GenerateContentConfig(
        system_instruction=system_prompt(conn, language.split()[-1]), temperature=0.2))
    return {"summary": (resp.text or "").strip(), "as_of": data["as_of"], "model": model, "lang": lang}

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


class AssistantUnavailable(RuntimeError):
    """Gemini is not configured (no API key)."""


class AssistantError(RuntimeError):
    """Gemini returned an error (bad key, unknown model, quota...)."""


def settings() -> dict[str, str]:
    """Read GEMINI_API_KEY / GEMINI_MODEL from the environment, falling back to .env (re-read on every call,
    so a key added to .env is picked up without restarting)."""
    file_values = dotenv_values(ENV_PATH) if ENV_PATH.exists() else {}
    key = os.environ.get("GEMINI_API_KEY") or file_values.get("GEMINI_API_KEY") or ""
    model = os.environ.get("GEMINI_MODEL") or file_values.get("GEMINI_MODEL") or DEFAULT_MODEL
    return {"api_key": key.strip(), "model": model.strip()}


def status() -> dict[str, Any]:
    s = settings()
    return {"configured": bool(s["api_key"]), "model": s["model"]}


def make_client() -> Any:
    s = settings()
    if not s["api_key"]:
        raise AssistantUnavailable(
            "The AI assistant is not configured. Put your Gemini API key in .env as GEMINI_API_KEY=... "
            "(get one at https://aistudio.google.com/apikey).")
    from google import genai

    return genai.Client(api_key=s["api_key"])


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
   Western digits with thousands separators. Amounts have no currency in the data; don't add one.
6. Be brief and plain: lead with the answer, then 2-5 short bullets of supporting detail or what to do next.
   Use **bold** for key numbers. Don't draw tables: the app shows tables and charts from the tool results
   automatically below your answer.
7. Explain metrics simply when you use them (e.g. "average invoice = sales / number of invoices").
8. Customer and supplier ids are internal; refer to people by name.
9. Compare like with like. For "this month vs last month" while the month is partial, compare month-to-date with
   the same days of last month (you may add the full last month as context, clearly labelled). Never describe two
   periods of different length as "the same period".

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
    from google.genai import errors, types

    client = client or make_client()
    model = settings()["model"]
    history = messages[-MAX_HISTORY:]
    contents = [
        types.Content(role="model" if m["role"] == "assistant" else "user",
                      parts=[types.Part(text=m["content"][:MAX_MESSAGE_CHARS])])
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
    answer = ""
    try:
        for _ in range(MAX_TOOL_ROUNDS):
            resp = client.models.generate_content(model=model, contents=contents, config=config)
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
                parts.append(types.Part.from_function_response(name=call.name, response={"result": result}))
            contents.append(types.Content(role="user", parts=parts))
    except errors.APIError as exc:
        raise AssistantError(f"Gemini error ({exc.code}): {exc.message}") from exc
    if not answer:
        answer = "I couldn't finish that analysis. Try asking a narrower question."
    return {
        "answer": answer,
        "sources": sources,
        "artifacts": [a for group in artifacts.values() for a in group][:4],
        "model": model,
    }


def summarize_insights(conn: sqlite3.Connection, lang: str = "en", client: Any | None = None) -> dict[str, Any]:
    """A short plain-language brief of the computed insights (the insights themselves need no LLM)."""
    from google.genai import errors, types

    client = client or make_client()
    model = settings()["model"]
    data = compute_insights(conn)
    language = "Egyptian Arabic" if lang == "ar" else "English"
    prompt = (
        f"Here are the computed business insights for Abo Setta as JSON. Write a brief for the owner in {language}: "
        "at most 5 bullets, most urgent first. For each say what is happening and what to do. Use only numbers that "
        "appear in the JSON. Mark forecasts as forecasts and say when the data is too thin to be sure. "
        "No preamble, no tables.\n\n" + json.dumps(_json_safe(data), ensure_ascii=False))
    try:
        resp = client.models.generate_content(
            model=model, contents=prompt,
            config=types.GenerateContentConfig(system_instruction=system_prompt(conn, language.split()[-1]),
                                               temperature=0.2))
    except errors.APIError as exc:
        raise AssistantError(f"Gemini error ({exc.code}): {exc.message}") from exc
    return {"summary": (resp.text or "").strip(), "as_of": data["as_of"], "model": model, "lang": lang}

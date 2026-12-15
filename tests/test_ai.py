"""AI assistant: computed insights, read-only tools, and the Gemini loop with a fake client (no network)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from google.genai import types

from src.ai import assistant
from src.ai.insights import compare_periods, compute_insights
from src.ai.tools import TOOLS, artifacts_for, run_tool
from src.api.db import DEFAULT_DB_PATH, open_readonly_connection
from src.api.main import app
from src.api.routers.ai import get_ai_client


@pytest.fixture(scope="module")
def warehouse() -> Iterator[sqlite3.Connection]:
    conn = open_readonly_connection(DEFAULT_DB_PATH)
    yield conn
    conn.close()


class FakeModels:
    """Replays scripted Gemini responses and records what it was sent."""

    def __init__(self, script: list[SimpleNamespace]) -> None:
        self.script = list(script)
        self.calls: list[dict] = []

    def generate_content(self, model: str, contents, config) -> SimpleNamespace:  # noqa: ANN001
        self.calls.append({"model": model, "contents": list(contents) if isinstance(contents, list) else contents,
                           "config": config})
        return self.script.pop(0)


def _call(name: str, args: dict) -> SimpleNamespace:
    fc = types.FunctionCall(name=name, args=args)
    return SimpleNamespace(function_calls=[fc], text=None,
                           candidates=[SimpleNamespace(content=types.Content(role="model", parts=[types.Part(function_call=fc)]))])


def _text(text: str) -> SimpleNamespace:
    return SimpleNamespace(function_calls=None, text=text, candidates=[])


def fake_client(*script: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(models=FakeModels(list(script)))


# ---------------------------------------------------------------- insights (deterministic)


def test_insights_are_complete_and_labelled(warehouse: sqlite3.Connection) -> None:
    r = compute_insights(warehouse)
    assert r["as_of"] == "2026-12-10"
    ids = {i["id"]: i for i in r["insights"]}
    for i in r["insights"]:
        assert i["urgency"] in {"high", "medium", "low", "info"}
        assert i["confidence"] in {"high", "medium", "low", "insufficient"}
        assert i["kind"] in {"fact", "forecast", "gap"}
        assert i["detected"] and i["why_it_matters"] and i["action"] and i["evidence"]
    assert ids["customer_concentration"]["urgency"] == "high"
    assert ids["customer_concentration"]["evidence"]["share_pct"] == pytest.approx(59.92, abs=0.01)
    # The trend ranked last in the backtest: no projected total is offered.
    fs = ids["forecast_sales"]
    assert fs["kind"] == "gap" and fs["evidence"]["projection_usable"] is False and "forecast_total" not in fs["evidence"]
    assert ids["shared_account"]["evidence"]["account_early_invoices"] == 48
    assert ids["customer_concentration"]["confidence"] == "low"
    # Lump-sum lines such as a typed "total" are not products.
    names = [x["item"] for x in ids.get("demand_rising", {}).get("evidence", {}).get("items", [])]
    assert all(n.strip() not in ("\u0627\u0644\u0627\u062c\u0645\u0627\u0644\u064a",) for n in names)
    # 39 of 43 customers are under a week old: churn must be reported as not judgeable, not guessed.
    assert ids["churn_insufficient"]["kind"] == "gap" and ids["churn_insufficient"]["confidence"] == "insufficient"
    assert r["insights"][0]["urgency"] == "high"


def test_compare_periods_matches_kpis(warehouse: sqlite3.Connection) -> None:
    r = compare_periods(warehouse, "2026-12-01", "2026-12-10", "2026-11-01", "2026-11-30")
    assert (r["current"]["revenue"], r["current"]["orders"]) == (108257.0, 121)
    assert r["previous"]["revenue"] == 120640.0
    assert r["revenue_change_pct"] == pytest.approx(-10.3, abs=0.05)


# ---------------------------------------------------------------- tools


def test_tools_are_read_only_and_errors_are_data(warehouse: sqlite3.Connection) -> None:
    assert not any(w in name for name in TOOLS for w in ("create", "update", "delete", "set_", "write"))
    assert run_tool(warehouse, "get_kpi_summary", {"branch_id": "NOPE"}) == {"error": "Unknown branch_id: NOPE"}
    assert "error" in run_tool(warehouse, "no_such_tool", {})
    assert "error" in run_tool(warehouse, "get_customer_detail", {"customer_id": "x"})


def test_artifacts_come_from_tool_output(warehouse: sqlite3.Connection) -> None:
    r = run_tool(warehouse, "get_items", {"order": "bottom", "limit": 3})
    assert len(r["items"]) == 3
    art = artifacts_for("get_items", r)[0]
    assert art["kind"] == "table" and art["rows"][0]["gross_sales"] == r["items"][0]["gross_sales"]
    fc = artifacts_for("get_sales_forecast", run_tool(warehouse, "get_sales_forecast", {"days": 5}))[0]
    assert fc["forecast"] is True and len(fc["points"]) == 5


def test_reply_language() -> None:
    assert assistant.reply_language("What were my sales?") == "English"
    assert assistant.reply_language("\u0645\u0628\u064a\u0639\u0627\u062a\u064a \u0643\u0627\u0645 \u0627\u0644\u0634\u0647\u0631 \u062f\u0647\u061f") == "Arabic"


# ---------------------------------------------------------------- Gemini loop (fake client)


def test_chat_runs_tools_and_returns_grounded_answer(warehouse: sqlite3.Connection) -> None:
    client = fake_client(_call("get_kpi_summary", {"start_date": "2026-12-01", "end_date": "2026-12-10"}),
                         _text("Sales were **108,257**."))
    out = assistant.chat(warehouse, [{"role": "user", "content": "Sales this month?"}], client=client)
    assert out["answer"] == "Sales were **108,257**."
    assert out["sources"] == [{"tool": "get_kpi_summary", "label": "Sales summary",
                               "args": {"start_date": "2026-12-01", "end_date": "2026-12-10"}, "ok": True}]
    sent = client.models.calls[1]["contents"]
    response = sent[-1].parts[0].function_response
    assert response.name == "get_kpi_summary" and response.response["result"]["revenue"] == 108257.0
    assert "English" in client.models.calls[0]["config"].system_instruction


def test_chat_keeps_conversation_context(warehouse: sqlite3.Connection) -> None:
    client = fake_client(_text("Branch (2)."))
    history = [{"role": "user", "content": "Sales in November?"}, {"role": "assistant", "content": "120,640."},
               {"role": "user", "content": "Which branch did best then?"}]
    assistant.chat(warehouse, history, client=client)
    roles = [c.role for c in client.models.calls[0]["contents"]]
    assert roles == ["user", "model", "user"]


# ---------------------------------------------------------------- API


@pytest.fixture()
def api() -> Iterator[TestClient]:
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_status_never_returns_the_key(api: TestClient) -> None:
    body = api.get("/ai/status").json()
    assert set(body) == {"configured", "model", "fallback_model"}


def test_chat_without_key_is_503(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(assistant, "settings", lambda: {"api_key": "", "model": "m"})
    r = api.post("/ai/chat", json={"messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 503 and "GEMINI_API_KEY" in r.json()["detail"]


def test_chat_endpoint_with_fake_client(api: TestClient) -> None:
    app.dependency_overrides[get_ai_client] = lambda: fake_client(_call("get_sales_by_branch", {}), _text("Done."))
    r = api.post("/ai/chat", json={"messages": [{"role": "user", "content": "Sales by branch?"}]})
    assert r.status_code == 200
    body = r.json()
    assert body["answer"] == "Done." and body["artifacts"][0]["title"] == "Sales by branch"


def test_chat_rejects_assistant_last(api: TestClient) -> None:
    app.dependency_overrides[get_ai_client] = lambda: fake_client()
    r = api.post("/ai/chat", json={"messages": [{"role": "assistant", "content": "hi"}]})
    assert r.status_code == 422


def test_insights_endpoint_works_without_gemini(api: TestClient) -> None:
    r = api.get("/ai/insights")
    assert r.status_code == 200 and len(r.json()["insights"]) >= 10


def test_recommendations_explain_why(api: TestClient) -> None:
    recs = api.get("/recommendations").json()["recommendations"]
    assert all(r["detected"] and r["why_it_matters"] for r in recs)


def test_month_over_month_is_like_for_like(warehouse: sqlite3.Connection) -> None:
    from src.ai.insights import month_over_month

    r = month_over_month(warehouse)
    like = r["like_for_like"]
    assert like["like_for_like"] is True and like["current_days"] == like["previous_days"] == 10
    assert (like["current"]["revenue"], like["previous"]["revenue"]) == (108257.0, 101705.0)
    assert like["revenue_change_pct"] == pytest.approx(6.4, abs=0.05)
    assert r["previous_month_full"]["revenue"] == 120640.0


def test_unequal_periods_are_flagged(warehouse: sqlite3.Connection) -> None:
    r = compare_periods(warehouse, "2026-12-01", "2026-12-10", "2026-11-01", "2026-11-30")
    assert r["like_for_like"] is False and "Not like-for-like" in r["note"]


# ---------------------------------------------------------------- audit fixes: resilience, follow-ups, limits


class _QuotaModels(FakeModels):
    """Fails with a 429 on the first model it is asked for, then answers."""

    def generate_content(self, model: str, contents, config) -> SimpleNamespace:  # noqa: ANN001
        from google.genai import errors

        self.calls.append({"model": model, "contents": contents, "config": config})
        if model == "main-model":
            raise errors.ClientError(429, {"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED"}})
        return self.script.pop(0)


def test_rate_limited_gemini_maps_to_http_429(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(assistant, "settings", lambda: {"api_key": "k", "model": "main-model", "fallback_model": ""})
    app.dependency_overrides[get_ai_client] = lambda: SimpleNamespace(models=_QuotaModels([]))
    r = api.post("/ai/chat", json={"messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 429 and "quota" in r.json()["detail"].lower()


def test_fallback_model_answers_when_main_is_rate_limited(warehouse: sqlite3.Connection,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(assistant, "settings",
                        lambda: {"api_key": "k", "model": "main-model", "fallback_model": "backup-model"})
    client = SimpleNamespace(models=_QuotaModels([_text("From the backup.")]))
    out = assistant.chat(warehouse, [{"role": "user", "content": "hi"}], client=client)
    assert out["answer"] == "From the backup." and out["model"] == "backup-model"


def test_answer_facts_are_returned_and_fed_back_on_follow_ups(warehouse: sqlite3.Connection) -> None:
    first = assistant.chat(warehouse, [{"role": "user", "content": "Top customers?"}],
                           client=fake_client(_call("get_top_customers", {"limit": 3}), _text("Here they are.")))
    assert first["facts"] and "get_top_customers" in first["facts"]
    client = fake_client(_text("Follow-up."))
    assistant.chat(warehouse, [{"role": "user", "content": "Top customers?"},
                               {"role": "assistant", "content": first["answer"], "facts": first["facts"]},
                               {"role": "user", "content": "How much did the second one spend?"}], client=client)
    model_turn = client.models.calls[0]["contents"][1]
    assert "[Data behind this answer:" in model_turn.parts[0].text


def test_prompt_states_currency_and_forbids_tool_names(warehouse: sqlite3.Connection) -> None:
    prompt = assistant.system_prompt(warehouse, "English")
    assert "EGP" in prompt and "Never mention tool or function names" in prompt
    assert "projection_usable" in prompt


def test_supplier_tool_can_rank_by_balance(warehouse: sqlite3.Connection) -> None:
    r = run_tool(warehouse, "get_supplier_ranking", {"limit": 3, "sort_by": "balance"})
    assert [v["ledger_balance"] for v in r["vendors"]] == [-401349.0, -401130.0, -329786.0]


def test_segment_tool_names_the_members(warehouse: sqlite3.Connection) -> None:
    r = run_tool(warehouse, "get_customer_segments", {})
    assert sum(len(v) for v in r["members"].values()) >= 20
    assert all("customer_name" in m for v in r["members"].values() for m in v)


def test_chat_rate_limit_returns_429(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.api import security

    security.reset_rate_limit()
    monkeypatch.setenv("ABOSETTA_AI_RATE_LIMIT", "2")
    app.dependency_overrides[get_ai_client] = lambda: fake_client(_text("a"), _text("b"), _text("c"))
    body = {"messages": [{"role": "user", "content": "hi"}]}
    assert api.post("/ai/chat", json=body).status_code == 200
    assert api.post("/ai/chat", json=body).status_code == 200
    r = api.post("/ai/chat", json=body)
    assert r.status_code == 429 and "Retry-After" in r.headers
    security.reset_rate_limit()


def test_api_key_is_required_only_when_configured(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ABOSETTA_API_KEY", "")
    assert api.get("/kpis/summary").status_code == 200
    monkeypatch.setenv("ABOSETTA_API_KEY", "test-key")
    assert api.get("/kpis/summary").status_code == 401
    assert api.get("/kpis/summary", headers={"X-API-Key": "wrong"}).status_code == 401
    assert api.get("/kpis/summary", headers={"X-API-Key": "test-key"}).status_code == 200
    # The dashboard page and the health check stay reachable so the page can load and ask for the key.
    assert api.get("/ui/").status_code == 200 and api.get("/health").status_code == 200

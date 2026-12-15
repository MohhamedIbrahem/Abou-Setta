"""AI business assistant endpoints: Gemini chat, computed insights and an AI-written brief."""

from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from src.ai import assistant
from src.ai.insights import compute_insights
from src.api.db import get_db
from src.api.security import ai_rate_limit
from src.api.schemas import (
    AIStatus,
    ChatRequest,
    ChatResponse,
    InsightsResponse,
    InsightsSummaryRequest,
    InsightsSummaryResponse,
)

router = APIRouter(prefix="/ai", tags=["AI assistant"])


def get_ai_client() -> Any:
    """Gemini client (overridden in tests). 503 when no API key is configured."""
    try:
        return assistant.make_client()
    except assistant.AssistantUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/status", response_model=AIStatus)
def read_status() -> dict[str, Any]:
    """Whether a Gemini API key is configured, and which model is used. The key is never returned."""
    return assistant.status()


@router.get("/insights", response_model=InsightsResponse)
def read_insights(conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    """Proactive findings computed from the data with plain statistics. Works without Gemini."""
    return compute_insights(conn)


@router.post("/insights/summary", response_model=InsightsSummaryResponse)
def summarize(
    body: InsightsSummaryRequest,
    conn: sqlite3.Connection = Depends(get_db),
    client: Any = Depends(get_ai_client),
    _: None = Depends(ai_rate_limit),
) -> dict[str, Any]:
    """Gemini writes a short brief of the computed insights, using only their numbers."""
    try:
        return assistant.summarize_insights(conn, lang=body.lang, client=client)
    except assistant.AssistantError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.post("/chat", response_model=ChatResponse)
def chat(
    body: ChatRequest,
    conn: sqlite3.Connection = Depends(get_db),
    client: Any = Depends(get_ai_client),
    _: None = Depends(ai_rate_limit),
) -> dict[str, Any]:
    """Answer the last user message. Send the whole conversation each time (the server keeps no state).
    Gemini picks read-only analytics tools; every number in the answer comes from them."""
    if body.messages[-1].role != "user":
        raise HTTPException(status_code=422, detail="The last message must be from the user.")
    try:
        return assistant.chat(conn, [m.model_dump() for m in body.messages], client=client)
    except assistant.AssistantError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc

"""Optional API-key protection and a per-client rate limit for the paid Gemini endpoints.

The API is meant to run on localhost. To expose it on a network, set ABOSETTA_API_KEY (environment or .env):
every API request must then send it in the X-API-Key header (the dashboard asks for it once). The static
dashboard files, /health and the redirect at / stay open so the page can load and ask for the key.
"""

from __future__ import annotations

import hmac
import os
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

from dotenv import dotenv_values
from fastapi import HTTPException, Request

ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
OPEN_PATHS = ("/ui", "/health")
DEFAULT_AI_RATE_LIMIT = 20  # Gemini requests per client per minute


def _setting(name: str) -> str:
    value = os.environ.get(name)
    if value is None and ENV_PATH.exists():
        value = dotenv_values(ENV_PATH).get(name)
    return (value or "").strip()


def required_api_key() -> str:
    """The configured API key, or '' when the API is open (the default, for localhost use)."""
    return _setting("ABOSETTA_API_KEY")


def is_open_path(path: str) -> bool:
    return path == "/" or any(path == p or path.startswith(p + "/") for p in OPEN_PATHS)


def check_api_key(request: Request) -> bool:
    key = required_api_key()
    if not key or is_open_path(request.url.path):
        return True
    sent = request.headers.get("x-api-key", "")
    return hmac.compare_digest(sent.encode(), key.encode())


_hits: dict[str, deque[float]] = defaultdict(deque)
_lock = threading.Lock()


def ai_rate_limit(request: Request) -> None:
    """FastAPI dependency: at most ABOSETTA_AI_RATE_LIMIT Gemini calls per client per minute (default 20)."""
    try:
        limit = int(_setting("ABOSETTA_AI_RATE_LIMIT") or DEFAULT_AI_RATE_LIMIT)
    except ValueError:
        limit = DEFAULT_AI_RATE_LIMIT
    if limit <= 0:
        return
    client = request.client.host if request.client else "unknown"
    now = time.monotonic()
    with _lock:
        q = _hits[client]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= limit:
            wait = int(60 - (now - q[0])) + 1
            raise HTTPException(status_code=429, headers={"Retry-After": str(wait)},
                                detail=f"Too many assistant requests. Try again in {wait} seconds.")
        q.append(now)


def reset_rate_limit() -> None:
    with _lock:
        _hits.clear()

"""The static dashboard is served by the API app (no separate frontend server)."""

from __future__ import annotations

import html

from fastapi.testclient import TestClient

from src.api.main import app

client = TestClient(app)


def test_root_redirects_to_dashboard() -> None:
    r = client.get("/", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert r.headers["location"] == "/ui/"


def test_dashboard_and_assets_are_served() -> None:
    page = client.get("/ui/")
    text = html.unescape(page.text)
    assert page.status_code == 200 and "Abou Setta" in text and "\u0645\u0633\u062a\u0644\u0632\u0645\u0627\u062a \u0627\u0644\u0633\u0628\u0648\u0639 \u0648\u0627\u0644\u0645\u0648\u0627\u0644\u064a\u062f" in text
    for asset, kind in (("/ui/app.js", "javascript"), ("/ui/styles.css", "css")):
        r = client.get(asset)
        assert r.status_code == 200 and kind in r.headers["content-type"]


def test_dashboard_is_not_in_the_api_schema() -> None:
    paths = client.get("/openapi.json").json()["paths"]
    assert "/" not in paths and not any(p.startswith("/ui") for p in paths)

"""The tools and the page read the monitor's last round."""

import httpx

from server_health import mcp_server
from server_health.checks import Check
from server_health.monitor import Monitor, Report, State
from server_health.settings import Settings
from server_health.web.app import create_app

CHECKS = [
    Check("sigsegv:online", "sigsegv", "online", "ok", "up 3 d 2 h"),
    Check("sigsegv:disk:/", "sigsegv", "disk /", "crit", "95%", "limit 90%"),
]


def saved(tmp_path, monkeypatch) -> State:
    monkeypatch.setenv("HEALTH_DATA", str(tmp_path))
    state = State(tmp_path / "state.json")
    state.report = Report(1_700_000_000, CHECKS, slow_queries={"sigsegv": 7})
    state.alert = {"at": 1_700_000_000, "text": "Server health: a problem", "to": "you"}
    state.save()
    return state


def test_badge_and_status(tmp_path, monkeypatch):
    saved(tmp_path, monkeypatch)
    assert mcp_server.badge("2026-12-13", "en") == {"count": 1, "label": "1 problem on your servers"}
    status = mcp_server.health_status()
    assert status["problems"] == ["sigsegv disk /: 95% (limit 90%)"]
    assert "MySQL slow queries since it started: 7" in status["report"]
    assert status["last_alert"]["to"] == "you"


def test_no_check_yet(tmp_path, monkeypatch):
    monkeypatch.setenv("HEALTH_DATA", str(tmp_path))
    assert mcp_server.badge()["count"] == 0
    assert "No automatic check" in mcp_server.health_status()["report"]


async def test_the_page_shows_the_last_round(tmp_path, monkeypatch):
    state = saved(tmp_path, monkeypatch)

    async def send(text):
        return "you"

    app = create_app(Monitor(state, Settings(), send), run=False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://page") as client:
        page = (await client.get("/")).text
    assert "1 problem" in page and "95%" in page and "sent to you" in page

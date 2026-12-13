"""Alerts go through lo9i's plugin notices: one request naming the channels, and each channel's delivery as lo9i says
it went, so a channel counts as sent only when it took the alert."""

import json

import httpx
import pytest

from hosts.health import notify

ENV = {"LO9I_URL": "http://127.0.0.1:8765", "LO9I_PLUGIN": "hosts", "LO9I_PLUGIN_TOKEN": "hosts.abc"}
TEXT = "Server health: a problem\n🔴 https://admin.a.com/: HTTP 500"


@pytest.fixture
def lo9i(monkeypatch):
    """lo9i's notices route, answering with `answer` and keeping each request."""
    got: list[httpx.Request] = []
    state = {"answer": httpx.Response(200, json={"deliveries": []})}

    def handle(request: httpx.Request) -> httpx.Response:
        got.append(request)
        answer = state["answer"]
        return answer(request) if callable(answer) else answer

    real = httpx.AsyncClient

    def client(**kwargs):
        return real(transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr(notify.httpx, "AsyncClient", client)
    return got, state


async def test_each_channel_says_how_it_went(lo9i):
    got, state = lo9i
    state["answer"] = httpx.Response(200, json={"deliveries": [
        {"channel": "telegram", "ok": True, "detail": "sent to your chat (1 message(s))"},
        {"channel": "email", "ok": False, "detail": "The server said no."}]})  # fmt: skip
    done = await notify.send(TEXT, ("telegram", "email"), "me@a.com", env=ENV)
    assert done == [
        notify.Delivery("telegram", True, "sent to your chat (1 message(s))"),
        notify.Delivery("email", False, "The server said no."),
    ]
    [request] = got
    assert str(request.url) == "http://127.0.0.1:8765/plugins/hosts/notices"
    assert request.headers["authorization"] == "Bearer hosts.abc"
    assert request.headers["x-lo9i-client"] == "hosts"
    body = json.loads(request.content)
    assert body == {"text": TEXT, "channels": ["telegram", "email"],
                    "subject": "Server health: https://admin.a.com/: HTTP 500", "email_to": "me@a.com"}  # fmt: skip


async def test_lo9i_refusing_fails_every_channel(lo9i):
    _, state = lo9i
    state["answer"] = httpx.Response(404, json={"detail": "hosts isn't on, or doesn't send notices."})
    done = await notify.send(TEXT, ("telegram", "email"), env=ENV)
    assert [d.ok for d in done] == [False, False]
    assert "404" in done[0].detail and "doesn't send notices" in done[0].detail


async def test_lo9i_not_answering_fails_every_channel(lo9i):
    _, state = lo9i

    def down(request):
        raise httpx.ConnectError("Connection refused")

    state["answer"] = down
    done = await notify.send(TEXT, ("telegram",), env=ENV)
    assert done == [notify.Delivery("telegram", False, "lo9i didn't answer: Connection refused")]


async def test_without_lo9is_token_nothing_is_sent(lo9i):
    got, _ = lo9i
    done = await notify.send(TEXT, ("telegram", "email"), env={})
    assert [d.ok for d in done] == [False, False] and got == []

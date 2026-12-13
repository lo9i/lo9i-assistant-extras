"""Alerts reach WhatsApp over the whatsapp plugin's socket: `tell` for the user's own chat, `send` for a number."""

import asyncio
import json

import pytest

from server_health import notify


async def serving(path, answers):
    got = []

    async def answer(reader, writer):
        request = json.loads(await reader.readline())
        got.append(request)
        writer.write(json.dumps(answers(request)).encode() + b"\n")
        await writer.drain()
        writer.close()

    server = await asyncio.start_unix_server(answer, str(path))
    return server, got


async def test_to_the_users_own_chat(tmp_path):
    server, got = await serving(tmp_path / "s", lambda r: {"ok": True, "result": "id"})
    async with server:
        assert await notify.whatsapp("hi", path=tmp_path / "s") == "your WhatsApp chat with yourself"
    assert got == [{"op": "tell", "text": "hi"}]


async def test_to_a_number_or_their_own(tmp_path):
    def answers(r):
        if r["op"] == "send" and r["to"] == "+111":
            return {"ok": False, "error": "That's the user's own number: write to them in this chat instead."}
        return {"ok": True, "result": r.get("to", "id")}

    server, got = await serving(tmp_path / "s", answers)
    async with server:
        assert await notify.whatsapp("hi", "+222", tmp_path / "s") == "+222"
        assert await notify.whatsapp("hi", "+111", tmp_path / "s") == "your WhatsApp chat with yourself"
    assert [r["op"] for r in got] == ["send", "send", "tell"]


async def test_without_whatsapp_it_says_why(tmp_path):
    with pytest.raises(notify.NotSentError, match="isn't running"):
        await notify.whatsapp("hi", path=tmp_path / "nothing")

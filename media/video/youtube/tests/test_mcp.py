import asyncio
import json
import subprocess
import sys
import threading
from types import SimpleNamespace
from typing import Any

from mcp import Client
from mcp.client.extension import ClientExtension, NotificationBinding
from pydantic import BaseModel

from lo9i_youtube import background, downloads, mcp_server, transcripts

ORIGIN = {"user_id": "owner", "thread_id": "t1", "channel": "telegram"}


async def _call(tool, /, **args):
    async with Client(mcp_server.mcp) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        result = await client.call_tool(tool, args)
    return tools, result


def _read_only(tool):
    return bool(tool.annotations and tool.annotations.read_only_hint)


def test_the_server_starts_without_the_heavy_libraries():
    # In its own process: here other tests have loaded them.
    heavy = {"yt_dlp", "imageio_ffmpeg", "requests", "youtube_transcript_api"}
    code = f"import sys, lo9i_youtube.mcp_server; print(sorted({heavy!r} & set(sys.modules)))"
    ran = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert ran.stdout.strip() == "[]"


async def test_only_reading_a_transcript_is_read_only(monkeypatch):
    def fetch(url, languages, timestamps, part):
        assert part == 2
        return transcripts.Text("Zoo", "jawed", "0:19", "English", True, "[0:00] hi", part=2, parts=2)

    monkeypatch.setattr(transcripts, "fetch", fetch)
    tools, result = await _call("get_transcript", url="abc", part=2)
    assert {name for name, tool in tools.items() if _read_only(tool)} == {"get_transcript"}
    assert json.loads(result.content[0].text) == {
        "title": "Zoo",
        "channel": "jawed",
        "duration": "0:19",
        "language": "English",
        "generated": True,
        "text": "[0:00] hi",
        "part": 2,
        "parts": 2,
    }


async def test_downloads_give_the_path(monkeypatch, tmp_path):
    def audio(url, titled):
        return downloads.Download("Zoo", str(tmp_path / "Zoo [abc].mp3"), 1.5)

    monkeypatch.setattr(downloads, "audio", audio)
    _, result = await _call("download_audio", url="https://youtu.be/abc")
    assert json.loads(result.content[0].text) == {
        "title": "Zoo",
        "path": str(tmp_path / "Zoo [abc].mp3"),
        "megabytes": 1.5,
    }


async def test_download_transcript_gives_the_path_not_the_text(monkeypatch, tmp_path):
    def save(url, languages, timestamps):
        assert (languages, timestamps) == (["es"], True)
        return SimpleNamespace(language="Spanish", is_generated=False), tmp_path / "Zoo [abc].txt"

    monkeypatch.setattr(transcripts, "save", save)
    _, result = await _call("download_transcript", url="abc", languages=["es"], timestamps=True)
    assert json.loads(result.content[0].text) == {
        "language": "Spanish",
        "generated": False,
        "path": str(tmp_path / "Zoo [abc].txt"),
    }


async def test_errors_reach_the_agent(monkeypatch):
    def video(url, max_height, titled):
        raise downloads.DownloadError("[youtube] abc: Video unavailable")

    monkeypatch.setattr(downloads, "video", video)
    _, result = await _call("download_video", url="abc")
    assert result.is_error and "Video unavailable" in result.content[0].text


class _Params(BaseModel, extra="allow"):
    pass


class _Lo9i(ClientExtension):
    """lo9i's side of background work: records the notifications it gets."""

    identifier = "lo9i/background"

    def __init__(self) -> None:
        self.told: list[tuple[str, dict[str, Any]]] = []
        self.finished = asyncio.Event()
        self.expected = 1

    def notifications(self):
        return [
            NotificationBinding(method=background.STARTED, params_type=_Params, handler=self._got(background.STARTED)),
            NotificationBinding(
                method=background.FINISHED, params_type=_Params, handler=self._got(background.FINISHED)
            ),
        ]

    def _got(self, method):
        async def handler(params):
            self.told.append((method, params.model_dump()))
            if sum(m == background.FINISHED for m, _ in self.told) == self.expected:
                self.finished.set()

        return handler


async def test_downloads_from_lo9i_run_in_the_background_several_at_once(monkeypatch, tmp_path):
    monkeypatch.setenv("YOUTUBE_DIR", str(tmp_path))
    # Each download waits until the other is running too: done one at a time, neither would end.
    both = threading.Barrier(2, timeout=5)

    def video(url, max_height, titled):
        both.wait()
        titled("Zoo")
        return downloads.Download("Zoo", str(tmp_path / "Zoo [abc].mp4"), 12.3)

    def audio(url, titled):
        both.wait()
        return downloads.Download("Zoo", str(tmp_path / "Zoo [abc].mp3"), 1.5)

    monkeypatch.setattr(downloads, "video", video)
    monkeypatch.setattr(downloads, "audio", audio)
    lo9i = _Lo9i()
    lo9i.expected = 2
    async with Client(mcp_server.mcp, extensions=[lo9i], mode="legacy") as client:
        meta = {background.ORIGIN: ORIGIN}
        results = await asyncio.gather(
            client.call_tool("download_video", {"url": "abc"}, meta=meta),
            client.call_tool("download_audio", {"url": "abc"}, meta=meta),
        )
        started = [json.loads(r.content[0].text) for r in results]
        await asyncio.wait_for(lo9i.finished.wait(), 5)

    assert all(s["started"] and s["folder"] == str(tmp_path) for s in started)
    works = {s["work"] for s in started}
    assert len(works) == 2
    begun = [p for m, p in lo9i.told if m == background.STARTED]
    assert {p["work"] for p in begun} == works and all(p["origin"] == ORIGIN for p in begun)
    # By its URL, then by its title once it's known.
    video_work = next(w for w in works if w.startswith("video"))
    assert [p["title"] for p in begun if p["work"] == video_work] == ["abc", "Zoo"]
    finished = {p["work"]: p for m, p in lo9i.told if m == background.FINISHED}
    assert set(finished) == works
    assert all(p["origin"] == ORIGIN and p["ok"] for p in finished.values())
    assert {p["text"] for p in finished.values()} == {
        f"Downloaded Zoo to {tmp_path / 'Zoo [abc].mp4'} (12.3 MB).",
        f"Downloaded Zoo to {tmp_path / 'Zoo [abc].mp3'} (1.5 MB).",
    }


async def test_a_background_download_that_fails_tells_why(monkeypatch, tmp_path):
    monkeypatch.setenv("YOUTUBE_DIR", str(tmp_path))

    def video(url, max_height, titled):
        raise downloads.DownloadError("[youtube] abc: Video unavailable")

    monkeypatch.setattr(downloads, "video", video)
    lo9i = _Lo9i()
    async with Client(mcp_server.mcp, extensions=[lo9i], mode="legacy") as client:
        result = await client.call_tool("download_video", {"url": "abc"}, meta={background.ORIGIN: ORIGIN})
        await asyncio.wait_for(lo9i.finished.wait(), 5)

    assert not result.is_error
    _, ended = lo9i.told[-1]
    assert ended["ok"] is False and "Video unavailable" in ended["text"] and ended["origin"] == ORIGIN

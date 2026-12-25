"""MCP server over stdio: download a YouTube video, its audio as MP3, or its transcript. lo9i starts it
(see server.yaml)."""

import asyncio
from dataclasses import asdict

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from lo9i_youtube import background, downloads, transcripts

INSTRUCTIONS = """\
Downloads YouTube videos (MP4) and their audio (MP3) into the user's download folder, and gets
their transcripts. Downloads take from seconds to minutes, depending on the video's length. Asked from
lo9i, a download returns as soon as it starts (`started`) and goes on in the background, several at once;
the user is told when each ends, with the file's path. Otherwise it returns when done: tell the user where
the file is, as you can't send it to them. To summarize a video or know what it says, use
get_transcript (all its parts, when it has several); download_transcript is for when the user wants it
as a file.
"""

mcp = MCPServer("youtube", instructions=INSTRUCTIONS)

READ_ONLY = ToolAnnotations(read_only_hint=True)


@mcp.tool()
async def download_video(ctx: Context, url: str, max_height: int = 1080) -> dict:
    """Download a YouTube video as MP4 into the user's download folder, at the best resolution up to
    `max_height` (720, 1080, 2160…). In the background: returns `started` and the folder at once, and the
    user is told when it's done, with its path. Otherwise, when done: its title, path and size in MB."""
    return await _download(ctx, "video", url, lambda titled: downloads.video(url, max_height, titled))


@mcp.tool()
async def download_audio(ctx: Context, url: str) -> dict:
    """Download a YouTube video's audio as MP3 into the user's download folder, tagged with its title and
    channel and with its thumbnail as the cover. Returns as download_video does."""
    return await _download(ctx, "audio", url, lambda titled: downloads.audio(url, titled))


async def _download(ctx: Context, what: str, url: str, download) -> dict:
    origin = background.origin(ctx.request_context.meta)
    if origin is not None:
        work = await background.start(ctx.session, origin, what, url, download)
        return {"started": True, "work": work, "folder": str(downloads.folder())}
    try:
        done = await asyncio.to_thread(download, lambda title: None)
    except downloads.DownloadError as e:
        raise ToolError(str(e)) from None
    return asdict(done)


@mcp.tool(annotations=READ_ONLY)
async def get_transcript(url: str, languages: list[str] | None = None, timestamps: bool = False, part: int = 1) -> dict:
    """A YouTube video's transcript, to summarize the video or answer about it: its title, channel and
    duration, the transcript's language, whether YouTube generated it (rather than the uploader writing it)
    and its text, in sections of about five minutes, each a paragraph starting with [m:ss]. `languages` are
    codes in order of preference (["es", "en"]); without them, the language spoken in the video. With
    `timestamps`, one line per caption starting with [m:ss] instead. A long transcript comes in `parts`:
    this returns `part` (from 1); ask for the rest, one by one, to read all of it."""
    try:
        found = await asyncio.to_thread(transcripts.fetch, url, languages, timestamps, part)
    except transcripts.TranscriptError as e:
        raise ToolError(str(e)) from None
    return asdict(found)


@mcp.tool()
async def download_transcript(url: str, languages: list[str] | None = None, timestamps: bool = False) -> dict:
    """Save a YouTube video's whole transcript as a text file in the user's download folder: a paragraph
    every few minutes, or with `timestamps` a line per caption starting with [m:ss]. `languages` are
    get_transcript's. Returns its language, whether YouTube generated it, and the file's path."""
    try:
        found, path = await asyncio.to_thread(transcripts.save, url, languages, timestamps)
    except transcripts.TranscriptError as e:
        raise ToolError(str(e)) from None
    return {"language": found.language, "generated": found.is_generated, "path": str(path)}


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()

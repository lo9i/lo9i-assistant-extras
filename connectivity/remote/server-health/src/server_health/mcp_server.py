"""MCP server over stdio: the health of the user's servers. lo9i starts it (server.yaml) with the plugin's settings
as env values and HEALTH_DATA, the folder where the page's monitor keeps its last round (monitor.py):

    HEALTH_DATA=/path HEALTH_HOSTS=sigsegv ... server-health-mcp
"""

import logging
import time
from dataclasses import replace
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from . import settings
from .monitor import Report, State, run_checks, state_path

INSTRUCTIONS = """\
The health of the user's Linux servers (online, Apache, MySQL, disk, memory, CPU load) and of their sites (HTTP
status and response time), and when the sites' certificates and domains expire. The plugin checks them on its own
every few minutes (expiry dates only when new or near expiry) and tells the user on WhatsApp when something goes
wrong and when it's back to normal. check_health checks now and gives the report; health_status gives the last
automatic check and the last alert sent, without checking.
"""

mcp = MCPServer("server-health", instructions=INSTRUCTIONS)

READ_ONLY = ToolAnnotations(read_only_hint=True)


@mcp.tool(annotations=READ_ONLY)
async def check_health(
    host: Annotated[
        str, Field(description="Only this host, by its SSH name; empty for every host in the settings")
    ] = "",
) -> dict:
    """Checks the servers now (over SSH: online, Apache, MySQL, disk per mount, memory, CPU load), their sites (from
    this computer: HTTP status, response time, certificate chain), each HTTPS site's certificate expiry and each
    site's domain registration expiry (days left, with the date), and gives the report: problems first, then every
    check with its value. Takes up to a minute. Read-only; it sends no alert."""
    s = settings.from_env()
    if host.strip():
        s = replace(s, hosts=(host.strip(),))
    report = await run_checks(s, _discovered(), fresh=True)
    return _result(report)


@mcp.tool(annotations=READ_ONLY)
def health_status() -> dict:
    """The last automatic check (every few minutes, while the plugin is on), without checking again: its report,
    the problems being followed, and the last WhatsApp alert, or why it couldn't be sent."""
    state = State(state_path())
    s = settings.from_env()
    if state.report is None:
        return {"report": "No automatic check has run yet: the plugin runs its first one a minute after it starts."}
    return {
        **_result(state.report),
        "minutes_ago": round((time.time() - state.report.checked_at) / 60),
        "every_minutes": s.interval_minutes,
        "last_alert": state.alert or None,
    }


@mcp.tool(annotations=READ_ONLY)
def badge(
    day: Annotated[str, Field(description="The user's day, YYYY-MM-DD")] = "",
    language: Annotated[str, Field(description="en or es")] = "en",
) -> dict:
    """For lo9i, which calls it itself (server.yaml's badge:): how many problems the last automatic check found, the
    count beside the Server health page in its sidebar (its docs/plugin-badges.md)."""
    state = State(state_path())
    count = len(state.report.problems) if state.report else 0
    if language == "es":
        label = "1 problema en tus servidores" if count == 1 else f"{count} problemas en tus servidores"
    else:
        label = "1 problem on your servers" if count == 1 else f"{count} problems on your servers"
    return {"count": count, "label": label}


def _discovered() -> dict[str, list[str]]:
    state = State(state_path())
    return state.report.discovered if state.report else {}


def _result(report: Report) -> dict:
    return {
        "report": report.text(),
        "problems": [c.line() for c in report.problems],
    }


def main() -> None:
    # httpx logs every request at INFO.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    mcp.run()


if __name__ == "__main__":
    main()

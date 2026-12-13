"""A round of checks: every monitored host over ssh (its switch on the Hosts page) and every site, side by side,
into one report; and the monitor, which runs one every interval in the page's process (web/app.py, which lo9i keeps
running while the plugin is on), tells the user what changed (alerts.py) on the
channels set (notify.py), and keeps what it found in
{data}/health/state.json for the page and the tools.

When this computer itself is offline every check would fail: the round is skipped instead, and nothing is told."""

import asyncio
import contextlib
import json
import logging
import os
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from ..ssh import Ssh
from . import alerts, expiry, notify, probe, sites
from .checks import MARK, Check, host_checks, site_checks, slow_queries
from .folder import folder
from .settings import Settings

log = logging.getLogger(__name__)

# The first round waits this long after the process starts, so lo9i's channels have connected.
FIRST_DELAY_SECONDS = 30.0
_INTERNET = (("1.1.1.1", 443), ("8.8.8.8", 53), ("9.9.9.9", 443))

# Each channel's delivery of an alert (notify.send).
Send = Callable[[str], Awaitable[list[notify.Delivery]]]
# The hosts to check, each with its hostname (for a ping when ssh fails): read again every round, so a host's switch
# applies at its next one.
Targets = Callable[[], Awaitable[list[tuple[str, str]]]]
# A group's title in the report.
TITLES = {"sites": "Sites:", "domains": "Domains:"}


@dataclass
class Report:
    checked_at: float
    checks: list[Check] = field(default_factory=list)
    # The scopes whose every check ran: hosts reached, and the listed sites.
    covered: set[str] = field(default_factory=set)
    # The sites found in each host's Apache, kept for a round the host isn't reached.
    discovered: dict[str, list[str]] = field(default_factory=dict)
    slow_queries: dict[str, int] = field(default_factory=dict)
    # This computer was offline: nothing was checked.
    offline: bool = False

    @property
    def problems(self) -> list[Check]:
        return [c for c in self.checks if c.level in ("warn", "crit")]

    def as_dict(self) -> dict[str, Any]:
        return {
            "checked_at": self.checked_at,
            "offline": self.offline,
            "checks": [c.as_dict() for c in self.checks],
            "discovered": self.discovered,
            "slow_queries": self.slow_queries,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Report":
        return cls(
            data.get("checked_at", 0),
            [Check(**c) for c in data.get("checks", [])],
            discovered=data.get("discovered", {}),
            slow_queries=data.get("slow_queries", {}),
            offline=data.get("offline", False),
        )

    def text(self) -> str:
        """The report as the tool gives it: problems first, then each scope's checks."""
        if self.offline:
            return "This computer is offline, so nothing could be checked."
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(self.checked_at))
        problems = self.problems
        head = f"Checked {when}: " + (
            "all good." if not problems else f"{len(problems)} problem{'s' * (len(problems) > 1)}."
        )
        lines = [head]
        lines += [f"{MARK[c.level]} {c.line()}" for c in problems]
        scopes = list(dict.fromkeys(c.scope for c in self.checks))
        for scope in scopes:
            lines.append("")
            lines.append(TITLES.get(scope, f"{scope}:"))
            lines += [f"{MARK[c.level]} {c.label}: {c.value}" + (f" ({c.note})" if c.note else "")
                      for c in self.checks if c.scope == scope]  # fmt: skip
            if scope in self.slow_queries:
                lines.append(f"• MySQL slow queries since it started: {self.slow_queries[scope]}")
        return "\n".join(lines)


async def run_checks(
    s: Settings,
    hosts: list[tuple[str, str]],
    ssh: Ssh,
    discovered: dict[str, list[str]] | None = None,
    fresh: bool = False,
) -> Report:
    """Every host (name, hostname) and site now. `discovered`: each host's sites from before, checked when it isn't
    reached.
    Certificates and domains are looked up when due (expiry.py: new, unknown, or near expiry), or now if `fresh`."""
    report = Report(time.time())
    if not await online():
        report.offline = True
        return report
    facts = await asyncio.gather(*(probe.gather(name, ssh, address) for name, address in hosts))
    known = discovered or {}
    jobs: list[tuple[str, list[str]]] = []
    for f in facts:
        report.checks += host_checks(f, s)
        if f.reached:
            report.covered.add(f.host)
            if (count := slow_queries(f)) is not None:
                report.slow_queries[f.host] = count
        if not s.sites:
            found = sites.discover(f.vhosts) if f.reached else known.get(f.host, [])
            report.discovered[f.host] = found
            jobs.append((f.host, found))
    if s.sites:
        jobs.append(("sites", list(s.sites)))
        report.covered.add("sites")
    answers = await asyncio.gather(*(sites.check(urls, s.site_ms) for _, urls in jobs))
    for (scope, _), found in zip(jobs, answers, strict=True):
        report.checks += site_checks(found, s, scope)
    cache = expiry.Cache(expiry.cache_path())
    await expiry.refresh(cache, (u for _, urls in jobs for u in urls), s, fresh)
    report.checks += expiry.expiry_checks(cache, jobs, s, date.today())
    report.covered.add("domains")
    return report


async def online() -> bool:
    """Whether this computer reaches the internet at all."""
    for host, port in _INTERNET:
        with contextlib.suppress(OSError, TimeoutError):
            _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 5)
            writer.close()
            return True
    return False


class State:
    """{data}/state.json: the levels last told (alerts.py), the last report, and the last alert or why it failed."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.reload()

    def reload(self) -> None:
        """What the file says now: after something else wrote it (health/migrate.py)."""
        data = self._read()
        self.levels: dict[str, str] = data.get("levels", {})
        self.report = Report.from_dict(data["report"]) if data.get("report") else None
        self.alert: dict[str, Any] = data.get("alert", {})

    def _read(self) -> dict[str, Any]:
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}

    def save(self) -> None:
        data = {"levels": self.levels, "report": self.report.as_dict() if self.report else None, "alert": self.alert}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=1, ensure_ascii=False))
        os.replace(temporary, self.path)


def delivered(alert: dict[str, Any]) -> tuple[list[str], list[tuple[str, str]]]:
    """The channels an alert went on, and those it didn't with why."""
    deliveries = alert.get("deliveries", [])
    sent = [d["channel"] for d in deliveries if d.get("ok")]
    return sent, [(d["channel"], d.get("detail", "")) for d in deliveries if not d.get("ok")]


def state_path() -> Path:
    return folder() / "state.json"


async def check_round(state: State, s: Settings, send: Send, hosts: list[tuple[str, str]], ssh: Ssh) -> Report:
    """One round: check, tell what changed, keep it. The alert goes on each channel on its own, and counts as sent only
    where the channel took it; when none did, the levels stay as they were, so the next round tries to tell it again.
    A host whose switch was turned off has its problems forgotten without telling: turned on again, it starts
    afresh."""
    report = await run_checks(s, hosts, ssh, state.report.discovered if state.report else None)
    if report.offline:
        return report
    state.report = report
    checked = {name for name, _ in hosts} | {"sites", "domains"}
    dropped = {alerts.scope_of(k) for k in state.levels} - checked
    levels, changes = alerts.compare(state.levels, report.checks, report.covered | dropped)
    if changes:
        text = alerts.message(changes)
        deliveries = await send(text)
        state.alert = {"at": report.checked_at, "text": text, "deliveries": [d.as_dict() for d in deliveries]}
        for d in deliveries:
            if not d.ok:
                log.warning("Alert not sent on %s: %s", d.channel, d.detail)
        if not any(d.ok for d in deliveries):
            state.save()
            return report
    state.levels = levels
    state.save()
    return report


class Monitor:
    """Runs a round every interval until cancelled; `now()` runs one at once (the page's Check now)."""

    def __init__(self, state: State, settings: Settings, send: Send, targets: Targets, ssh: Ssh) -> None:
        self.state, self.settings, self.send, self.targets, self.ssh = state, settings, send, targets, ssh
        self._lock = asyncio.Lock()

    async def now(self) -> Report:
        async with self._lock:
            return await check_round(self.state, self.settings, self.send, await self.targets(), self.ssh)

    async def run(self, first_delay: float = FIRST_DELAY_SECONDS) -> None:
        await asyncio.sleep(first_delay)
        while True:
            try:
                await self.now()
            except Exception:
                log.exception("A round of checks failed")
            await asyncio.sleep(self.settings.interval_minutes * 60)

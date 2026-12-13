"""From what a host and its sites said to checks, each ok, warn or crit, with the value it was judged on."""

from dataclasses import asdict, dataclass
from typing import Literal

from .probe import Facts
from .settings import Settings
from .sites import Answer

# unknown: a value that couldn't be read (an expiry date), shown but never alerted on (alerts.py).
Level = Literal["ok", "warn", "crit", "unknown"]
# Shown before a check in the report and the alerts.
MARK = {"ok": "✅", "warn": "⚠️", "crit": "🔴", "unknown": "❔"}


@dataclass(frozen=True)
class Check:
    # Unique across all hosts, starting with its scope: what alerts.py follows from one round to the next.
    key: str
    # The host it's about (a site's when it was found in its Apache), or "sites" for the sites the user listed.
    scope: str
    label: str
    level: Level
    value: str
    # The limit it crossed, or why there's no value.
    note: str = ""

    def line(self) -> str:
        own = "://" in self.label or self.label.startswith(("certificate ", "domain "))
        where = "" if self.scope in ("sites", "domains") or own else f"{self.scope} "
        return f"{where}{self.label}: {self.value}" + (f" ({self.note})" if self.note else "")

    def as_dict(self) -> dict:
        return asdict(self)


def host_checks(facts: Facts, s: Settings) -> list[Check]:
    h = facts.host
    if not facts.reached:
        pinged = " It answers ping, so it's up but SSH fails." if facts.pings else " It doesn't answer ping either."
        return [Check(f"{h}:online", h, "online", "crit", "unreachable", facts.error + "." + pinged)]
    v = facts.values
    out = [Check(f"{h}:online", h, "online", "ok", "up " + _uptime(v.get("uptime", "")))]
    out += _load(h, v, s)
    out += _memory(h, v, s)
    for used, mount in facts.disks:
        level: Level = "crit" if used >= s.disk_crit else "warn" if used >= s.disk_warn else "ok"
        limit = s.disk_crit if level == "crit" else s.disk_warn
        out.append(Check(f"{h}:disk:{mount}", h, f"disk {mount}", level, f"{used:.0f}%", _over(level, limit, "%")))
    out += _apache(h, v)
    out += _mysql(h, v, s)
    return out


def site_checks(answers: list[Answer], s: Settings, scope: str) -> list[Check]:
    out = []
    for a in answers:
        key = f"{scope}:site:{a.url}"
        if a.error:
            out.append(Check(key, scope, a.url, "crit", "down", a.error))
        elif a.status >= 400:
            out.append(Check(key, scope, a.url, "crit", f"HTTP {a.status}", f"{a.ms:.0f} ms"))
        elif a.certificate:
            out.append(Check(key, scope, a.url, "warn", f"HTTP {a.status}", a.certificate))
        elif a.ms > s.site_ms:
            out.append(Check(key, scope, a.url, "warn", f"{a.ms:.0f} ms", f"HTTP {a.status}, limit {s.site_ms:.0f} ms"))
        else:
            out.append(Check(key, scope, a.url, "ok", f"HTTP {a.status}", f"{a.ms:.0f} ms"))
    return out


def _load(h: str, v: dict[str, str], s: Settings) -> list[Check]:
    try:
        loads = [float(x) for x in v["load"].split()]
        cores = max(1, int(v.get("cores") or 1))
    except (KeyError, ValueError):
        return []
    per_core = loads[1] / cores
    level: Level = "warn" if per_core > s.load_per_core else "ok"
    value = f"{per_core:.2f} per core"
    note = f"load {' '.join(f'{x:.2f}' for x in loads)} on {cores} cores" + (
        f", limit {s.load_per_core:g}" if level != "ok" else ""
    )
    return [Check(f"{h}:cpu", h, "CPU load", level, value, note)]


def _memory(h: str, v: dict[str, str], s: Settings) -> list[Check]:
    try:
        total, available = int(v["mem_total"]), int(v["mem_available"])
    except (KeyError, ValueError):
        return []
    used = 100 * (total - available) / total if total else 0
    level: Level = "warn" if used >= s.memory_warn else "ok"
    note = f"{(total - available) / 1048576:.1f} of {total / 1048576:.1f} GB" + (
        f", limit {s.memory_warn:g}%" if level != "ok" else ""
    )
    return [Check(f"{h}:memory", h, "memory", level, f"{used:.0f}%", note)]


def _apache(h: str, v: dict[str, str]) -> list[Check]:
    if "apache" not in v:
        return []
    unit, _, state = v["apache"].partition(" ")
    if state != "active":
        return [Check(f"{h}:apache", h, "Apache", "crit", state or "not running", f"service {unit}")]
    code = v.get("apache_http", "")
    if code in ("", None):
        return [Check(f"{h}:apache", h, "Apache", "ok", "running")]
    if code == "000":
        return [Check(f"{h}:apache", h, "Apache", "crit", "not answering", "running, but no answer on port 80")]
    return [Check(f"{h}:apache", h, "Apache", "ok", "running", f"HTTP {code} on port 80")]


def _mysql(h: str, v: dict[str, str], s: Settings) -> list[Check]:
    if "mysql" not in v:
        return []
    unit, _, state = v["mysql"].partition(" ")
    if state != "active":
        return [Check(f"{h}:mysql", h, "MySQL", "crit", state or "not running", f"service {unit}")]
    ping = v.get("mysql_ping", "")
    if "is alive" not in ping:
        if "access denied" in ping.lower():
            return [Check(f"{h}:mysql", h, "MySQL", "warn", "running", "can't sign in to check it: " + ping[:120])]
        return [Check(f"{h}:mysql", h, "MySQL", "crit", "not answering", ping[:160] or "mysqladmin ping failed")]
    out = [Check(f"{h}:mysql", h, "MySQL", "ok", "running", "answers ping")]
    try:
        connected, most = int(v["mysql_threads_connected"]), int(v["mysql_max_connections"])
    except (KeyError, ValueError):
        return out
    share = 100 * connected / most if most else 0
    level: Level = "warn" if share >= s.mysql_connections else "ok"
    note = f"{connected} of {most}" + (f", limit {s.mysql_connections:g}%" if level != "ok" else "")
    out.append(Check(f"{h}:mysql:connections", h, "MySQL connections", level, f"{share:.0f}%", note))
    return out


def slow_queries(facts: Facts) -> int | None:
    """MySQL's slow queries since it started, for the report; never an alert."""
    try:
        return int(facts.values["mysql_slow_queries"])
    except (KeyError, ValueError):
        return None


def _over(level: Level, limit: float, unit: str) -> str:
    return "" if level == "ok" else f"limit {limit:g}{unit}"


def _uptime(seconds: str) -> str:
    try:
        total = int(float(seconds))
    except ValueError:
        return ""
    days, hours = total // 86400, total % 86400 // 3600
    return f"{days} d {hours} h" if days else f"{hours} h {total % 3600 // 60} min"

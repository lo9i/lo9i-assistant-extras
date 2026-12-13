"""When to tell the user: only when a check's level changes. A problem is told when it appears (or gets worse or
better while still a problem), and once more when it's back to ok; a problem that stays as it was is never told
again. The levels told last are kept between rounds (monitor.py saves them), so a restart doesn't tell them again.

A check missing from a round says nothing: its host wasn't reached (its scope isn't among those `covered`), and
its last level stands, so a host coming back doesn't tell every one of its checks as recovered. Missing from a
scope that was covered (a site taken off the list, a disk unmounted), it's forgotten without telling. A check whose
value couldn't be read (unknown: a domain's expiry no registry gives) is never told, and keeps its last level."""

from dataclasses import dataclass

from .checks import MARK, Check

OK = "ok"
UNKNOWN = "unknown"


@dataclass(frozen=True)
class Change:
    check: Check
    before: str

    @property
    def recovered(self) -> bool:
        return self.check.level == OK


def compare(before: dict[str, str], checks: list[Check], covered: set[str]) -> tuple[dict[str, str], list[Change]]:
    """The levels to keep after this round, and the changes to tell. Only problems are kept: a check that's ok,
    or new and ok, has nothing to tell."""
    seen = {c.key for c in checks}
    after = {k: level for k, level in before.items() if k not in seen and scope_of(k) not in covered}
    changes = []
    for c in checks:
        if c.level == UNKNOWN:
            if c.key in before:
                after[c.key] = before[c.key]
            continue
        was = before.get(c.key, OK)
        if c.level != OK:
            after[c.key] = c.level
        if c.level != was:
            changes.append(Change(c, was))
    return after, changes


def scope_of(key: str) -> str:
    """Every key starts with its scope (checks.Check.key)."""
    return key.split(":", 1)[0]


def message(changes: list[Change]) -> str:
    """Short, for WhatsApp: what went wrong with its values, then what's back to normal."""
    problems = [c for c in changes if not c.recovered]
    recovered = [c for c in changes if c.recovered]
    lines = []
    if problems:
        lines.append("Server health: " + ("a problem" if len(problems) == 1 else f"{len(problems)} problems"))
        lines += [f"{MARK[c.check.level]} {c.check.line()}" for c in problems]
    if recovered:
        if lines:
            lines.append("")
        lines.append("Back to normal:")
        lines += [f"{MARK[OK]} {c.check.line()}" for c in recovered]
    return "\n".join(lines)

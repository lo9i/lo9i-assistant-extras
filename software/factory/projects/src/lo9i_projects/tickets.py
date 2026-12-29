"""A project's open tickets, from the github and jira plugins through lo9i (its docs/plugin-calls.md). This plugin
declares those plugins' read-only tools in server.yaml (`calls:`), so lo9i gives its processes its address and a
token of the plugin's own (LO9I_URL, LO9I_PLUGIN, LO9I_PLUGIN_TOKEN) and makes each call for it: the other plugins'
keys stay theirs, and only their answers come back. What comes back was written by others: the page shows it escaped,
and a ticket goes to an agent only as background, through lo9i's own dialog (base.html's workOnTicket)."""

import json
import os
import re
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

GITHUB = "github"
JIRA = "jira"
TRACKERS = (GITHUB, JIRA)
# How many tickets the table lists, the oldest first: as many from each tracker, then the oldest of them all.
LIMIT = 50
# What GitHub's open issues show as their status (the table lists no closed ones).
GITHUB_OPEN = "Open"
# The status filter's choices besides a status of its own: all of them, Done too.
WITH_DONE = "*"
# lo9i waits up to a minute for a call; a little more here, so its answer says why.
TIMEOUT = 70.0


class TicketsError(Exception):
    """lo9i, or the tracker's plugin, couldn't give them. The text says why; `missing` when lo9i is too old to make
    calls for plugins, `unavailable` when the tracker's plugin isn't installed or on."""

    def __init__(self, text: str, kind: str = "") -> None:
        super().__init__(text)
        self.kind = kind


@dataclass(frozen=True)
class Ticket:
    tracker: str
    # What the tracker calls it: #12 on GitHub (`ref` is owner/repo#12), APP-7 on Jira.
    key: str
    ref: str
    title: str
    # GitHub's labels, or Jira's status.
    status: list[str]
    assignee: str
    updated: str
    url: str
    # Jira's status, or GitHub's Open.
    state: str = ""
    # When it was opened (ISO), to list both trackers' together; empty from a tracker's plugin too old to say.
    created: str = ""


@dataclass
class Found:
    """The tickets of every tracker a project is linked to, the oldest first, and the trackers that couldn't be read
    (with why)."""

    tickets: list[Ticket] = field(default_factory=list)
    failed: dict[str, "TicketsError"] = field(default_factory=dict)


@dataclass(frozen=True)
class PullRequest:
    # #12 (its repository is the project's).
    key: str
    title: str
    author: str
    draft: bool
    updated: str
    url: str
    # The github plugin's words: approved, changes requested, review required or no reviews.
    review: str = ""
    # passing, failing, pending or none; the names of the failed ones.
    checks: str = ""
    failed_checks: tuple[str, ...] = ()
    # owner/repo#12, as the github plugin takes it.
    ref: str = ""
    unresolved_comments: int = 0
    # The branch it goes into; empty when the github plugin doesn't say.
    base: str = ""
    # The branch the project's work goes into: its own main_branch, else the repository's default one.
    main: str = ""
    # Its own branch, which the page's search matches.
    branch: str = ""
    # Whether it has conflicts with its base; None when GitHub doesn't know yet, or the github plugin doesn't say.
    conflicts: bool | None = None

    @property
    def hotfix(self) -> bool:
        """Whether it goes into another branch than the project's work does; not when either isn't known."""
        return bool(self.base and self.main) and self.base != self.main

    @property
    def to_address(self) -> bool:
        """Whether something waits for its author: changes asked for, review comments not resolved, failing checks,
        conflicts with its base."""
        return bool(
            self.review == "changes requested"
            or self.checks == "failing"
            or self.unresolved_comments > 0
            or self.conflicts
        )


def trackers(project: Mapping[str, Any]) -> list[str]:
    """The trackers the project is linked to, GitHub first."""
    linked = {GITHUB: project.get("github_repo"), JIRA: project.get("jira_project")}
    return [tracker for tracker in TRACKERS if linked[tracker]]


def belongs(project: Mapping[str, Any], tracker: str, ref: str) -> bool:
    """Whether `ref` is a ticket of the project's on the tracker: owner/repo#12 of its repository, APP-7 of its Jira
    project (with a board, which may show other projects' too, any Jira key)."""
    if tracker not in trackers(project):
        return False
    if tracker == GITHUB:
        repo, hash_, number = ref.rpartition("#")
        return bool(hash_) and repo.lower() == str(project["github_repo"]).lower() and number.isdigit()
    prefix, dash, number = ref.rpartition("-")
    if not (dash and number.isdigit() and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", prefix)):
        return False
    return bool(project.get("jira_board")) or prefix.upper() == str(project["jira_project"]).upper()


def all_tickets(
    project: Mapping[str, Any],
    mine: bool = False,
    text: str = "",
    status: str = "",
    env: Mapping[str, str] | None = None,
) -> Found:
    """The open tickets of each tracker the project is linked to (read at once; Jira's from its board when it has
    one), together: the oldest first, at most LIMIT of them all (each tracker gives its LIMIT oldest, so they're the
    oldest of both). A tracker that can't be read is in `failed`, the others still listed. `status` as open_tickets
    takes it."""
    linked = trackers(project)
    with ThreadPoolExecutor(max_workers=max(len(linked), 1)) as pool:
        asked = {t: pool.submit(open_tickets, project, t, mine, text, env, status) for t in linked}
    found = Found()
    for tracker, future in asked.items():
        try:
            found.tickets += future.result()
        except TicketsError as e:
            found.failed[tracker] = e
    # Each tracker's come oldest first; when a tracker's plugin doesn't say when they were opened, they stay so.
    if all(x.created for x in found.tickets):
        found.tickets.sort(key=lambda x: _when(x.created))
    found.tickets = found.tickets[:LIMIT]
    return found


def statuses(found: list[Ticket], picked: str = "") -> list[str]:
    """The statuses the filter offers: those of the tickets listed, and the one picked."""
    named = {x.state for x in found if x.state} | ({picked} if picked and picked != WITH_DONE else set())
    return sorted(named, key=str.casefold)


def open_tickets(
    project: Mapping[str, Any],
    tracker: str,
    mine: bool = False,
    text: str = "",
    env: Mapping[str, str] | None = None,
    status: str = "",
) -> list[Ticket]:
    """The project's open tickets on the tracker, the oldest (first created) first; with `mine`, only those assigned
    to the user, as the tracker's plugin is signed in: GitHub's `assignee:@me` (the user of the github plugin's token
    or GitHub CLI login), Jira's `assignee = currentUser()` (the user of the jira plugin's account). With `text`, only
    those the tracker finds it in (GitHub's search words, Jira's `text ~`), searched by the tracker, not among the
    ones listed. `status` empty, those not done yet (Jira's statusCategory != Done; GitHub's open ones); WITH_DONE,
    Jira's done ones too; else only those in that status (on GitHub, Open). Raises TicketsError."""
    text = " ".join(text.split())
    if tracker == GITHUB and status not in ("", WITH_DONE) and status.casefold() != GITHUB_OPEN.casefold():
        return []
    if tracker == GITHUB:
        assigned = " assignee:@me" if mine else ""
        words = "".join(" " + word for word in _github_words(text))
        query = f"is:issue is:open repo:{project['github_repo']}{assigned}{words} sort:created-asc"
        found = _call(GITHUB, "search", {"query": query, "limit": LIMIT}, env)
        return [_github(item) for item in _items(found)]
    if tracker == JIRA:
        assigned = " AND assignee = currentUser()" if mine else ""
        matching = f" AND text ~ {_jql_value(text)}" if text else ""
        if status == WITH_DONE:
            state = ""
        else:
            state = f" AND status = {_jql_value(status)}" if status else " AND statusCategory != Done"
        if board := project.get("jira_board"):
            # The board's own filter says which; these only narrow it.
            narrowing = f"{state}{assigned}{matching}".removeprefix(" AND ")
            jql = f"{narrowing} ORDER BY created ASC".strip()
            found = _call(JIRA, "board_issues", {"board": int(board), "jql": jql, "limit": LIMIT}, env)
            return [_jira(item) for item in _items(found)]
        jql = f"project = {_jql_value(project['jira_project'])}{state}{assigned}{matching}"
        jql += " ORDER BY created ASC"
        found = _call(JIRA, "search_issues", {"jql": jql, "limit": LIMIT}, env)
        return [_jira(item) for item in _items(found)]
    raise TicketsError(f"{tracker} isn't a tracker.")


def open_prs(project: Mapping[str, Any], mine: bool = False, env: Mapping[str, str] | None = None) -> list[PullRequest]:
    """The open pull requests of the project's GitHub repository, the most recently updated first; with `mine`, only
    those the user opened (as the github plugin is signed in); each with its review decision, its checks and
    whether it has conflicts. Raises TicketsError."""
    found = _call(GITHUB, "open_prs", {"repo": project["github_repo"], "mine": mine, "limit": LIMIT}, env)
    return [_pull_request(item, project.get("main_branch") or "") for item in _items(found)]


def pr_feedback(ref: str, env: Mapping[str, str] | None = None) -> str:
    """What there is to address in a pull request, as the text of the agent's brief: its branch, conflicts, failed
    checks and comments, the shortest first. What to do about them is in the brief lo9i writes. Raises TicketsError."""
    found = _one(_call(GITHUB, "pr_feedback", {"ref": ref}, env))
    parts = [f"Branch: {found.get('branch')} (into {found.get('base')})"]
    if found.get("conflicts"):
        parts.append(f"Conflicts: it has merge conflicts with {found.get('base')}, so it can't be merged")
    if by := found.get("changes_requested_by"):
        parts.append(f"Changes requested by: {', '.join(by)}")
    if checks := found.get("failed_checks"):
        parts.append("\n".join(["Failing checks:", *(f"- {c['name']} {c['link']}".rstrip() for c in checks)]))
    parts += [_review_comment(thread) for thread in found.get("review_comments") or []]
    parts += [f"Comment by {c['author']}:\n{c['body']}" for c in found.get("comments") or []]
    return "\n\n".join(parts)


def _review_comment(thread: Mapping[str, Any]) -> str:
    line = f":{thread['line']}" if thread.get("line") else ""
    outdated = " (the code changed since)" if thread.get("outdated") else ""
    said = [f"{c['author']}: {c['body']}" for c in thread.get("comments") or []]
    return "\n".join([f"Review comment on {thread.get('path')}{line}{outdated}:", *said])


def ticket_text(tracker: str, ref: str, env: Mapping[str, str] | None = None) -> str:
    """A ticket's text: GitHub's body, Jira's description. Raises TicketsError."""
    if tracker == GITHUB:
        return str(_one(_call(GITHUB, "get_issue", {"ref": ref}, env)).get("body") or "")
    if tracker == JIRA:
        return str(_one(_call(JIRA, "get_issue", {"key": ref}, env)).get("description") or "")
    raise TicketsError(f"{tracker} isn't a tracker.")


def _one(found: dict[str, Any]) -> dict[str, Any]:
    """A tool's one object, which its MCP server may give wrapped as {"result": {...}}."""
    inner = found.get("result")
    return inner if isinstance(inner, dict) else found


def _call(plugin: str, tool: str, arguments: dict[str, Any], env: Mapping[str, str] | None) -> dict[str, Any]:
    """The tool's structured answer (a list comes as {"result": [...]}). Raises TicketsError."""
    env = os.environ if env is None else env
    url, me, token = env.get("LO9I_URL", ""), env.get("LO9I_PLUGIN", ""), env.get("LO9I_PLUGIN_TOKEN", "")
    if not (url and me and token):
        raise TicketsError("lo9i gave this page no way to read other plugins (it needs a newer lo9i).", "missing")
    try:
        answer = httpx.post(
            f"{url}/plugins/{me}/calls",
            json={"plugin": plugin, "tool": tool, "arguments": arguments},
            # lo9i answers only requests that say which client they come from.
            headers={"Authorization": f"Bearer {token}", "X-Lo9i-Client": me},
            timeout=TIMEOUT,
        )
    except httpx.HTTPError as e:
        raise TicketsError(f"lo9i didn't answer: {e or type(e).__name__}") from None
    if answer.status_code != 200:
        raise TicketsError(_detail(answer), "unavailable" if answer.status_code == 503 else "")
    return _structured(answer.json())


def _structured(result: Mapping[str, Any]) -> dict[str, Any]:
    if result.get("is_error"):
        raise TicketsError(str(result.get("text") or "The tracker's plugin failed."))
    if isinstance(result.get("structured"), dict):
        return result["structured"]
    try:
        found = json.loads(str(result.get("text") or "null"))
    except ValueError:
        raise TicketsError("The tracker's plugin answered something that isn't JSON.") from None
    return found if isinstance(found, dict) else {"result": found}


def _items(found: Mapping[str, Any]) -> list[dict[str, Any]]:
    items = found.get("result")
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _detail(answer: httpx.Response) -> str:
    try:
        return str(answer.json().get("detail", "")) or f"lo9i answered {answer.status_code}."
    except ValueError:
        return answer.text[:200] or f"lo9i answered {answer.status_code}."


def _github(item: Mapping[str, Any]) -> Ticket:
    ref = str(item.get("ref") or "")
    return Ticket(
        tracker=GITHUB,
        key="#" + ref.rpartition("#")[2] if "#" in ref else ref,
        ref=ref,
        title=str(item.get("title") or ""),
        status=[str(label) for label in item.get("labels") or []],
        assignee=", ".join(str(a) for a in item.get("assignees") or []),
        updated=str(item.get("updated") or ""),
        url=str(item.get("link") or ""),
        state=GITHUB_OPEN,
        created=str(item.get("created") or ""),
    )


def _pull_request(item: Mapping[str, Any], main: str = "") -> PullRequest:
    ref = str(item.get("ref") or "")
    return PullRequest(
        key="#" + ref.rpartition("#")[2] if "#" in ref else ref,
        title=str(item.get("title") or ""),
        author=str(item.get("author") or ""),
        draft=bool(item.get("draft")),
        updated=str(item.get("updated") or ""),
        url=str(item.get("link") or ""),
        review=str(item.get("review") or ""),
        checks=str(item.get("checks") or ""),
        failed_checks=tuple(str(name) for name in item.get("failed_checks") or []),
        ref=ref,
        unresolved_comments=int(item.get("unresolved_comments") or 0),
        base=str(item.get("base") or ""),
        main=main or str(item.get("default_branch") or ""),
        branch=str(item.get("branch") or ""),
        conflicts=item.get("conflicts"),
    )


def _jira(item: Mapping[str, Any]) -> Ticket:
    key = str(item.get("key") or "")
    assignee = str(item.get("assignee") or "")
    return Ticket(
        tracker=JIRA,
        key=key,
        ref=key,
        title=str(item.get("summary") or ""),
        status=[str(item["status"])] if item.get("status") else [],
        assignee="" if assignee == "Unassigned" else assignee,
        updated=str(item.get("updated") or ""),
        url=str(item.get("link") or ""),
        state=str(item.get("status") or ""),
        created=str(item.get("created") or ""),
    )


def _when(iso: str) -> datetime:
    """A tracker's time, to compare GitHub's (2026-12-01T10:00:00Z) with Jira's (2026-12-01T10:00:00.000+0000)."""
    try:
        when = datetime.fromisoformat(iso)
    except ValueError:
        return datetime.max.replace(tzinfo=UTC)
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _github_words(text: str) -> list[str]:
    """The text's words for GitHub's search, each quoted, so they're only searched for: a word such as repo:other
    or is:closed can't change which issues are searched. GitHub's search has no escape for a quote within quotes, so
    quotes are dropped."""
    words = text.replace('"', " ").split()
    return [f'"{word}"' for word in words]


def _jql_value(value: str) -> str:
    """A value quoted for JQL."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

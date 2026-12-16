"""A project's open tickets, from the github and jira plugins through lo9i (its docs/plugin-calls.md). This plugin
declares those plugins' read-only tools in server.yaml (`calls:`), so lo9i gives its processes its address and a
token of the plugin's own (LO9I_URL, LO9I_PLUGIN, LO9I_PLUGIN_TOKEN) and makes each call for it: the other plugins'
keys stay theirs, and only their answers come back. What comes back was written by others: the page shows it escaped,
and a ticket goes to an agent only as background, through lo9i's own dialog (base.html's workOnTicket)."""

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx

GITHUB = "github"
JIRA = "jira"
TRACKERS = (GITHUB, JIRA)
# How many tickets the table lists: the oldest first.
LIMIT = 50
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


@dataclass(frozen=True)
class PullRequest:
    # #12 (its repository is the project's).
    key: str
    title: str
    author: str
    draft: bool
    updated: str
    url: str


def trackers(project: Mapping[str, Any]) -> list[str]:
    """The trackers the project is linked to, GitHub first."""
    linked = {GITHUB: project.get("github_repo"), JIRA: project.get("jira_project")}
    return [tracker for tracker in TRACKERS if linked[tracker]]


def belongs(project: Mapping[str, Any], tracker: str, ref: str) -> bool:
    """Whether `ref` is a ticket of the project's on the tracker: owner/repo#12 of its repository, APP-7 of its Jira
    project."""
    if tracker not in trackers(project):
        return False
    if tracker == GITHUB:
        repo, hash_, number = ref.rpartition("#")
        return bool(hash_) and repo.lower() == str(project["github_repo"]).lower() and number.isdigit()
    prefix, dash, number = ref.rpartition("-")
    return bool(dash) and prefix.upper() == str(project["jira_project"]).upper() and number.isdigit()


def open_tickets(
    project: Mapping[str, Any],
    tracker: str,
    mine: bool = False,
    text: str = "",
    env: Mapping[str, str] | None = None,
) -> list[Ticket]:
    """The project's open tickets on the tracker, the oldest (first created) first; with `mine`, only those assigned
    to the user, as the tracker's plugin is signed in: GitHub's `assignee:@me` (the user of the github plugin's token
    or GitHub CLI login), Jira's `assignee = currentUser()` (the user of the jira plugin's account). With `text`, only
    those the tracker finds it in (GitHub's search words, Jira's `text ~`), searched by the tracker, not among the
    ones listed. Raises TicketsError."""
    text = " ".join(text.split())
    if tracker == GITHUB:
        assigned = " assignee:@me" if mine else ""
        words = "".join(" " + word for word in _github_words(text))
        query = f"is:issue is:open repo:{project['github_repo']}{assigned}{words} sort:created-asc"
        found = _call(GITHUB, "search", {"query": query, "limit": LIMIT}, env)
        return [_github(item) for item in _items(found)]
    if tracker == JIRA:
        assigned = " AND assignee = currentUser()" if mine else ""
        matching = f" AND text ~ {_jql_value(text)}" if text else ""
        jql = f"project = {_jql_value(project['jira_project'])} AND resolution = Unresolved{assigned}{matching}"
        jql += " ORDER BY created ASC"
        found = _call(JIRA, "search_issues", {"jql": jql, "limit": LIMIT}, env)
        return [_jira(item) for item in _items(found)]
    raise TicketsError(f"{tracker} isn't a tracker.")


def open_prs(project: Mapping[str, Any], mine: bool = False, env: Mapping[str, str] | None = None) -> list[PullRequest]:
    """The open pull requests of the project's GitHub repository, the most recently updated first; with `mine`, only
    those the user opened (GitHub's `author:@me`, as the github plugin is signed in). Raises TicketsError."""
    authored = " author:@me" if mine else ""
    query = f"is:pr is:open repo:{project['github_repo']}{authored} sort:updated-desc"
    found = _call(GITHUB, "search", {"query": query, "limit": LIMIT}, env)
    return [_pull_request(item) for item in _items(found)]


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
    )


def _pull_request(item: Mapping[str, Any]) -> PullRequest:
    ref = str(item.get("ref") or "")
    return PullRequest(
        key="#" + ref.rpartition("#")[2] if "#" in ref else ref,
        title=str(item.get("title") or ""),
        author=str(item.get("author") or ""),
        draft=bool(item.get("draft")),
        updated=str(item.get("updated") or ""),
        url=str(item.get("link") or ""),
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
    )


def _github_words(text: str) -> list[str]:
    """The text's words for GitHub's search, each quoted, so they're only searched for: a word such as repo:other
    or is:closed can't change which issues are searched. GitHub's search has no escape for a quote within quotes, so
    quotes are dropped."""
    words = text.replace('"', " ").split()
    return [f'"{word}"' for word in words]


def _jql_value(value: str) -> str:
    """A value quoted for JQL."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

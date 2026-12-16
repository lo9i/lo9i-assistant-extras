"""Jira Cloud's REST API v3, signed in with the user's account email and an API token (HTTP basic auth, as Atlassian
documents for scripts). Only what the tools need: the issues a JQL query finds, one issue with its comments and
transitions, moving it through a transition, commenting, and assigning it."""

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from lo9i_jira import adf

TIMEOUT = 30
# Jira's own cap on a page of search results.
PAGE = 100
# Jira Software's board API gives at most 50 issues a page.
BOARD_PAGE = 50
MAX_RESULTS = 100
# The issue's fields the lists show.
LIST_FIELDS = ["summary", "status", "priority", "project", "issuetype", "assignee", "created", "updated"]
ISSUE_FIELDS = [*LIST_FIELDS, "description", "reporter", "labels", "duedate", "resolution"]
RECENT_COMMENTS = 5
# What the user may say to leave an issue without an assignee.
NOBODY = {"", "none", "nobody", "unassigned", "unassign", "no one", "noone"}
ME = {"me", "myself", "i", "currentuser()", "current user"}
_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_]*-\d+$")


class JiraError(Exception):
    """A message for the user (and the agent) about what went wrong."""


class RefusedError(JiraError):
    """Jira refused the email and API token (401)."""


class NotFoundError(JiraError):
    """Jira found nothing at that path (404), or what answered wasn't Jira."""


def site_url(value: str) -> str:
    """The site's base URL from what the user typed: https://xxx.atlassian.net from xxx.atlassian.net, or from a link
    to a page in it. Raises JiraError for something that isn't one."""
    value = value.strip()
    if not value:
        return ""
    if "://" not in value:
        value = "https://" + value
    parts = urlsplit(value)
    if parts.scheme not in ("https", "http") or not parts.hostname or "." not in parts.hostname:
        raise JiraError(f"{value} isn't a Jira site's address, such as https://your-site.atlassian.net.")
    port = f":{parts.port}" if parts.port else ""
    return f"https://{parts.hostname}{port}"


def jql_value(value: str) -> str:
    """A value quoted for JQL."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def issue_key(key: str) -> str:
    key = key.strip().upper()
    if not _KEY.match(key):
        raise JiraError(f"{key or 'That'} isn't an issue key, such as PROJ-123.")
    return key


@dataclass(frozen=True)
class Account:
    site: str
    email: str
    token: str


def _name(user: object) -> str:
    return str(user.get("displayName") or "") if isinstance(user, dict) else ""


def _named(value: object) -> str:
    return str(value.get("name") or "") if isinstance(value, dict) else ""


class Jira:
    def __init__(self, account: Account, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._account = account
        self._transport = transport

    @property
    def site(self) -> str:
        return self._account.site

    def link(self, key: str) -> str:
        return f"{self.site}/browse/{key}"

    async def _request(self, method: str, path: str, **kwargs) -> object:
        auth = httpx.BasicAuth(self._account.email, self._account.token)
        headers = {"Accept": "application/json"}
        try:
            async with httpx.AsyncClient(
                base_url=self.site, auth=auth, headers=headers, timeout=TIMEOUT, transport=self._transport
            ) as client:
                response = await client.request(method, path, **kwargs)
        except httpx.HTTPError as e:
            raise JiraError(f"Couldn't reach Jira at {self.site}: {e}") from None
        if response.status_code >= 400:
            raise _error(response)
        if response.status_code == 204 or not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            raise NotFoundError(f"{self.site} didn't answer as Jira does. Check the site's address.") from None

    # Reading

    async def myself(self) -> dict:
        return await self._request("GET", "/rest/api/3/myself")

    async def search(self, jql: str, limit: int = 20) -> list[dict]:
        """The issues the JQL query finds, at most `limit` (up to MAX_RESULTS), in its order."""
        limit = max(1, min(limit, MAX_RESULTS))
        issues: list[dict] = []
        token = None
        while len(issues) < limit:
            body: dict = {"jql": jql, "maxResults": min(PAGE, limit - len(issues)), "fields": LIST_FIELDS}
            if token:
                body["nextPageToken"] = token
            page = await self._request("POST", "/rest/api/3/search/jql", json=body)
            issues += [self._brief(i) for i in page.get("issues") or []]
            token = page.get("nextPageToken")
            if page.get("isLast", True) or not token or not page.get("issues"):
                break
        return issues[:limit]

    async def board_issues(self, board: int, jql: str = "", limit: int = 20) -> list[dict]:
        """The issues on a Jira Software board (those its filter finds), narrowed by `jql` when given (an ORDER BY in
        it orders them instead of the board's ranking), at most `limit` (up to MAX_RESULTS)."""
        if board <= 0:
            raise JiraError(f"{board} isn't a board's id, such as 2542 in …/boards/2542.")
        limit = max(1, min(limit, MAX_RESULTS))
        issues: list[dict] = []
        while len(issues) < limit:
            params = {"startAt": len(issues), "maxResults": min(BOARD_PAGE, limit - len(issues))}
            params["fields"] = ",".join(LIST_FIELDS)
            if jql.strip():
                params["jql"] = jql.strip()
            page = await self._request("GET", f"/rest/agile/1.0/board/{board}/issue", params=params)
            found = page.get("issues") or []
            issues += [self._brief(i) for i in found]
            if not found or len(issues) >= int(page.get("total") or 0):
                break
        return issues[:limit]

    async def issue(self, key: str) -> dict:
        """The issue with its description as text, its most recent comments and the transitions it can take."""
        key = issue_key(key)
        found = await self._request("GET", f"/rest/api/3/issue/{key}", params={"fields": ",".join(ISSUE_FIELDS)})
        fields = found.get("fields") or {}
        comments = await self._request(
            "GET",
            f"/rest/api/3/issue/{key}/comment",
            params={"orderBy": "-created", "maxResults": RECENT_COMMENTS},
        )
        recent = list(reversed(comments.get("comments") or []))
        issue = self._brief(found)
        issue.update(
            {
                "description": adf.to_text(fields.get("description")),
                "reporter": _name(fields.get("reporter")),
                "created": fields.get("created") or "",
                "resolution": _named(fields.get("resolution")),
                "labels": fields.get("labels") or [],
                "due": fields.get("duedate") or "",
                "comments_total": comments.get("total", len(recent)),
                "recent_comments": [
                    {
                        "author": _name(c.get("author")),
                        "created": c.get("created") or "",
                        "body": adf.to_text(c.get("body")),
                    }
                    for c in recent
                ],
                "transitions": [_transition(t) for t in await self.transitions(key)],
            }
        )
        return issue

    async def transitions(self, key: str) -> list[dict]:
        found = await self._request("GET", f"/rest/api/3/issue/{issue_key(key)}/transitions")
        return found.get("transitions") or []

    async def status(self, key: str) -> str:
        found = await self._request("GET", f"/rest/api/3/issue/{issue_key(key)}", params={"fields": "status"})
        return _named((found.get("fields") or {}).get("status"))

    # Changing

    async def transition(self, key: str, to: str) -> dict:
        """Moves the issue through the transition named `to`, or the one leading to the status named `to`. Raises
        JiraError listing the ones it can take when none is."""
        key = issue_key(key)
        available = await self.transitions(key)
        wanted = to.strip().casefold()
        chosen = next((t for t in available if str(t.get("name", "")).casefold() == wanted), None) or next(
            (t for t in available if _named(t.get("to")).casefold() == wanted), None
        )
        if chosen is None:
            options = "; ".join(_described(t) for t in available) or "none"
            raise JiraError(f"{key} can't move to {to!r} from where it is. It can take: {options}.")
        before = await self.status(key)
        await self._request("POST", f"/rest/api/3/issue/{key}/transitions", json={"transition": {"id": chosen["id"]}})
        return {"key": key, "from": before, "to": await self.status(key), "link": self.link(key)}

    async def comment(self, key: str, text: str) -> dict:
        key = issue_key(key)
        if not text.strip():
            raise JiraError("The comment is empty.")
        made = await self._request("POST", f"/rest/api/3/issue/{key}/comment", json={"body": adf.from_text(text)})
        cid = (made or {}).get("id", "")
        link = self.link(key) + (f"?focusedCommentId={cid}" if cid else "")
        return {"key": key, "comment_id": cid, "link": link}

    async def assign(self, key: str, assignee: str) -> dict:
        """Assigns the issue to `assignee`: "me", nobody ("none", "unassigned"), or someone Jira can assign it to,
        found by name or email. Raises JiraError when nobody or several people match."""
        key = issue_key(key)
        who = assignee.strip()
        if who.casefold() in NOBODY:
            account_id, name = None, ""
        elif who.casefold() in ME:
            me = await self.myself()
            account_id, name = me["accountId"], _name(me)
        else:
            user = await self._assignable(key, who)
            account_id, name = user["accountId"], _name(user)
        await self._request("PUT", f"/rest/api/3/issue/{key}/assignee", json={"accountId": account_id})
        return {"key": key, "assignee": name or "Unassigned", "link": self.link(key)}

    async def _assignable(self, key: str, who: str) -> dict:
        users = await self._request(
            "GET",
            "/rest/api/3/user/assignable/search",
            params={"issueKey": key, "query": who, "maxResults": 20},
        )
        users = [u for u in users or [] if u.get("accountId")]
        wanted = who.casefold()
        exact = [u for u in users if wanted in (_name(u).casefold(), str(u.get("emailAddress") or "").casefold())]
        if len(exact) == 1:
            return exact[0]
        if len(users) == 1:
            return users[0]
        if not users:
            raise JiraError(f"Nobody {key} can be assigned to matches {who!r}.")
        names = "; ".join(_person(u) for u in (exact or users))
        raise JiraError(f"Several people {key} can be assigned to match {who!r}: {names}. Say which one.")

    def _brief(self, issue: dict) -> dict:
        fields = issue.get("fields") or {}
        project = fields.get("project") or {}
        return {
            "key": issue.get("key", ""),
            "summary": fields.get("summary") or "",
            "status": _named(fields.get("status")),
            "priority": _named(fields.get("priority")),
            "type": _named(fields.get("issuetype")),
            "project": project.get("key") or project.get("name") or "",
            "assignee": _name(fields.get("assignee")) or "Unassigned",
            "created": fields.get("created") or "",
            "updated": fields.get("updated") or "",
            "link": self.link(issue.get("key", "")),
        }


def _transition(t: dict) -> dict:
    return {"name": t.get("name", ""), "to_status": _named(t.get("to"))}


def _described(t: dict) -> str:
    name, status = t.get("name", ""), _named(t.get("to"))
    return name if not status or status == name else f"{name} (to {status})"


def _person(user: dict) -> str:
    email = user.get("emailAddress")
    return f"{_name(user)} <{email}>" if email else _name(user)


def _error(response: httpx.Response) -> JiraError:
    detail = ""
    try:
        body = response.json()
        messages = list(body.get("errorMessages") or [])
        messages += [f"{field}: {text}" for field, text in (body.get("errors") or {}).items()]
        detail = " ".join(str(m) for m in messages)
    except (ValueError, AttributeError):
        pass
    match response.status_code:
        case 401:
            return RefusedError(
                "Jira refused the email and API token. Check them in the jira plugin's settings: the email of your"
                " Atlassian account and a token from id.atlassian.com/manage-profile/security/api-tokens."
            )
        case 403:
            return JiraError(f"Jira doesn't let your account do that. {detail}".strip())
        case 404:
            return NotFoundError(detail or "Jira found nothing there: check the issue key (and the site's address).")
        case 429:
            return JiraError("Jira is limiting requests right now; try again in a minute.")
    if response.status_code >= 500:
        return JiraError(f"Jira answered with an error ({response.status_code}); try again later.")
    return JiraError(detail or f"Jira refused the request ({response.status_code}).")

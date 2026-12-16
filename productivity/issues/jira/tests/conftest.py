"""A fake Jira Cloud site answering as the REST API v3 does, so nothing reaches a network."""

import base64
import json

import httpx
import pytest

from lo9i_jira import jira

SITE = "https://acme.atlassian.net"
EMAIL = "me@acme.com"
TOKEN = "secret-token"

ME = {"accountId": "acc-me", "displayName": "Me Myself", "emailAddress": EMAIL}
ANA = {"accountId": "acc-ana", "displayName": "Ana García", "emailAddress": "ana@acme.com"}
ANABEL = {"accountId": "acc-anabel", "displayName": "Anabel Ruiz", "emailAddress": "anabel@acme.com"}

TRANSITIONS = [
    {"id": "11", "name": "Start progress", "to": {"name": "In Progress"}},
    {"id": "21", "name": "Done", "to": {"name": "Done"}},
    {"id": "31", "name": "Back to backlog", "to": {"name": "To Do"}},
]


def issue(key: str, summary: str, status: str = "To Do", **fields) -> dict:
    return {
        "key": key,
        "fields": {
            "summary": summary,
            "status": {"name": status},
            "priority": {"name": "High"},
            "issuetype": {"name": "Bug"},
            "project": {"key": key.split("-")[0], "name": "Project"},
            "assignee": ME,
            "created": "2026-12-01T10:00:00.000+0000",
            "updated": "2026-12-14T10:00:00.000+0000",
            **fields,
        },
    }


class FakeJira:
    """Answers the calls the plugin makes; `requests` keeps each one as (method, path, params, body)."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict, object]] = []
        self.status = "To Do"
        self.assignee: str | None = "acc-me"
        self.comments: list[dict] = [
            {"author": ANA, "created": "2026-12-01T09:00:00.000+0000", "body": "plain old body"},
            {
                "author": ME,
                "created": "2026-12-02T09:00:00.000+0000",
                "body": {
                    "type": "doc",
                    "version": 1,
                    "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Looking into it"}]}],
                },
            },
        ]
        self.search_pages: list[dict] | None = None
        self.board_size = 3
        self.users = [ANA, ANABEL]
        self.token = TOKEN

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        params = dict(request.url.params)
        path = request.url.path
        self.requests.append((request.method, path, params, body))
        expected = "Basic " + base64.b64encode(f"{EMAIL}:{self.token}".encode()).decode()
        if request.headers.get("authorization") != expected:
            return httpx.Response(401, text="Unauthorized")
        route = (request.method, path)
        if route == ("GET", "/rest/api/3/myself"):
            return httpx.Response(200, json=ME)
        if route == ("POST", "/rest/api/3/search/jql"):
            if body["jql"] == "bad jql":
                return httpx.Response(400, json={"errorMessages": ["Error in the JQL Query: 'bad' is unknown."]})
            if self.search_pages:
                return httpx.Response(200, json=self.search_pages.pop(0))
            return httpx.Response(200, json={"issues": [issue("PROJ-1", "Login fails")], "isLast": True})
        if route[0] == "GET" and path.startswith("/rest/agile/1.0/board/"):
            board = path.split("/")[5]
            if board != "2542":
                return httpx.Response(404, json={"errorMessages": ["The requested board cannot be viewed."]})
            start, size = int(params["startAt"]), int(params["maxResults"])
            on_board = [issue(f"PROJ-{n}", f"board {n}") for n in range(1, self.board_size + 1)]
            return httpx.Response(200, json={"issues": on_board[start : start + size], "total": len(on_board)})
        if path.startswith("/rest/api/3/issue/"):
            parts = path.split("/")[5:]
            key = parts[0]
            if key != "PROJ-1":
                return httpx.Response(
                    404, json={"errorMessages": ["Issue does not exist or you do not have permission to see it."]}
                )
            rest = parts[1:]
            if route[0] == "GET" and not rest:
                description = {
                    "type": "doc",
                    "version": 1,
                    "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Users can't log in."}]}],
                }
                return httpx.Response(
                    200,
                    json=issue(
                        "PROJ-1",
                        "Login fails",
                        self.status,
                        description=description,
                        reporter=ANA,
                        labels=["auth"],
                        duedate="2026-12-20",
                        created="2026-11-30T08:00:00.000+0000",
                        resolution=None,
                    ),
                )
            if rest == ["comment"] and route[0] == "GET":
                newest_first = list(reversed(self.comments))
                return httpx.Response(200, json={"comments": newest_first, "total": len(self.comments)})
            if rest == ["comment"] and route[0] == "POST":
                self.comments.append({"author": ME, "created": "now", "body": body["body"]})
                return httpx.Response(201, json={"id": "10042"})
            if rest == ["transitions"] and route[0] == "GET":
                return httpx.Response(200, json={"transitions": TRANSITIONS})
            if rest == ["transitions"] and route[0] == "POST":
                chosen = next(t for t in TRANSITIONS if t["id"] == body["transition"]["id"])
                self.status = chosen["to"]["name"]
                return httpx.Response(204)
            if rest == ["assignee"] and route[0] == "PUT":
                self.assignee = body["accountId"]
                return httpx.Response(204)
        if route == ("GET", "/rest/api/3/user/assignable/search"):
            q = params["query"].casefold()
            found = [u for u in self.users if q in u["displayName"].casefold() or q in u["emailAddress"]]
            return httpx.Response(200, json=found)
        return httpx.Response(404, json={"errorMessages": [f"No route {route}"]})


@pytest.fixture
def fake() -> FakeJira:
    return FakeJira()


@pytest.fixture
def client(fake) -> jira.Jira:
    return jira.Jira(jira.Account(SITE, EMAIL, TOKEN), transport=httpx.MockTransport(fake))

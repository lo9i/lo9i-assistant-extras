"""A fake GitHub REST API answering as api.github.com does, and a fake gh, so nothing reaches a network or runs gh."""

import json

import httpx
import pytest

from lo9i_github import auth, github
from lo9i_github.auth import GH, TOKEN, Credentials

GOOD_TOKEN = "ghp_good"
GH_TOKEN = "gho_from_gh"
ME = {"login": "me-dev", "id": 1}
REPO = "acme/app"


def item(number: int, title: str, *, pr: bool = False, merged: bool = False, state: str = "open", **extra) -> dict:
    found = {
        "number": number,
        "title": title,
        "state": state,
        "user": {"login": "ana"},
        "assignees": [ME],
        "labels": [{"name": "bug"}],
        "comments": 0,
        "updated_at": "2026-12-14T10:00:00Z",
        "created_at": "2026-12-01T10:00:00Z",
        "repository_url": f"https://api.github.com/repos/{REPO}",
        "html_url": f"https://github.com/{REPO}/{'pull' if pr else 'issues'}/{number}",
        "body": f"Body of {number}",
        **extra,
    }
    if pr:
        found["pull_request"] = {"merged_at": "2026-12-10T00:00:00Z" if merged else None}
        found["draft"] = False
    return found


class FakeGitHub:
    """Answers the calls the plugin makes; `requests` keeps each one as (method, path, params, body). Issue 1 is an
    issue with 7 comments, 2 a pull request, 3 a merged pull request."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict, object]] = []
        self.tokens = {GOOD_TOKEN, GH_TOKEN}
        self.items = {
            1: item(1, "Login fails", comments=7),
            2: item(2, "Fix login", pr=True, comments=1),
            3: item(3, "Old work", pr=True, merged=True, state="closed"),
        }
        self.comments = [
            {"user": {"login": f"user{i}"}, "created_at": f"2026-12-0{i}T00:00:00Z", "body": f"comment {i}"}
            for i in range(1, 8)
        ]
        self.assignable = {"me-dev", "ana", "bob"}
        self.search_items = [item(1, "Login fails"), item(2, "Fix login", pr=True)]
        self.reviews = [
            {"user": {"login": "ana"}, "state": "CHANGES_REQUESTED"},
            {"user": {"login": "bob"}, "state": "COMMENTED"},
            {"user": {"login": "ana"}, "state": "APPROVED"},
            {"user": {"login": "cy"}, "state": "APPROVED"},
            {"user": {"login": "cy"}, "state": "DISMISSED"},
        ]
        self.check_runs = [
            {"name": "build", "status": "completed", "conclusion": "success"},
            {"name": "lint", "status": "completed", "conclusion": "failure"},
            {"name": "e2e", "status": "in_progress", "conclusion": None},
            {"name": "docs", "status": "completed", "conclusion": "skipped"},
        ]
        self.statuses = [{"context": "ci/legacy", "state": "success"}]
        self.checks_status = 200
        # What GraphQL answers: the open pull requests, then the checks of those failing, by their rollup's id.
        self.open_prs: list[dict] = []
        self.rollups: dict[str, list[dict]] = {}
        self.graphql_errors: list[dict] = []
        # What GraphQL says of `mergeable` each time it's asked again, by the pull request's id.
        self.mergeables: list[dict[str, str]] = []
        self.feedback: dict | None = None
        self.mergeable: bool | None = True

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        params = dict(request.url.params)
        path = request.url.path
        self.requests.append((request.method, path, params, body))
        if request.headers.get("authorization", "").removeprefix("Bearer ") not in self.tokens:
            return httpx.Response(401, json={"message": "Bad credentials"})
        route = (request.method, path)
        if route == ("GET", "/user"):
            return httpx.Response(200, json=ME)
        if route == ("POST", "/graphql"):
            if "pullRequest(" in body["query"]:
                data = {"repository": {"pullRequest": self.feedback}}
            elif "search(" in body["query"]:
                data = {"search": {"nodes": self.open_prs}} if self.open_prs is not None else None
            elif "mergeable" in body["query"]:
                said = self.mergeables.pop(0)
                data = {"nodes": [{"id": i, "mergeable": said[i]} for i in body["variables"]["ids"]]}
            else:
                ids = body["variables"]["ids"]
                data = {"nodes": [{"id": i, "contexts": {"nodes": self.rollups[i]}} for i in ids if i in self.rollups]}
            return httpx.Response(200, json={"data": data, "errors": self.graphql_errors})
        if route == ("GET", "/search/issues"):
            if "bad:" in params["q"]:
                return httpx.Response(422, json={"message": "Validation Failed", "errors": [{"message": "bad: no"}]})
            return httpx.Response(200, json={"total_count": len(self.search_items), "items": self.search_items})
        prefix = f"/repos/{REPO}/"
        if not path.startswith(prefix):
            return httpx.Response(404, json={"message": "Not Found"})
        parts = path.removeprefix(prefix).split("/")
        if parts[0] == "assignees":
            return httpx.Response(204 if parts[1] in self.assignable else 404)
        if parts[0] == "commits":
            if self.checks_status != 200:
                return httpx.Response(self.checks_status, json={"message": "Resource not accessible by token"})
            if parts[2] == "check-runs":
                return httpx.Response(200, json={"total_count": 4, "check_runs": self.check_runs})
            return httpx.Response(200, json={"state": "success", "statuses": self.statuses})
        number = int(parts[1])
        found = self.items.get(number)
        if found is None or (parts[0] == "pulls" and "pull_request" not in found):
            return httpx.Response(404, json={"message": "Not Found"})
        rest = parts[2:]
        if parts[0] == "issues" and not rest and request.method == "GET":
            return httpx.Response(200, json=found)
        if parts[0] == "issues" and not rest and request.method == "PATCH":
            found["state"] = body["state"]
            found["state_reason"] = body.get("state_reason")
            return httpx.Response(200, json=found)
        if parts[0] == "issues" and rest == ["comments"] and request.method == "GET":
            per, page = int(params["per_page"]), int(params["page"])
            return httpx.Response(200, json=self.comments[(page - 1) * per : page * per])
        if parts[0] == "issues" and rest == ["comments"] and request.method == "POST":
            return httpx.Response(201, json={"id": 99, "html_url": found["html_url"] + "#issuecomment-99"})
        if parts[0] == "issues" and rest == ["assignees"]:
            logins = [a["login"] for a in found["assignees"]]
            if request.method == "POST":
                logins += [x for x in body["assignees"] if x not in logins]
            else:
                logins = [x for x in logins if x not in body["assignees"]]
            found["assignees"] = [{"login": x} for x in logins]
            return httpx.Response(201 if request.method == "POST" else 200, json=found)
        if parts[0] == "pulls" and not rest and request.method == "GET":
            merged = bool(found["pull_request"]["merged_at"])
            return httpx.Response(
                200,
                json={
                    "state": found["state"],
                    "draft": False,
                    "merged": merged,
                    "merged_at": found["pull_request"]["merged_at"],
                    "mergeable": self.mergeable,
                    "mergeable_state": "unstable",
                    "head": {"ref": "fix-login", "label": "ana:fix-login", "sha": "abc123"},
                    "base": {"ref": "main"},
                    "commits": 2,
                    "changed_files": 3,
                    "additions": 40,
                    "deletions": 5,
                    "requested_reviewers": [{"login": "dee"}],
                    "requested_teams": [{"slug": "core"}],
                },
            )
        if parts[0] == "pulls" and rest == ["reviews"]:
            return httpx.Response(200, json=self.reviews)
        if parts[0] == "pulls" and not rest and request.method == "PATCH":
            found["state"] = body["state"]
            return httpx.Response(200, json=found)
        return httpx.Response(404, json={"message": f"No route {route}"})


class FakeGh:
    """Stands in for auth.find_gh and auth.run_gh: `installed`, `logged_in`; `calls` keeps the args it was run with."""

    def __init__(self) -> None:
        self.installed = True
        self.logged_in = True
        self.calls: list[tuple[str, ...]] = []

    def find(self) -> str | None:
        return "/opt/homebrew/bin/gh" if self.installed else None

    async def run(self, gh: str, *args: str) -> tuple[int, str, str]:
        self.calls.append(args)
        if self.logged_in:
            return 0, GH_TOKEN + "\n", ""
        return 1, "", "no oauth token found for github.com\n"


@pytest.fixture
def fake() -> FakeGitHub:
    return FakeGitHub()


@pytest.fixture
def gh(monkeypatch) -> FakeGh:
    fake_gh = FakeGh()
    monkeypatch.setattr(auth, "find_gh", fake_gh.find)
    monkeypatch.setattr(auth, "run_gh", fake_gh.run)
    monkeypatch.delenv(auth.TOKEN_VARIABLE, raising=False)
    return fake_gh


@pytest.fixture
def client(fake) -> github.GitHub:
    return github.GitHub(Credentials(GOOD_TOKEN, TOKEN), transport=httpx.MockTransport(fake))


@pytest.fixture
def gh_client(fake) -> github.GitHub:
    return github.GitHub(Credentials(GH_TOKEN, GH), transport=httpx.MockTransport(fake))

"""A project's tickets through lo9i (tickets.py): each call goes to lo9i's /plugins/projects/calls with the plugin's
token, and what the trackers' plugins answer becomes the table's rows."""

import json

import httpx
import pytest

from lo9i_projects import tickets

ENV = {"LO9I_URL": "http://lo9i", "LO9I_PLUGIN": "projects", "LO9I_PLUGIN_TOKEN": "projects.abc"}
PROJECT = {"github_repo": "me/app", "jira_project": "APP"}


@pytest.fixture
def lo9i(monkeypatch):
    """lo9i's answers by tool, and the calls it got."""
    calls: list[dict] = []
    answers: dict[str, httpx.Response] = {}

    def post(url, json, headers, timeout):
        calls.append({"url": url, "body": json, "headers": headers})
        return answers[json["tool"]]

    monkeypatch.setattr(tickets.httpx, "post", post)
    return calls, answers


def _answer(structured=None, text="", is_error=False, status=200):
    body = {"is_error": is_error, "text": text, "structured": structured}
    return httpx.Response(status, json=body if status == 200 else {"detail": text})


def test_github_lists_the_repos_open_issues_through_lo9i(lo9i):
    calls, answers = lo9i
    issue = {"ref": "me/app#12", "title": "Crash", "labels": ["bug"], "assignees": ["ana"],
             "updated": "2026-12-01T10:00:00Z", "link": "https://github.com/me/app/issues/12"}  # fmt: skip
    answers["search"] = _answer({"result": [issue]})
    found = tickets.open_tickets(PROJECT, "github", env=ENV)
    assert found == [tickets.Ticket("github", "#12", "me/app#12", "Crash", ["bug"], "ana", "2026-12-01T10:00:00Z",
                                    "https://github.com/me/app/issues/12")]  # fmt: skip
    assert calls[0]["url"] == "http://lo9i/plugins/projects/calls"
    assert calls[0]["headers"] == {"Authorization": "Bearer projects.abc", "X-Lo9i-Client": "projects"}
    assert calls[0]["body"]["plugin"] == "github"
    assert calls[0]["body"]["arguments"]["query"] == "is:issue is:open repo:me/app sort:created-asc"
    # The user's own: assigned to whoever the github plugin is signed in as.
    tickets.open_tickets(PROJECT, "github", mine=True, env=ENV)
    assert calls[1]["body"]["arguments"]["query"] == "is:issue is:open repo:me/app assignee:@me sort:created-asc"
    # A search: its words go to GitHub, each quoted (quotes dropped), so none can change the repo or the state.
    tickets.open_tickets(PROJECT, "github", mine=True, text=' login  "crash" repo:other/x is:closed ', env=ENV)
    query = 'is:issue is:open repo:me/app assignee:@me "login" "crash" "repo:other/x" "is:closed" sort:created-asc'
    assert calls[2]["body"]["arguments"]["query"] == query


def test_jira_lists_the_projects_unresolved_issues_from_its_text(lo9i):
    calls, answers = lo9i
    issue = {"key": "APP-7", "summary": "Login", "status": "To Do", "assignee": "Unassigned", "updated": "", "link": ""}
    answers["search_issues"] = _answer(text=json.dumps([issue]))
    [found] = tickets.open_tickets(PROJECT, "jira", env=ENV)
    assert (found.key, found.title, found.status, found.assignee) == ("APP-7", "Login", ["To Do"], "")
    assert calls[0]["body"]["arguments"]["jql"].startswith('project = "APP" AND resolution = Unresolved')
    assert "currentUser()" not in calls[0]["body"]["arguments"]["jql"]
    # The user's own: assigned to whoever the jira plugin is signed in as.
    tickets.open_tickets(PROJECT, "jira", mine=True, env=ENV)
    jql = 'project = "APP" AND resolution = Unresolved AND assignee = currentUser() ORDER BY created ASC'
    assert calls[1]["body"]["arguments"]["jql"] == jql
    # A search: Jira's text ~, its quotes and backslashes escaped.
    tickets.open_tickets(PROJECT, "jira", text='say "hi" \\ bye', env=ENV)
    jql = 'project = "APP" AND resolution = Unresolved AND text ~ "say \\"hi\\" \\\\ bye" ORDER BY created ASC'
    assert calls[2]["body"]["arguments"]["jql"] == jql


def test_a_tickets_text_is_its_body_or_description(lo9i):
    _, answers = lo9i
    answers["get_issue"] = _answer({"result": {"body": "Steps"}})
    assert tickets.ticket_text("github", "me/app#12", ENV) == "Steps"
    answers["get_issue"] = _answer({"description": "Desc"})
    assert tickets.ticket_text("jira", "APP-7", ENV) == "Desc"


def test_what_goes_wrong_says_why(lo9i):
    _, answers = lo9i
    with pytest.raises(tickets.TicketsError) as missing:
        tickets.open_tickets(PROJECT, "github", env={})
    assert missing.value.kind == "missing"
    answers["search"] = _answer(text="jira isn't installed, or is off.", status=503)
    with pytest.raises(tickets.TicketsError) as off:
        tickets.open_tickets(PROJECT, "github", env=ENV)
    assert off.value.kind == "unavailable"
    answers["search"] = _answer(text="Bad credentials", is_error=True)
    with pytest.raises(tickets.TicketsError, match="Bad credentials"):
        tickets.open_tickets(PROJECT, "github", env=ENV)


def test_a_ticket_belongs_to_the_projects_repo_or_jira_project():
    assert tickets.trackers(PROJECT) == ["github", "jira"] and tickets.trackers({"jira_project": "APP"}) == ["jira"]
    assert tickets.belongs(PROJECT, "github", "Me/App#12") and tickets.belongs(PROJECT, "jira", "app-7")
    assert not tickets.belongs(PROJECT, "github", "me/other#12")
    assert not tickets.belongs(PROJECT, "jira", "OTHER-7")
    assert not tickets.belongs({"github_repo": "me/app"}, "jira", "APP-7")


def test_github_lists_the_repos_open_pull_requests_through_lo9i(lo9i):
    calls, answers = lo9i
    pr = {"ref": "me/app#31", "title": "Fix login", "type": "pr", "author": "ana", "draft": True,
          "updated": "2026-12-01T10:00:00Z", "link": "https://github.com/me/app/pull/31"}  # fmt: skip
    answers["search"] = _answer({"result": [pr]})
    found = tickets.open_prs(PROJECT, env=ENV)
    assert found == [tickets.PullRequest("#31", "Fix login", "ana", True, "2026-12-01T10:00:00Z",
                                         "https://github.com/me/app/pull/31")]  # fmt: skip
    assert calls[0]["body"]["plugin"] == "github" and calls[0]["body"]["tool"] == "search"
    assert calls[0]["body"]["arguments"]["query"] == "is:pr is:open repo:me/app sort:updated-desc"
    # The user's own: those opened by whoever the github plugin is signed in as.
    tickets.open_prs(PROJECT, mine=True, env=ENV)
    assert calls[1]["body"]["arguments"]["query"] == "is:pr is:open repo:me/app author:@me sort:updated-desc"

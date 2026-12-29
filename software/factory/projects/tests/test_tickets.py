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
                                    "https://github.com/me/app/issues/12", "Open")]  # fmt: skip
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
    assert calls[0]["body"]["arguments"]["jql"].startswith('project = "APP" AND statusCategory != Done')
    assert found.state == "To Do"
    assert "currentUser()" not in calls[0]["body"]["arguments"]["jql"]
    # The user's own: assigned to whoever the jira plugin is signed in as.
    tickets.open_tickets(PROJECT, "jira", mine=True, env=ENV)
    jql = 'project = "APP" AND statusCategory != Done AND assignee = currentUser() ORDER BY created ASC'
    assert calls[1]["body"]["arguments"]["jql"] == jql
    # A search: Jira's text ~, its quotes and backslashes escaped.
    tickets.open_tickets(PROJECT, "jira", text='say "hi" \\ bye', env=ENV)
    jql = 'project = "APP" AND statusCategory != Done AND text ~ "say \\"hi\\" \\\\ bye" ORDER BY created ASC'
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
          "updated": "2026-12-01T10:00:00Z", "link": "https://github.com/me/app/pull/31",
          "review": "approved", "checks": "failing", "failed_checks": ["lint"], "base": "major-1",
          "default_branch": "main", "branch": "fix-login", "conflicts": True}  # fmt: skip
    answers["open_prs"] = _answer({"result": [pr]})
    found = tickets.open_prs(PROJECT, env=ENV)
    assert found == [tickets.PullRequest("#31", "Fix login", "ana", True, "2026-12-01T10:00:00Z",
                                         "https://github.com/me/app/pull/31", "approved", "failing",
                                         ("lint",), "me/app#31", 0, "major-1", "main", "fix-login", True)]  # fmt: skip
    assert calls[0]["body"]["plugin"] == "github" and calls[0]["body"]["tool"] == "open_prs"
    assert found[0].hotfix
    # The project's own main branch goes over the repository's default one.
    assert not tickets.open_prs(PROJECT | {"main_branch": "major-1"}, env=ENV)[0].hotfix
    calls.pop()
    assert calls[0]["body"]["arguments"] == {"repo": "me/app", "mine": False, "limit": tickets.LIMIT}
    # The user's own: those opened by whoever the github plugin is signed in as.
    tickets.open_prs(PROJECT, mine=True, env=ENV)
    assert calls[1]["body"]["arguments"]["mine"] is True


def test_the_status_filter_goes_to_jiras_jql_and_github_has_only_open(lo9i):
    calls, answers = lo9i
    answers["search_issues"] = _answer({"result": []})
    answers["search"] = _answer({"result": []})
    tickets.open_tickets(PROJECT, "jira", status=tickets.WITH_DONE, env=ENV)
    assert calls[-1]["body"]["arguments"]["jql"] == 'project = "APP" ORDER BY created ASC'
    tickets.open_tickets(PROJECT, "jira", status='In "Review"', env=ENV)
    assert (
        calls[-1]["body"]["arguments"]["jql"] == 'project = "APP" AND status = "In \\"Review\\"" ORDER BY created ASC'
    )
    # GitHub's are all Open: another status asks it nothing; Done too still lists only open ones.
    count = len(calls)
    assert tickets.open_tickets(PROJECT, "github", status="In Review", env=ENV) == [] and len(calls) == count
    tickets.open_tickets(PROJECT, "github", status="open", env=ENV)
    tickets.open_tickets(PROJECT, "github", status=tickets.WITH_DONE, env=ENV)
    assert [c["body"]["arguments"]["query"] for c in calls[-2:]] == [
        "is:issue is:open repo:me/app sort:created-asc"
    ] * 2


def test_both_trackers_together_the_oldest_first_and_one_failing_leaves_the_other(lo9i):
    calls, answers = lo9i
    issues = [{"ref": f"me/app#{n}", "title": "t", "created": f"2026-11-0{n}T10:00:00Z"} for n in (2, 4)]
    jira = [{"key": f"APP-{n}", "summary": "t", "status": "To Do", "created": f"2026-11-0{n}T09:00:00.000-0300"}
            for n in (1, 3)]  # fmt: skip
    answers["search"] = _answer({"result": issues})
    answers["search_issues"] = _answer({"result": jira})
    found = tickets.all_tickets(PROJECT, mine=True, text="x", status="", env=ENV)
    assert [x.ref for x in found.tickets] == ["APP-1", "me/app#2", "APP-3", "me/app#4"] and not found.failed
    assert {c["body"]["tool"] for c in calls} == {"search", "search_issues"}
    assert tickets.statuses(found.tickets) == ["Open", "To Do"]
    assert tickets.statuses(found.tickets, "Blocked") == ["Blocked", "Open", "To Do"]
    # At most LIMIT of them all.
    many = [{"ref": f"me/app#{n}", "title": "t", "created": f"2026-10-01T10:{n:02d}:00Z"} for n in range(50)]
    answers["search"] = _answer({"result": many})
    found = tickets.all_tickets(PROJECT, env=ENV)
    assert len(found.tickets) == tickets.LIMIT and found.tickets[0].ref == "me/app#0"
    # A tracker that can't be read is said, the other still listed.
    answers["search"] = _answer(text="Issues are disabled for this repo", is_error=True)
    found = tickets.all_tickets(PROJECT, env=ENV)
    assert [x.ref for x in found.tickets] == ["APP-1", "APP-3"] and str(found.failed["github"]).startswith("Issues")
    # A tracker's plugin that doesn't say when they were opened: each tracker's own order, GitHub's first.
    answers["search"] = _answer({"result": [{"ref": "me/app#9", "title": "t"}]})
    assert [x.ref for x in tickets.all_tickets(PROJECT, env=ENV).tickets] == ["me/app#9", "APP-1", "APP-3"]


def test_a_projects_board_lists_its_jira_tickets_narrowed_the_same_way(lo9i):
    calls, answers = lo9i
    answers["board_issues"] = _answer({"result": [{"key": "WEB-3", "summary": "t", "status": "Ready"}]})
    boarded = PROJECT | {"jira_board": "2542"}
    [found] = tickets.open_tickets(boarded, "jira", mine=True, text="login", env=ENV)
    assert found.ref == "WEB-3" and found.state == "Ready"
    jql = 'statusCategory != Done AND assignee = currentUser() AND text ~ "login" ORDER BY created ASC'
    assert calls[-1]["body"]["tool"] == "board_issues"
    assert calls[-1]["body"]["arguments"] == {"board": 2542, "jql": jql, "limit": tickets.LIMIT}
    tickets.open_tickets(boarded, "jira", status=tickets.WITH_DONE, env=ENV)
    assert calls[-1]["body"]["arguments"]["jql"] == "ORDER BY created ASC"
    # A board may show other projects' tickets: they're the project's to work on.
    assert tickets.belongs(boarded, "jira", "WEB-3") and not tickets.belongs(PROJECT, "jira", "WEB-3")
    assert not tickets.belongs(boarded, "jira", "WEB 3") and tickets.belongs(PROJECT, "jira", "APP-3")


def test_a_pull_requests_feedback_as_the_briefs_text(lo9i):
    calls, answers = lo9i
    found = {
        "branch": "fix-login",
        "base": "main",
        "changes_requested_by": ["rabbit"],
        "failed_checks": [{"name": "lint", "link": "https://ci/1"}, {"name": "legacy", "link": ""}],
        "review_comments": [
            {"path": "app.py", "line": 42, "outdated": False, "comments": [{"author": "rabbit", "body": "Defer it."}]},
            {"path": "old.py", "line": None, "outdated": True, "comments": [{"author": "ana", "body": "Why?"}]},
        ],
        "comments": [{"author": "ana", "body": "Add a test"}],
    }
    answers["pr_feedback"] = _answer(found)
    assert tickets.pr_feedback("me/app#31", ENV) == (
        "Branch: fix-login (into main)\n\nChanges requested by: rabbit\n\n"
        "Failing checks:\n- lint https://ci/1\n- legacy\n\n"
        "Review comment on app.py:42:\nrabbit: Defer it.\n\n"
        "Review comment on old.py (the code changed since):\nana: Why?\n\n"
        "Comment by ana:\nAdd a test"
    )
    assert calls[0]["body"]["arguments"] == {"ref": "me/app#31"}
    answers["pr_feedback"] = _answer({"branch": "fix-login", "base": "main", "conflicts": True})
    assert tickets.pr_feedback("me/app#31", ENV) == (
        "Branch: fix-login (into main)\n\nConflicts: it has merge conflicts with main, so it can't be merged"
    )

import json

import httpx
import pytest
from conftest import GH_TOKEN, GOOD_TOKEN, REPO
from mcp import Client

from lo9i_github import github, mcp_server

WRITES = {"close", "reopen", "add_comment", "assign"}
READS = {
    "my_issues",
    "my_prs",
    "open_prs",
    "pr_feedback",
    "review_requests",
    "get_issue",
    "get_pr",
    "search",
    "check_account",
}


@pytest.fixture(autouse=True)
def account(monkeypatch, fake, gh):
    monkeypatch.setenv("GITHUB_TOKEN", GOOD_TOKEN)
    real = github.GitHub

    def with_fake(credentials, transport=None):
        return real(credentials, transport=httpx.MockTransport(fake))

    monkeypatch.setattr(mcp_server, "GitHub", with_fake)


async def _call(tool, /, **args):
    async with Client(mcp_server.mcp) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        result = await client.call_tool(tool, args)
    return tools, result


def _json(result):
    return json.loads(result.content[0].text)


async def test_reads_are_read_only_and_writes_ask():
    tools, _ = await _call("check_account")
    assert set(tools) == READS | WRITES
    assert all(tools[name].annotations.read_only_hint for name in READS)
    assert not any(tools[name].annotations.read_only_hint for name in WRITES)


async def test_the_lists_build_their_queries(fake):
    _, result = await _call("my_issues", repo="https://github.com/acme/app", limit=5)
    assert not result.is_error and f"{REPO}#1" in result.content[0].text
    assert fake.requests[-1][2]["q"] == "is:issue assignee:@me is:open repo:acme/app"
    assert fake.requests[-1][2]["per_page"] == "5" and fake.requests[-1][2]["sort"] == "updated"
    await _call("my_prs", state="all")
    assert fake.requests[-1][2]["q"] == "is:pr author:@me"
    await _call("review_requests")
    assert fake.requests[-1][2]["q"] == "is:pr review-requested:@me archived:false is:open"
    await _call("search", query=" is:issue label:bug ")
    assert fake.requests[-1][2]["q"] == "is:issue label:bug" and "sort" not in fake.requests[-1][2]


async def test_open_prs_of_a_repository(fake):
    _, result = await _call("open_prs", repo=REPO, mine=True)
    assert not result.is_error
    assert fake.requests[-1][3]["variables"]["search"].startswith(f"is:pr is:open repo:{REPO} author:@me")
    _, result = await _call("open_prs", repo="acme/app is:closed")
    assert result.is_error and "isn't a repository" in result.content[0].text


async def test_bad_filters_are_refused_before_asking_github(fake):
    _, result = await _call("my_issues", state="merged")
    assert result.is_error and "open, closed or all" in result.content[0].text
    _, result = await _call("my_prs", repo="not a repo")
    assert result.is_error and "isn't a repository" in result.content[0].text
    _, result = await _call("search", query=" ")
    assert result.is_error and "empty" in result.content[0].text
    assert fake.requests == []


async def test_get_issue_and_get_pr(fake):
    _, result = await _call("get_issue", ref=f"{REPO}#1")
    assert _json(result)["recent_comments"][-1]["body"] == "comment 7"
    _, result = await _call("get_pr", ref=f"{REPO}#2")
    assert _json(result)["checks"]["state"] == "failing"
    _, result = await _call("get_issue", ref=f"{REPO}#404")
    assert result.is_error and "found nothing" in result.content[0].text


async def test_the_writes(fake):
    _, result = await _call("close", ref=f"{REPO}#1", reason="not_planned")
    assert _json(result)["state"] == "closed" and fake.items[1]["state_reason"] == "not_planned"
    _, result = await _call("reopen", ref=f"{REPO}#1")
    assert _json(result)["state"] == "open"
    _, result = await _call("add_comment", ref=f"{REPO}#1", text="On it")
    assert _json(result)["comment_id"] == 99
    _, result = await _call("assign", ref=f"{REPO}#1", add=["ana"], remove=["me"])
    assert _json(result)["assignees"] == ["ana"]


async def test_without_a_token_it_uses_gh(monkeypatch, fake, gh):
    monkeypatch.setenv("GITHUB_TOKEN", "")
    _, result = await _call("my_prs")
    assert not result.is_error
    request = next(r for r in fake.requests if r[1] == "/search/issues")
    assert request and gh.calls
    _, result = await _call("check_account")
    assert result.content[0].text == "Signed in to GitHub as me-dev, through the GitHub CLI's login."
    assert GH_TOKEN not in result.content[0].text


async def test_with_neither_the_tools_and_the_check_say_how_to_set_it_up(monkeypatch, gh):
    monkeypatch.setenv("GITHUB_TOKEN", "")
    gh.installed = False
    _, result = await _call("my_issues")
    assert result.is_error and "gh auth login" in result.content[0].text
    _, result = await _call("check_account")
    assert result.is_error and "isn't installed" in result.content[0].text


async def test_the_check_takes_a_good_token_and_refuses_a_wrong_one(fake):
    _, result = await _call("check_account")
    assert result.content[0].text == "Signed in to GitHub as me-dev, with the token."
    fake.tokens = set()
    _, result = await _call("check_account")
    assert result.is_error and "refused the token" in result.content[0].text


async def test_the_check_lets_an_outage_through(monkeypatch):
    transport = httpx.MockTransport(lambda request: httpx.Response(503, text="down"))
    monkeypatch.setattr(mcp_server, "GitHub", lambda credentials: github.GitHub(credentials, transport=transport))
    _, result = await _call("check_account")
    assert not result.is_error and "saved anyway" in result.content[0].text

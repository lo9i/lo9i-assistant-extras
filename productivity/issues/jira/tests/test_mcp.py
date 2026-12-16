import json

import httpx
import pytest
from conftest import EMAIL, SITE, TOKEN
from mcp import Client

from lo9i_jira import jira, mcp_server

WRITES = {"transition_issue", "add_comment", "assign_issue"}
READS = {"my_issues", "search_issues", "board_issues", "get_issue", "check_account"}


@pytest.fixture(autouse=True)
def account(monkeypatch, fake):
    monkeypatch.setenv("JIRA_SITE", "acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", EMAIL)
    monkeypatch.setenv("JIRA_API_TOKEN", TOKEN)
    real = jira.Jira

    def with_fake(account, transport=None):
        return real(account, transport=httpx.MockTransport(fake))

    monkeypatch.setattr(mcp_server, "Jira", with_fake)


async def _call(tool, /, **args):
    async with Client(mcp_server.mcp) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        result = await client.call_tool(tool, args)
    return tools, result


def _json(result):
    return json.loads(result.content[0].text)


async def test_reads_are_read_only_and_writes_ask(fake):
    tools, _ = await _call("check_account")
    assert set(tools) == READS | WRITES
    assert all(tools[name].annotations.read_only_hint for name in READS)
    assert not any(tools[name].annotations.read_only_hint for name in WRITES)


async def test_my_issues_builds_its_jql(fake):
    _, result = await _call("my_issues", project='Big "P"', status="In Progress", limit=5)
    assert not result.is_error
    assert "PROJ-1" in result.content[0].text
    body = fake.requests[0][3]
    assert body["jql"] == (
        'assignee = currentUser() AND resolution = Unresolved AND project = "Big \\"P\\"" '
        'AND status = "In Progress" ORDER BY updated DESC'
    )
    assert body["maxResults"] == 5
    await _call("my_issues", include_resolved=True)
    assert fake.requests[-1][3]["jql"] == "assignee = currentUser() ORDER BY updated DESC"


async def test_get_issue_and_its_errors(fake):
    _, result = await _call("get_issue", key="PROJ-1")
    assert _json(result)["description"] == "Users can't log in."
    _, result = await _call("get_issue", key="PROJ-404")
    assert result.is_error and "does not exist" in result.content[0].text


async def test_the_writes_change_the_issue(fake):
    _, result = await _call("transition_issue", key="PROJ-1", to="Done")
    assert _json(result)["to"] == "Done"
    _, result = await _call("transition_issue", key="PROJ-1", to="Nowhere")
    assert result.is_error and "It can take: Start progress" in result.content[0].text
    _, result = await _call("add_comment", key="PROJ-1", text="On it")
    assert _json(result)["comment_id"] == "10042"
    _, result = await _call("assign_issue", key="PROJ-1", assignee="unassigned")
    assert _json(result)["assignee"] == "Unassigned" and fake.assignee is None


async def test_without_an_account_it_says_where_to_enter_it(monkeypatch):
    monkeypatch.setenv("JIRA_API_TOKEN", "")
    _, result = await _call("my_issues")
    assert result.is_error and "plugin's settings" in result.content[0].text


async def test_the_check_takes_a_good_token_and_refuses_a_wrong_one_or_site(monkeypatch, fake):
    _, result = await _call("check_account")
    assert not result.is_error and f"Signed in to {SITE} as Me Myself" in result.content[0].text
    fake.token = "other"
    _, result = await _call("check_account")
    assert result.is_error and "refused the email and API token" in result.content[0].text


async def test_the_check_refuses_a_site_that_isnt_jira_and_lets_an_outage_through(monkeypatch):
    def answering(status, text):
        transport = httpx.MockTransport(lambda request: httpx.Response(status, text=text))
        return lambda account: jira.Jira(account, transport=transport)

    monkeypatch.setattr(mcp_server, "Jira", answering(200, "<html>not jira</html>"))
    _, result = await _call("check_account")
    assert result.is_error and "no Jira Cloud site" in result.content[0].text
    monkeypatch.setattr(mcp_server, "Jira", answering(503, "down"))
    _, result = await _call("check_account")
    assert not result.is_error and "saved anyway" in result.content[0].text

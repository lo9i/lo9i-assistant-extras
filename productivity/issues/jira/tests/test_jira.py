import pytest
from conftest import SITE, issue

from lo9i_jira import jira
from lo9i_jira.jira import JiraError, RefusedError


def test_the_site_address_is_normalized():
    assert jira.site_url("acme.atlassian.net") == SITE
    assert jira.site_url("https://acme.atlassian.net/jira/software/projects/PROJ/boards/1 ") == SITE
    assert jira.site_url("http://acme.atlassian.net/") == SITE
    with pytest.raises(JiraError):
        jira.site_url("not a url")


def test_jql_values_are_quoted():
    assert jira.jql_value('My "big" project\\x') == '"My \\"big\\" project\\\\x"'


async def test_search_returns_brief_issues_with_links(client, fake):
    found = await client.search("assignee = currentUser()", limit=5)
    assert found == [
        {
            "key": "PROJ-1",
            "summary": "Login fails",
            "status": "To Do",
            "priority": "High",
            "type": "Bug",
            "project": "PROJ",
            "assignee": "Me Myself",
            "created": "2026-12-01T10:00:00.000+0000",
            "updated": "2026-12-14T10:00:00.000+0000",
            "link": f"{SITE}/browse/PROJ-1",
        }
    ]
    method, path, _, body = fake.requests[0]
    assert (method, path) == ("POST", "/rest/api/3/search/jql")
    assert body["jql"] == "assignee = currentUser()" and body["maxResults"] == 5 and "summary" in body["fields"]


async def test_search_follows_pages_up_to_the_limit(client, fake):
    fake.search_pages = [
        {"issues": [issue("PROJ-1", "a"), issue("PROJ-2", "b")], "nextPageToken": "t2", "isLast": False},
        {"issues": [issue("PROJ-3", "c"), issue("PROJ-4", "d")], "nextPageToken": "t3", "isLast": False},
    ]
    found = await client.search("x", limit=3)
    assert [i["key"] for i in found] == ["PROJ-1", "PROJ-2", "PROJ-3"]
    assert fake.requests[1][3]["nextPageToken"] == "t2"
    assert fake.requests[1][3]["maxResults"] == 1


async def test_jiras_own_error_reaches_the_user(client):
    with pytest.raises(JiraError, match="Error in the JQL Query"):
        await client.search("bad jql")


async def test_a_wrong_token_is_refused_with_where_to_fix_it(client, fake):
    fake.token = "another"
    with pytest.raises(RefusedError, match=r"id\.atlassian\.com"):
        await client.myself()


async def test_an_issue_with_its_description_comments_and_transitions(client):
    found = await client.issue("proj-1")
    assert found["key"] == "PROJ-1"
    assert found["description"] == "Users can't log in."
    assert found["reporter"] == "Ana García"
    assert found["labels"] == ["auth"] and found["due"] == "2026-12-20"
    assert found["recent_comments"] == [
        {"author": "Ana García", "created": "2026-12-01T09:00:00.000+0000", "body": "plain old body"},
        {"author": "Me Myself", "created": "2026-12-02T09:00:00.000+0000", "body": "Looking into it"},
    ]
    assert found["transitions"][0] == {"name": "Start progress", "to_status": "In Progress"}


async def test_a_missing_issue_and_a_key_that_isnt_one(client):
    with pytest.raises(JiraError, match="does not exist"):
        await client.issue("PROJ-9")
    with pytest.raises(JiraError, match="isn't an issue key"):
        await client.issue("hello")


async def test_transition_by_target_status_or_transition_name(client, fake):
    moved = await client.transition("PROJ-1", "in progress")
    assert moved == {"key": "PROJ-1", "from": "To Do", "to": "In Progress", "link": f"{SITE}/browse/PROJ-1"}
    assert ("POST", "/rest/api/3/issue/PROJ-1/transitions", {}, {"transition": {"id": "11"}}) in fake.requests
    moved = await client.transition("PROJ-1", "Back to backlog")
    assert moved["to"] == "To Do"


async def test_an_unknown_transition_lists_the_valid_ones(client, fake):
    with pytest.raises(JiraError) as e:
        await client.transition("PROJ-1", "Shipped")
    assert "Start progress (to In Progress); Done; Back to backlog (to To Do)" in str(e.value)
    assert not [r for r in fake.requests if r[0] == "POST"]


async def test_a_comment_is_sent_as_adf(client, fake):
    made = await client.comment("PROJ-1", "Fixed.\n\nPlease retest.")
    assert made == {"key": "PROJ-1", "comment_id": "10042", "link": f"{SITE}/browse/PROJ-1?focusedCommentId=10042"}
    body = fake.requests[-1][3]["body"]
    assert body["type"] == "doc" and len(body["content"]) == 2
    with pytest.raises(JiraError, match="empty"):
        await client.comment("PROJ-1", "  ")


async def test_assign_to_me_to_nobody_and_to_someone_found(client, fake):
    fake.assignee = None
    assert (await client.assign("PROJ-1", "me"))["assignee"] == "Me Myself"
    assert fake.assignee == "acc-me"
    assert (await client.assign("PROJ-1", "none"))["assignee"] == "Unassigned"
    assert fake.assignee is None
    assert (await client.assign("PROJ-1", "anabel@acme.com"))["assignee"] == "Anabel Ruiz"
    assert fake.assignee == "acc-anabel"
    search = next(r for r in fake.requests if r[1] == "/rest/api/3/user/assignable/search")
    assert search[2]["issueKey"] == "PROJ-1"


async def test_an_exact_name_wins_over_partial_matches(client, fake):
    assert (await client.assign("PROJ-1", "ana garcía"))["assignee"] == "Ana García"


async def test_several_or_no_matches_say_so_and_assign_nobody(client, fake):
    with pytest.raises(JiraError, match=r"Several people.*Ana García <ana@acme.com>; Anabel Ruiz"):
        await client.assign("PROJ-1", "ana")
    with pytest.raises(JiraError, match="Nobody"):
        await client.assign("PROJ-1", "zoe")
    assert fake.assignee == "acc-me"


async def test_a_boards_issues_narrowed_by_jql_page_by_page(client, fake):
    found = await client.board_issues(2542, " statusCategory != Done ORDER BY created ASC ", limit=5)
    assert [i["key"] for i in found] == ["PROJ-1", "PROJ-2", "PROJ-3"] and found[0]["link"].endswith("/browse/PROJ-1")
    method, path, params, _ = fake.requests[0]
    assert (method, path) == ("GET", "/rest/agile/1.0/board/2542/issue")
    assert params["jql"] == "statusCategory != Done ORDER BY created ASC" and params["startAt"] == "0"
    assert "created" in params["fields"].split(",")
    fake.board_size, fake.requests = 70, []
    assert len(await client.board_issues(2542, limit=60)) == 60
    assert [(r[2]["startAt"], r[2]["maxResults"]) for r in fake.requests] == [("0", "50"), ("50", "10")]
    assert "jql" not in fake.requests[0][2]
    with pytest.raises(jira.JiraError, match="cannot be viewed"):
        await client.board_issues(7)
    with pytest.raises(jira.JiraError, match="isn't a board"):
        await client.board_issues(0)

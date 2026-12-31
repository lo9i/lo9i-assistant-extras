import asyncio
import json
from pathlib import Path

import pytest
from conftest import run
from mcp import Client

from lo9i_projects import store
from lo9i_projects.mcp_server import mcp


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    monkeypatch.setenv("PROJECTS_DB", str(tmp_path / "projects.db"))


def call(*calls: tuple[str, dict]) -> list:
    """Run tool calls in order over one in-process session."""

    async def run():
        async with Client(mcp) as client:
            return [await client.call_tool(name, args) for name, args in calls]

    return asyncio.run(run())


def payload(result):
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


def test_the_tools_and_which_only_read():
    async def tools():
        async with Client(mcp) as client:
            return (await client.list_tools()).tools

    read_only = {t.name for t in asyncio.run(tools()) if t.annotations and t.annotations.read_only_hint}
    reading = {"list_projects", "get_project", "find_project", "project_status"}
    assert read_only == reading | {"task_environment", "page_items"}


def test_a_project_from_adding_to_removing(repo):
    added, updated, status, found, removed, listed = call(
        ("add_project", {"name": "App", "path": str(repo), "host": "web1"}),
        ("update_project", {"name": "app", "description": "the app", "clear": ["host"]}),
        ("project_status", {"name": "App"}),
        ("find_project", {"query": "the app"}),
        ("remove_project", {"name": "App"}),
        ("list_projects", {}),
    )
    assert payload(added)["remote"].endswith("origin.git")
    assert (payload(updated)["description"], payload(updated)["host"]) == ("the app", None)
    assert (payload(status)["branch"], payload(status)["uncommitted"]) == ("main", 0)
    assert payload(found)["name"] == "App"
    assert payload(removed)["name"] == "App"
    assert listed.structured_content["result"] == []
    assert repo.exists()


def test_errors_say_what_to_correct(tmp_path):
    missing, bad_clear, status = call(
        ("get_project", {"name": "nope"}),
        ("update_project", {"name": "nope", "clear": ["path"]}),
        ("add_project", {"name": "plain", "path": str(tmp_path)}),
    )
    assert missing.is_error and "no project named 'nope'" in missing.content[0].text
    assert bad_clear.is_error and "clearable" in bad_clear.content[0].text
    (status,) = call(("project_status", {"name": "plain"}))
    assert status.is_error and "not a git repository" in status.content[0].text


def test_projects_link_to_their_trackers(repo):
    added, updated, got, listed, cleared = call(
        ("add_project", {"name": "App", "path": str(repo), "github_repo": "octo/app", "jira_project": "back"}),
        ("update_project", {"name": "App", "jira_project": "WEB"}),
        ("get_project", {"name": "app"}),
        ("list_projects", {}),
        ("update_project", {"name": "App", "clear": ["jira_project", "github_repo"]}),
    )
    assert (payload(added)["github_repo"], payload(added)["jira_project"]) == ("octo/app", "BACK")
    assert payload(updated)["jira_project"] == "WEB"
    assert (payload(got)["github_repo"], payload(got)["jira_project"]) == ("octo/app", "WEB")
    assert listed.structured_content["result"][0]["github_repo"] == "octo/app"
    assert (payload(cleared)["github_repo"], payload(cleared)["jira_project"]) == (None, None)
    (bad,) = call(("update_project", {"name": "App", "jira_project": "BACK-1"}))
    assert bad.is_error and "Jira project key" in bad.content[0].text


def test_the_tools_say_where_issues_and_prs_come_from():
    async def tools():
        async with Client(mcp) as client:
            return {t.name: t for t in (await client.list_tools()).tools}

    found = asyncio.run(tools())
    assert "github plugin" in found["get_project"].description and "jira plugin" in found["get_project"].description
    for name in ("add_project", "update_project"):
        assert {"github_repo", "jira_project", "jira_board"} <= set(found[name].input_schema["properties"])


def test_a_projects_main_branch(repo):
    added, kept, updated, cleared, bad = call(
        ("add_project", {"name": "App", "path": str(repo), "main_branch": "origin/dev"}),
        ("update_project", {"name": "App", "description": "d"}),
        ("update_project", {"name": "App", "main_branch": "release/2"}),
        ("update_project", {"name": "App", "clear": ["main_branch"]}),
        ("update_project", {"name": "App", "main_branch": "not one"}),
    )
    assert [payload(r)["main_branch"] for r in (added, kept, updated, cleared)] == ["dev", "dev", "release/2", None]
    assert bad.is_error and "isn't a branch's name" in bad.content[0].text


def test_a_projects_environment_goes_to_tasks_in_its_folder_and_no_other(repo, tmp_path):
    inside, worktree = repo / "src", tmp_path / "app-fix"
    inside.mkdir()
    run(repo, "worktree", "add", "-q", str(worktree))
    given = "CLAUDE_CONFIG_DIR=~/.claude-work\nFLAGS=a=b"
    added, kept, own, within, beside, other, cleared, none, bad = call(
        ("add_project", {"name": "App", "path": str(repo), "environment": given}),
        ("update_project", {"name": "App", "description": "d"}),
        *(("task_environment", {"folder": str(f)}) for f in (repo, inside, worktree, tmp_path)),
        ("update_project", {"name": "App", "clear": ["environment"]}),
        ("task_environment", {"folder": str(repo)}),
        ("update_project", {"name": "App", "environment": "LO9I_URL=x"}),
    )
    assert payload(added)["environment"] == payload(kept)["environment"] == given
    env = {"CLAUDE_CONFIG_DIR": str(Path.home() / ".claude-work"), "FLAGS": "a=b"}
    assert [payload(r)["env"] for r in (own, within, beside, other)] == [env, env, env, {}]
    assert payload(cleared)["environment"] is None and payload(none)["env"] == {}
    assert bad.is_error and "isn't a variable" in bad.content[0].text


def test_a_jira_board_from_its_link_or_its_own_field(repo):
    link = "https://acme.atlassian.net/jira/software/projects/DA/boards/2542"
    added, boarded, cleared, bad = call(
        ("add_project", {"name": "App", "path": str(repo), "jira_project": link}),
        ("update_project", {"name": "App", "jira_board": "77"}),
        ("update_project", {"name": "App", "clear": ["jira_board"]}),
        ("update_project", {"name": "App", "jira_board": "two"}),
    )
    assert (payload(added)["jira_project"], payload(added)["jira_board"]) == ("DA", "2542")
    assert payload(boarded)["jira_board"] == "77" and payload(cleared)["jira_board"] is None
    assert payload(cleared)["jira_project"] == "DA" and bad.is_error and "isn't a Jira board" in bad.content[0].text


def test_lo9is_sidebar_gets_the_projects_and_when_each_was_last_worked_on(tmp_path):
    for name in ("app", "My site"):
        (tmp_path / name).mkdir()
        store_add(name, tmp_path / name)

    def used():
        return {i["id"]: i["used_at"] for i in payload(call(("page_items", {}))[0])["items"]}

    assert used() == {"app": None, "My site": None}
    call(("get_project", {"name": "app"}), ("task_environment", {"folder": str(tmp_path)}))
    assert used() == {"app": None, "My site": None}
    call(("task_environment", {"folder": str(tmp_path / "app")}))  # A coding task starts there.
    assert used()["app"] and not used()["My site"]
    item = payload(call(("page_items", {}))[0])["items"][0]
    assert (item["name"], item["path"], item["about"]) == ("app", "open/app", str((tmp_path / "app").resolve()))


def store_add(name, path):
    """A project added before it was kept when each was used."""
    conn = store.connect()
    store.add(conn, name, str(path))
    conn.close()

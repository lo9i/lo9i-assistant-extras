import asyncio
import json

import pytest
from mcp import Client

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
    assert read_only == {"list_projects", "get_project", "find_project", "project_status"}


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

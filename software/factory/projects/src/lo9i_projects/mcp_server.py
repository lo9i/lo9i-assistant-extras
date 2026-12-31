"""MCP server over stdio: the user's code projects. lo9i starts it (see server.yaml) with PROJECTS_DB set."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import git, store

INSTRUCTIONS = """\
The user's code projects: each has a unique name, a local folder (path), and optionally a git remote, a
description, the host it deploys to, and the trackers it's linked to: github_repo (owner/repo, read from a
github.com remote when not given) and jira_project (a Jira project key, such as BACK; a Jira link works), with
optionally jira_board (a Jira board's id, such as 2542; a board's link …/boards/2542 as jira_project gives both). A
project's issues or tickets come from its linked trackers: github_repo's through the github plugin (mcp__github__*,
repo set to it), jira_project's through the jira plugin (mcp__jira__*, `project = KEY` in JQL; with a jira_board,
mcp__jira__board_issues with that board instead). Its pull requests
always come from GitHub (github_repo); main_branch is the branch its work goes into, and one into any other is a hotfix
(empty, the repository's default branch). environment holds the variables coding tasks in its folder run with, a
NAME=value line each, not secret; lo9i adds them itself when a task starts there. Removing a project only forgets it;
its folder stays. project_status reads its git state. Errors say what to correct.
"""

mcp = MCPServer("projects", instructions=INSTRUCTIONS)
READ_ONLY = ToolAnnotations(read_only_hint=True)
Optional = Annotated[str | None, Field(description="Absent leaves it as it is")]
GITHUB = (
    "The GitHub repository its issues and pull requests are in, owner/repo (a github.com link works); "
    "read from the remote when it's on github.com"
)
JIRA = (
    "The key of the Jira project its tickets are in, such as BACK (a link to the project or one of its issues works; "
    "a board's link, …/boards/2542, sets jira_board too)"
)
BOARD = "The Jira board its tickets are listed from, by its id (2542) or link (…/boards/2542); needs jira_project"

MAIN = (
    "The branch its work goes into, such as dev: a pull request into any other is marked Hotfix; empty, the GitHub "
    "repository's default branch"
)

ENVIRONMENT = (
    "The environment variables coding agents' tasks in its folder run with, a NAME=value line each, such as "
    "CLAUDE_CONFIG_DIR=/Users/me/.claude-work; shown as they are, so no secrets"
)


@contextmanager
def _db() -> Iterator:
    try:
        conn = store.connect()
    except store.ProjectError as e:
        raise ToolError(str(e)) from None
    try:
        yield conn
    except (store.ProjectError, git.GitError) as e:
        raise ToolError(str(e)) from None
    finally:
        conn.close()


@mcp.tool()
def add_project(
    name: str,
    path: Annotated[str, Field(description="The project's local folder; must exist")],
    remote: Annotated[str | None, Field(description="Git URL; absent reads origin's")] = None,
    description: str | None = None,
    host: Annotated[str | None, Field(description="The host it deploys to")] = None,
    github_repo: Annotated[str | None, Field(description=GITHUB + "; absent reads it from there")] = None,
    jira_project: Annotated[str | None, Field(description=JIRA)] = None,
    jira_board: Annotated[str | None, Field(description=BOARD)] = None,
    main_branch: Annotated[str | None, Field(description=MAIN)] = None,
    environment: Annotated[str | None, Field(description=ENVIRONMENT)] = None,
) -> dict:
    """Add a project to the user's list, linked to its GitHub repository (issues and PRs) and its Jira project
    (tickets) when it has them."""
    with _db() as conn:
        project = store.add(
            conn, name, path, remote, description, host, github_repo, jira_project, jira_board, main_branch, environment
        )
        store.used(conn, project["name"])
        return store.get(conn, project["name"])


@mcp.tool(annotations=READ_ONLY)
def list_projects() -> list[dict]:
    """Every project, by name, with its folder, remote, description, host, github_repo, jira_project, jira_board,
    main_branch and environment."""
    with _db() as conn:
        return store.list_all(conn)


@mcp.tool(annotations=READ_ONLY)
def get_project(name: str) -> dict:
    """One project, by its name (any case): its folder, remote, description, host, and the trackers it's linked
    to. Its issues/tickets come from them: github_repo's with the github plugin,
    jira_project's with the jira plugin; its pull requests always from GitHub (github_repo)."""
    with _db() as conn:
        return store.get(conn, name)


@mcp.tool(annotations=READ_ONLY)
def find_project(query: str) -> list[dict]:
    """Projects matching a name, folder, description, GitHub repository or Jira key roughly, best first. For when
    the user's words don't name one exactly (or name a repository or ticket's project, such as BACK-12)."""
    with _db() as conn:
        return store.find(conn, query)


@mcp.tool()
def update_project(
    name: str,
    new_name: Optional = None,
    path: Optional = None,
    remote: Optional = None,
    description: Optional = None,
    host: Optional = None,
    github_repo: Annotated[str | None, Field(description=GITHUB + " again when emptied; absent leaves it")] = None,
    jira_project: Annotated[str | None, Field(description=JIRA + "; absent leaves it as it is")] = None,
    jira_board: Annotated[str | None, Field(description=BOARD + "; absent leaves it as it is")] = None,
    main_branch: Annotated[str | None, Field(description=MAIN + "; absent leaves it as it is")] = None,
    environment: Annotated[
        str | None, Field(description=ENVIRONMENT + "; given, it replaces them all; absent leaves them")
    ] = None,
    clear: Annotated[
        list[str] | None,
        Field(description="Fields to empty: " + ", ".join(sorted(store.CLEARABLE)) + " (jira_project its board too)"),
    ] = None,
) -> dict:
    """Change a project's fields, or link it to its GitHub repository or Jira project."""
    given = {
        "name": new_name,
        "path": path,
        "remote": remote,
        "description": description,
        "host": host,
        "github_repo": github_repo,
        "jira_project": jira_project,
        "jira_board": jira_board,
        "main_branch": main_branch,
        "environment": environment,
    }
    changes = {k: v for k, v in given.items() if v is not None}
    for field in clear or []:
        if field not in store.CLEARABLE:
            raise ToolError(f"can't clear {field!r}; clearable: {sorted(store.CLEARABLE)}")
        changes[field] = None
    with _db() as conn:
        project = store.update(conn, name, changes)
        store.used(conn, project["name"])
        return store.get(conn, project["name"])


@mcp.tool()
def remove_project(name: str) -> dict:
    """Forget a project. Its folder and files are left alone."""
    with _db() as conn:
        return store.remove(conn, name)


@mcp.tool(annotations=READ_ONLY)
def project_status(name: str) -> dict:
    """A project's git state: branch, upstream and how far ahead/behind it is, the count of uncommitted
    changes, and the last commit."""
    with _db() as conn:
        project = store.get(conn, name)
        store.used(conn, project["name"])
        return {"name": project["name"], "path": project["path"]} | git.status(project["path"])


@mcp.tool(annotations=READ_ONLY)
def task_environment(folder: str) -> dict:
    """The variables coding tasks in a folder run with, by name: its project's. lo9i asks as a task starts,
    which is work on that project."""
    with _db() as conn:
        project = store.owning(conn, folder)
        if project:
            store.used(conn, project["name"])
        return {"env": store.variables(project) if project else {}}


@mcp.tool(annotations=READ_ONLY)
def page_items() -> dict:
    """The projects, with when each was last used, for lo9i's sidebar. Only lo9i calls this (`items:` under `page:` in
    server.yaml); the assistant never gets it."""
    with _db() as conn:
        return {"items": [_item(project) for project in store.list_all(conn)]}


def _item(project: dict) -> dict:
    return {
        "id": project["name"],
        "name": project["name"],
        "path": f"open/{store.place(project['name'])}",
        "about": project["path"],
        "used_at": project["last_used"],
    }


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()

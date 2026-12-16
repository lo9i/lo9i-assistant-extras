"""MCP server over stdio: the user's Jira Cloud issues, read and updated from chat. lo9i starts it (see server.yaml)
with the account the user entered when installing it: JIRA_SITE (https://xxx.atlassian.net), JIRA_EMAIL and
JIRA_API_TOKEN.

Reading tools are marked read-only; the ones that change an issue (transition_issue, add_comment, assign_issue) aren't,
so lo9i asks the user before each call unless they trust the plugin."""

import os

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from lo9i_jira import jira
from lo9i_jira.jira import Jira, JiraError, NotFoundError, RefusedError

INSTRUCTIONS = """\
The user's Jira Cloud issues. my_issues lists the ones assigned to them; get_issue reads one, with its recent comments
and the statuses it can move to; search_issues runs a JQL query; board_issues lists a board's (its id, 2542 in a
board's link …/boards/2542), narrowed by JQL. transition_issue, add_comment and assign_issue change
an issue: do them only when the user asks, and say what changed with the issue's link.
"""

mcp = MCPServer("jira", instructions=INSTRUCTIONS)

READ_ONLY = ToolAnnotations(read_only_hint=True)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False)
NOT_SET_UP = (
    "Jira isn't set up: enter the site's address, your account email and an API token in the jira plugin's settings"
    " (Plugins in the app)."
)


def _jira() -> Jira:
    """The account from the plugin's settings. Raises ToolError when one is missing."""
    site, email, token = (os.environ.get(f"JIRA_{key}", "").strip() for key in ("SITE", "EMAIL", "API_TOKEN"))
    if not (site and email and token):
        raise ToolError(NOT_SET_UP)
    try:
        return Jira(jira.Account(jira.site_url(site), email, token))
    except JiraError as e:
        raise ToolError(str(e)) from None


async def _run(call):
    try:
        return await call(_jira())
    except JiraError as e:
        raise ToolError(str(e)) from None


@mcp.tool(annotations=READ_ONLY)
async def my_issues(project: str = "", status: str = "", include_resolved: bool = False, limit: int = 20) -> list[dict]:
    """The Jira issues assigned to the user, most recently updated first: unresolved ones unless `include_resolved`.
    `project` (a key such as PROJ, or its name) and `status` (such as "In Progress") narrow them down; `limit` is at
    most 100. Each has its key, summary, status, priority, type, project, when it was updated and its link."""
    clauses = ["assignee = currentUser()"]
    if not include_resolved:
        clauses.append("resolution = Unresolved")
    if project.strip():
        clauses.append(f"project = {jira.jql_value(project.strip())}")
    if status.strip():
        clauses.append(f"status = {jira.jql_value(status.strip())}")
    query = " AND ".join(clauses) + " ORDER BY updated DESC"
    return await _run(lambda j: j.search(query, limit))


@mcp.tool(annotations=READ_ONLY)
async def search_issues(jql: str, limit: int = 20) -> list[dict]:
    """The Jira issues a JQL query finds, such as `project = PROJ AND status = "To Do" ORDER BY priority DESC` or
    `text ~ "login error"`; `limit` is at most 100. Each has its key, summary, status, priority, type, project,
    assignee, when it was updated and its link."""
    if not jql.strip():
        raise ToolError("The JQL query is empty.")
    return await _run(lambda j: j.search(jql, limit))


@mcp.tool(annotations=READ_ONLY)
async def board_issues(board: int, jql: str = "", limit: int = 20) -> list[dict]:
    """The issues on a Jira Software board, by its id (2542 in its link, …/boards/2542): those its filter shows,
    narrowed by `jql` when given, such as `statusCategory != Done AND assignee = currentUser() ORDER BY created ASC`
    (an ORDER BY there replaces the board's order); `limit` is at most 100. Each has its key, summary, status,
    priority, type, project, assignee, when it was created and updated and its link."""
    return await _run(lambda j: j.board_issues(board, jql, limit))


@mcp.tool(annotations=READ_ONLY)
async def get_issue(key: str) -> dict:
    """One Jira issue by its key (PROJ-123): summary, description (as text), status, priority, assignee, reporter,
    labels, due date, its most recent comments (oldest first) and the transitions it can take now (each a name and
    the status it leads to)."""
    return await _run(lambda j: j.issue(key))


@mcp.tool(annotations=WRITE)
async def transition_issue(key: str, to: str) -> dict:
    """Moves a Jira issue to another status: `to` is the status it should end in ("In Progress", "Done") or the name of
    the transition. When it can't go there from where it is, the error lists the transitions it can take."""
    return await _run(lambda j: j.transition(key, to))


@mcp.tool(annotations=WRITE)
async def add_comment(key: str, text: str) -> dict:
    """Adds a comment to a Jira issue, as the user, in plain text (blank lines separate paragraphs)."""
    return await _run(lambda j: j.comment(key, text))


@mcp.tool(annotations=WRITE)
async def assign_issue(key: str, assignee: str) -> dict:
    """Assigns a Jira issue: `assignee` is "me", "none" to leave it unassigned, or a person's name or email, looked up
    among the people the issue can be assigned to. When several match, the error lists them: ask the user which."""
    return await _run(lambda j: j.assign(key, assignee))


@mcp.tool(annotations=READ_ONLY)
async def check_account() -> str:
    """lo9i's check of the account the plugin was given, before it's saved (`check:` in server.yaml); the agent never
    gets it. Asks Jira who the email and token belong to; when Jira can't be reached, or answers with a server
    error, lets them through."""
    account = _jira()
    try:
        me = await account.myself()
    except RefusedError as e:
        raise ToolError(str(e)) from None
    except NotFoundError:
        raise ToolError(f"There's no Jira Cloud site at {account.site}. Check its address.") from None
    except JiraError as e:
        return f"Couldn't check the account now ({e}); it's saved anyway."
    return f"Signed in to {account.site} as {me.get('displayName') or me.get('emailAddress') or 'you'}."


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()

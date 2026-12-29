"""MCP server over stdio: the user's GitHub issues and pull requests, read and updated from chat. lo9i starts it (see
server.yaml) with the personal access token the user may have entered when installing it (GITHUB_TOKEN); without one it
uses the GitHub CLI's login (`gh auth token`, auth.py).

Reading tools are marked read-only; the ones that change an issue or pull request (close, reopen, add_comment, assign)
aren't, so lo9i asks the user before each call unless they trust the plugin."""

from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from lo9i_github import auth, github
from lo9i_github.auth import TOKEN
from lo9i_github.errors import GitHubError, RefusedError
from lo9i_github.github import GitHub

INSTRUCTIONS = """\
The user's GitHub issues and pull requests, as their own account. my_issues, my_prs and review_requests list theirs;
get_issue and get_pr read one (owner/repo#123), with its latest comments, and for a pull request its reviews, checks and
whether it can be merged; search runs a GitHub search. close, reopen, add_comment and assign change one: do them only
when the user asks, and say what changed with its link.
"""

mcp = MCPServer("github", instructions=INSTRUCTIONS)

READ_ONLY = ToolAnnotations(read_only_hint=True)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False)


async def _github() -> GitHub:
    """GitHub as the user, with the token from the plugin's settings or gh's login. Raises ToolError without either."""
    try:
        return GitHub(await auth.credentials())
    except GitHubError as e:
        raise ToolError(str(e)) from None


async def _run(call):
    client = await _github()
    try:
        return await call(client)
    except GitHubError as e:
        raise ToolError(str(e)) from None


def _filters(state: str, repo: str) -> str:
    if state not in github.STATES:
        raise ToolError(f"state is open, closed or all, not {state!r}.")
    query = {"open": " is:open", "closed": " is:closed", "all": ""}[state]
    if repo.strip():
        try:
            query += f" repo:{github.repo_name(repo)}"
        except GitHubError as e:
            raise ToolError(str(e)) from None
    return query


@mcp.tool(annotations=READ_ONLY)
async def my_issues(repo: str = "", state: str = "open", limit: int = 20) -> list[dict]:
    """The GitHub issues assigned to the user, most recently updated first. `repo` (owner/repo) narrows them to one
    repository; `state` is open (the default), closed or all; `limit` is at most 100. Each has its ref (owner/repo#n),
    title, state, repo, author, assignees, labels, number of comments, when it was updated and its link."""
    query = "is:issue assignee:@me" + _filters(state, repo)
    return await _run(lambda g: g.search(query, limit, sort="updated"))


@mcp.tool(annotations=READ_ONLY)
async def my_prs(repo: str = "", state: str = "open", limit: int = 20) -> list[dict]:
    """The pull requests the user opened, most recently updated first: open ones unless `state` is closed or all;
    `repo` (owner/repo) narrows them to one repository; `limit` is at most 100. Each as in my_issues, plus whether
    it's a draft. get_pr gives one's reviews and checks."""
    query = "is:pr author:@me" + _filters(state, repo)
    return await _run(lambda g: g.search(query, limit, sort="updated"))


@mcp.tool(annotations=READ_ONLY)
async def open_prs(repo: str, mine: bool = False, limit: int = 20) -> list[dict]:
    """A repository's (owner/repo) open pull requests, most recently updated first, with where each stands: `review`
    (approved, changes requested, review required or no reviews), `checks` (passing, failing, pending or none) and
    `failed_checks`, their names, `conflicts` (whether it has any with its base; null when GitHub doesn't know yet),
    how many review comments aren't resolved, its `branch`, `base`, the one it goes into, and `default_branch`, the
    repository's. `mine` keeps those the user opened; `limit` is at most 100."""
    return await _run(lambda g: g.open_prs(repo, mine, limit))


@mcp.tool(annotations=READ_ONLY)
async def pr_feedback(ref: str) -> dict:
    """What there is to address in a pull request (owner/repo#123, or its link): `conflicts` (whether it has any with
    its base; null when GitHub doesn't know yet), who asked for changes, the review comments not resolved with their
    file and line, what people wrote besides, the failed checks with their links, and its branch."""
    return await _run(lambda g: g.feedback(ref))


@mcp.tool(annotations=READ_ONLY)
async def review_requests(repo: str = "", limit: int = 20) -> list[dict]:
    """Open pull requests waiting for the user's review (asked of them or of a team of theirs), most recently updated
    first; `repo` (owner/repo) narrows them to one repository; `limit` is at most 100."""
    query = "is:pr review-requested:@me archived:false" + _filters("open", repo)
    return await _run(lambda g: g.search(query, limit, sort="updated"))


@mcp.tool(annotations=READ_ONLY)
async def get_issue(ref: str) -> dict:
    """One issue by its ref, owner/repo#123, or its link: title, body, state (and why it was closed), labels,
    assignees, author, milestone and its latest comments (oldest first). A pull request reads as one too, with type
    pr: get_pr gives its reviews and checks."""
    return await _run(lambda g: g.issue(ref))


@mcp.tool(annotations=READ_ONLY)
async def get_pr(ref: str) -> dict:
    """One pull request by its ref, owner/repo#123, or its link: what get_issue gives, plus draft, merged, its
    branches (head into base), size, review_status (the decision, who approved, who asked for changes, who's still
    asked), checks (passing, failing, pending or none, with the failing and pending ones named) and mergeable."""
    return await _run(lambda g: g.pull_request(ref))


@mcp.tool(annotations=READ_ONLY)
async def search(query: str, limit: int = 20) -> list[dict]:
    """Issues and pull requests found by a GitHub search query, as in github.com's search box. It must say which:
    is:issue or is:pr, such as `is:issue is:open repo:owner/repo label:bug`, `is:pr is:open author:octocat` or
    `is:issue "login error" org:acme`; `sort:updated-desc` orders it. `limit` is at most 100. Each as in my_issues."""
    if not query.strip():
        raise ToolError("The search query is empty.")
    return await _run(lambda g: g.search(query.strip(), limit))


@mcp.tool(annotations=WRITE)
async def close(ref: str, reason: Literal["completed", "not_planned", ""] = "") -> dict:
    """Closes an issue or pull request (owner/repo#123, or its link) without merging. For an issue, `reason` is
    completed (the default) or not_planned. Says so, changing nothing, when it's already closed."""
    return await _run(lambda g: g.set_state(ref, "closed", reason))


@mcp.tool(annotations=WRITE)
async def reopen(ref: str) -> dict:
    """Reopens a closed issue or pull request (owner/repo#123, or its link). A merged pull request can't be."""
    return await _run(lambda g: g.set_state(ref, "open"))


@mcp.tool(annotations=WRITE)
async def add_comment(ref: str, text: str) -> dict:
    """Adds a comment to an issue or pull request (owner/repo#123, or its link), as the user, in GitHub Markdown."""
    return await _run(lambda g: g.comment(ref, text))


@mcp.tool(annotations=WRITE)
async def assign(ref: str, add: list[str] | None = None, remove: list[str] | None = None) -> dict:
    """Adds people to an issue's or pull request's assignees (`add`) and takes them off (`remove`): GitHub logins, or
    "me" for the user. Only people who can be assigned in that repository can be added; when one can't, nothing
    changes and the error says who. Gives the assignees after the change."""
    return await _run(lambda g: g.assign(ref, add or [], remove or []))


@mcp.tool(annotations=READ_ONLY)
async def check_account() -> str:
    """lo9i's check of the plugin's settings, before they're saved (`check:` in server.yaml); the agent never gets it.
    Asks GitHub who the token, or else the GitHub CLI's login, belongs to. Refuses when there's neither or GitHub
    refuses it; when GitHub can't be reached, or answers with another error, lets it through."""
    client = await _github()
    try:
        me = await client.me()
    except RefusedError as e:
        raise ToolError(str(e)) from None
    except GitHubError as e:
        return f"Couldn't check the account now ({e}); it's saved anyway."
    how = "with the token" if client.credentials.source == TOKEN else "through the GitHub CLI's login"
    return f"Signed in to GitHub as {me.get('login') or 'you'}, {how}."


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()

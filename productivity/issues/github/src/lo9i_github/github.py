"""GitHub's REST API, as the user: with the token from the plugin's settings or the GitHub CLI's login (auth.py). Only
what the tools need: searching issues and pull requests, one with its latest comments (a pull request also with its
reviews, checks and whether it can be merged), closing and reopening, commenting and assigning."""

import asyncio
import re
from datetime import UTC, datetime
from math import ceil

import httpx

from lo9i_github.auth import TOKEN, Credentials
from lo9i_github.errors import GitHubError, NotFoundError, RefusedError

API = "https://api.github.com"
WEB = "https://github.com"
TIMEOUT = 30
# GitHub's own cap on a page, and so on a search's results here.
PAGE = 100
MAX_RESULTS = PAGE
RECENT_COMMENTS = 5
STATES = ("open", "closed", "all")
CLOSE_REASONS = ("completed", "not_planned")
ME = {"me", "myself", "i", "@me"}
_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
_REPO_NAME = r"[A-Za-z0-9._-]+"
_REPO = re.compile(rf"^({_NAME})/({_REPO_NAME})$")
_REF = re.compile(rf"^({_NAME})/({_REPO_NAME})\s*#\s*(\d+)$")
_URL = re.compile(
    rf"^(?:https?://)?(?:www\.)?github\.com/({_NAME})/({_REPO_NAME})/(?:issues|pull|pulls)/(\d+)(?:[/?#].*)?$"
)
# Every open pull request with its review decision and its checks' overall state, in one request. The checks themselves
# are left out: fifty pull requests with fifty checks each take GitHub close to its own time limit.
_OPEN_PRS = """
query($search: String!, $limit: Int!) {
  search(query: $search, type: ISSUE, first: $limit) {
    nodes {
      ... on PullRequest {
        id number title url isDraft createdAt updatedAt headRefName baseRefName reviewDecision mergeable
        author { login }
        repository { nameWithOwner defaultBranchRef { name } }
        latestOpinionatedReviews(first: 20) { nodes { state } }
        reviewThreads(first: 100) { nodes { isResolved } }
        commits(last: 1) { nodes { commit { statusCheckRollup { id state } } } }
      }
    }
  }
}"""
# The checks of the pull requests that have a failing one, also in one request, to name those that failed.
_CHECKS = """
query($ids: [ID!]!) {
  nodes(ids: $ids) {
    ... on StatusCheckRollup {
      id
      contexts(first: 100) {
        nodes { ... on CheckRun { name conclusion } ... on StatusContext { context state } }
      }
    }
  }
}"""
# Whether each merges into its base: GitHub works it out once asked, so the first answer may be UNKNOWN.
_MERGEABLE = """
query($ids: [ID!]!) {
  nodes(ids: $ids) { ... on PullRequest { id mergeable } }
}"""
# How long to wait before asking again for those still UNKNOWN, each time.
_MERGEABLE_WAITS = (1.5, 2.5)
_CONFLICTS = {"CONFLICTING": True, "MERGEABLE": False}
# What there is to address in one pull request: its reviews, its comments and its latest commit's checks.
_FEEDBACK = """
query($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) {
      id title url headRefName baseRefName reviewDecision mergeable
      latestOpinionatedReviews(first: 20) { nodes { state author { login } } }
      reviews(last: 30) { nodes { body author { __typename login } } }
      comments(last: 20) { nodes { body author { __typename login } } }
      reviewThreads(first: 100) {
        nodes {
          isResolved isOutdated path line
          comments(first: 20) { nodes { body author { __typename login } } }
        }
      }
      commits(last: 1) { nodes { commit { statusCheckRollup { contexts(first: 100) {
        nodes { ... on CheckRun { name conclusion detailsUrl } ... on StatusContext { context state targetUrl } }
      } } } } }
    }
  }
}"""
# The most of one comment's text: past it, it's on GitHub.
_COMMENT_MAX = 3000
_CHECK_STATES = {
    "SUCCESS": "passing",
    "FAILURE": "failing",
    "ERROR": "failing",
    "PENDING": "pending",
    "EXPECTED": "pending",
}
_PASSED = {"SUCCESS", "NEUTRAL", "SKIPPED"}
_UNFINISHED = {"", "PENDING", "EXPECTED"}
_LOGIN = re.compile(rf"^{_NAME}(?:\[bot\])?$")


def parse_ref(ref: str) -> tuple[str, str, int]:
    """(owner, repo, number) from owner/repo#123 or a link to the issue or pull request."""
    text = ref.strip()
    found = _REF.match(text) or _URL.match(text)
    if not found:
        raise GitHubError(f"{text or 'That'} isn't an issue or pull request, such as owner/repo#123 or its link.")
    return found[1], found[2], int(found[3])


def repo_name(repo: str) -> str:
    """owner/repo, also from its link."""
    text = repo.strip().removesuffix("/").removesuffix(".git")
    text = re.sub(r"^(?:https?://)?(?:www\.)?github\.com/", "", text)
    if not _REPO.match(text):
        raise GitHubError(f"{repo.strip() or 'That'} isn't a repository, such as owner/repo.")
    return text


def _ref(owner: str, repo: str, number: int) -> str:
    return f"{owner}/{repo}#{number}"


def _login(user: object) -> str:
    return str(user.get("login") or "") if isinstance(user, dict) else ""


def _labels(item: dict) -> list[str]:
    return [str(label.get("name") or "") for label in item.get("labels") or [] if isinstance(label, dict)]


class GitHub:
    def __init__(self, credentials: Credentials, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._credentials = credentials
        self._transport = transport
        self._me: dict | None = None

    @property
    def credentials(self) -> Credentials:
        return self._credentials

    async def _request(self, method: str, path: str, what: str = "", **kwargs) -> object:
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self._credentials.token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "lo9i-github",
        }
        try:
            async with httpx.AsyncClient(
                base_url=API, headers=headers, timeout=TIMEOUT, transport=self._transport
            ) as client:
                response = await client.request(method, path, **kwargs)
        except httpx.HTTPError as e:
            raise GitHubError(f"Couldn't reach GitHub: {e}") from None
        if response.status_code >= 400:
            raise _error(response, self._credentials, what)
        if response.status_code == 204 or not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            raise GitHubError("GitHub answered with something that isn't JSON; try again later.") from None

    # Reading

    async def me(self) -> dict:
        if self._me is None:
            self._me = await self._request("GET", "/user")
        return self._me

    async def search(self, query: str, limit: int = 20, sort: str = "") -> list[dict]:
        """The issues and pull requests GitHub's search finds for `query`, at most `limit` (up to MAX_RESULTS)."""
        params: dict = {"q": query, "per_page": max(1, min(limit, MAX_RESULTS))}
        if sort:
            params |= {"sort": sort, "order": "desc"}
        found = await self._request("GET", "/search/issues", params=params)
        return [_brief(i) for i in found.get("items") or []][: params["per_page"]]

    async def _graphql(self, query: str, **variables) -> dict:
        found = await self._request("POST", "/graphql", json={"query": query, "variables": variables})
        data, errors = found.get("data"), found.get("errors") or []
        # With some of it refused (a check the token can't read), the rest still comes: only no data at all fails.
        if not data:
            said = " ".join(str(e.get("message") or "") for e in errors).strip()
            raise GitHubError(said or "GitHub answered without any data; try again later.")
        return data

    async def open_prs(self, repo: str, mine: bool = False, limit: int = 20) -> list[dict]:
        """The repository's open pull requests, most recently updated first (with `mine`, those the user opened), each
        with its review decision, its checks and whether it has conflicts with its base. At most two requests, however
        many there are, and up to two more while GitHub works out the conflicts of some."""
        authored = " author:@me" if mine else ""
        search = f"is:pr is:open repo:{repo_name(repo)}{authored} sort:updated-desc"
        data = await self._graphql(_OPEN_PRS, search=search, limit=max(1, min(limit, MAX_RESULTS)))
        found = [pr for pr in (data.get("search") or {}).get("nodes") or [] if pr]
        failing = [r["id"] for r in map(_rollup, found) if _CHECK_STATES.get(r.get("state") or "") == "failing"]
        names = await self._failed_checks(failing)
        await self._settle_mergeable(found)
        return [_open_pr(pr, names) for pr in found]

    async def _settle_mergeable(self, prs: list[dict]) -> None:
        """Asks again, after a moment, whether those GitHub hadn't worked out yet can be merged, setting it in each;
        those it still doesn't say, or when it can't be asked, stay unknown."""
        for wait in _MERGEABLE_WAITS:
            unknown = {pr["id"]: pr for pr in prs if pr.get("mergeable") == "UNKNOWN"}
            if not unknown:
                return
            await asyncio.sleep(wait)
            try:
                data = await self._graphql(_MERGEABLE, ids=list(unknown))
            except RefusedError:
                raise
            except GitHubError:
                return
            for node in data.get("nodes") or []:
                if node and node.get("id") in unknown:
                    unknown[node["id"]]["mergeable"] = node.get("mergeable")

    async def _failed_checks(self, rollups: list[str]) -> dict[str, list[str]]:
        """The names of the failed checks of each rollup; none when GitHub doesn't give them, since that they fail is
        known already."""
        if not rollups:
            return {}
        try:
            data = await self._graphql(_CHECKS, ids=rollups)
        except RefusedError:
            raise
        except GitHubError:
            return {}
        return {r["id"]: _failed(r) for r in data.get("nodes") or [] if r}

    async def feedback(self, ref: str) -> dict:
        """What there is to address in a pull request, in one request (and up to two more while GitHub works out its
        conflicts): whether it has conflicts with its base, who asked for changes, the review comments not resolved,
        what people wrote besides, and the failed checks."""
        owner, repo, number = parse_ref(ref)
        data = await self._graphql(_FEEDBACK, owner=owner, repo=repo, number=number)
        pr = (data.get("repository") or {}).get("pullRequest")
        if not pr:
            raise NotFoundError(f"GitHub found no pull request at {_ref(owner, repo, number)}.")
        await self._settle_mergeable([pr])
        threads = [t for t in (pr.get("reviewThreads") or {}).get("nodes") or [] if t and not t.get("isResolved")]
        opinions = (pr.get("latestOpinionatedReviews") or {}).get("nodes") or []
        return {
            "ref": _ref(owner, repo, number),
            "title": pr.get("title") or "",
            "link": pr.get("url") or "",
            "branch": pr.get("headRefName") or "",
            "base": pr.get("baseRefName") or "",
            "conflicts": _CONFLICTS.get(pr.get("mergeable") or ""),
            "review": _decision(pr),
            "changes_requested_by": [_login(r.get("author")) for r in opinions if r["state"] == "CHANGES_REQUESTED"],
            "review_comments": [_thread(t) for t in threads],
            "comments": _by_people(pr.get("reviews")) + _by_people(pr.get("comments")),
            "failed_checks": [
                {"name": str(c.get("name") or c.get("context") or ""),
                 "link": str(c.get("detailsUrl") or c.get("targetUrl") or "")}
                for c in _failed_contexts(_rollup(pr))
            ],
        }  # fmt: skip

    async def issue(self, ref: str) -> dict:
        """An issue (or a pull request, read as an issue) with its body and latest comments."""
        owner, repo, number = parse_ref(ref)
        found = await self._request("GET", f"/repos/{owner}/{repo}/issues/{number}", what=_ref(owner, repo, number))
        item = _brief(found)
        total = int(found.get("comments") or 0)
        item.update(
            {
                "body": found.get("body") or "",
                "state_reason": found.get("state_reason") or "",
                "milestone": (found.get("milestone") or {}).get("title") or "",
                "created": found.get("created_at") or "",
                "closed": found.get("closed_at") or "",
                "comments_total": total,
                "recent_comments": await self._recent_comments(owner, repo, number, total),
            }
        )
        return item

    async def _recent_comments(self, owner: str, repo: str, number: int, total: int) -> list[dict]:
        """The last RECENT_COMMENTS comments, oldest first. GitHub lists them oldest first, so from the last pages."""
        if total <= 0:
            return []
        path = f"/repos/{owner}/{repo}/issues/{number}/comments"
        last = max(1, ceil(total / RECENT_COMMENTS))
        comments = await self._request("GET", path, params={"per_page": RECENT_COMMENTS, "page": last}) or []
        if len(comments) < RECENT_COMMENTS and last > 1:
            before = await self._request("GET", path, params={"per_page": RECENT_COMMENTS, "page": last - 1}) or []
            comments = before + comments
        return [
            {"author": _login(c.get("user")), "created": c.get("created_at") or "", "body": c.get("body") or ""}
            for c in comments[-RECENT_COMMENTS:]
        ]

    async def pull_request(self, ref: str) -> dict:
        """A pull request: as an issue, plus its branches, size, reviews, checks and whether it can be merged."""
        owner, repo, number = parse_ref(ref)
        name = _ref(owner, repo, number)
        item = await self.issue(ref)
        if item["type"] != "pr":
            raise GitHubError(f"{name} is an issue, not a pull request: read it with get_issue.")
        pr = await self._request("GET", f"/repos/{owner}/{repo}/pulls/{number}", what=name)
        reviews = await self._request("GET", f"/repos/{owner}/{repo}/pulls/{number}/reviews", params={"per_page": PAGE})
        sha = (pr.get("head") or {}).get("sha") or ""
        item.update(
            {
                "draft": bool(pr.get("draft")),
                "merged": bool(pr.get("merged")),
                "merged_at": pr.get("merged_at") or "",
                "base": (pr.get("base") or {}).get("ref") or "",
                "head": (pr.get("head") or {}).get("label") or (pr.get("head") or {}).get("ref") or "",
                "commits": pr.get("commits", 0),
                "changed_files": pr.get("changed_files", 0),
                "additions": pr.get("additions", 0),
                "deletions": pr.get("deletions", 0),
                "review_status": _review_status(reviews or [], pr),
                "checks": await self._checks(owner, repo, sha),
                "mergeable": _mergeable(pr),
            }
        )
        return item

    async def _checks(self, owner: str, repo: str, sha: str) -> dict:
        """The head commit's check runs and commit statuses, summed up."""
        if not sha:
            return {"state": "none"}
        try:
            runs = await self._request(
                "GET", f"/repos/{owner}/{repo}/commits/{sha}/check-runs", params={"per_page": PAGE}
            )
            status = await self._request(
                "GET", f"/repos/{owner}/{repo}/commits/{sha}/status", params={"per_page": PAGE}
            )
        except RefusedError:
            raise
        except GitHubError as e:
            return {"state": "unknown", "note": f"GitHub didn't give the checks: {e}"}
        passed, skipped = 0, 0
        failed: list[str] = []
        pending: list[str] = []
        for run in (runs or {}).get("check_runs") or []:
            name = str(run.get("name") or "")
            conclusion = run.get("conclusion")
            if run.get("status") != "completed":
                pending.append(name)
            elif conclusion in ("success", "neutral"):
                passed += 1
            elif conclusion == "skipped":
                skipped += 1
            else:
                failed.append(f"{name} ({conclusion})" if conclusion and conclusion != "failure" else name)
        for one in (status or {}).get("statuses") or []:
            name, state = str(one.get("context") or ""), one.get("state")
            if state == "success":
                passed += 1
            elif state == "pending":
                pending.append(name)
            else:
                failed.append(name)
        total = passed + skipped + len(failed) + len(pending)
        overall = "failing" if failed else "pending" if pending else "passing" if total else "none"
        return {"state": overall, "total": total, "passed": passed, "skipped": skipped, "failed": failed,
                "pending": pending}  # fmt: skip

    # Changing

    async def set_state(self, ref: str, state: str, reason: str = "") -> dict:
        """Closes (state "closed", with `reason` "completed" or "not_planned" for an issue) or reopens ("open") an
        issue or pull request."""
        owner, repo, number = parse_ref(ref)
        name = _ref(owner, repo, number)
        reason = reason.strip().casefold().replace(" ", "_")
        if reason and reason not in CLOSE_REASONS:
            raise GitHubError(f"{reason!r} isn't a reason to close it: say completed or not_planned.")
        found = await self._request("GET", f"/repos/{owner}/{repo}/issues/{number}", what=name)
        item = _brief(found)
        if item["state"] == "merged":
            raise GitHubError(f"{name} is merged: it can't be reopened or closed.")
        if item["state"] == state:
            return {"ref": name, "type": item["type"], "state": state, "changed": False, "link": item["link"]}
        if item["type"] == "pr":
            await self._request("PATCH", f"/repos/{owner}/{repo}/pulls/{number}", what=name, json={"state": state})
        else:
            body = {"state": state}
            if state == "closed":
                body["state_reason"] = reason or "completed"
            await self._request("PATCH", f"/repos/{owner}/{repo}/issues/{number}", what=name, json=body)
        return {"ref": name, "type": item["type"], "from": item["state"], "state": state, "changed": True,
                "link": item["link"]}  # fmt: skip

    async def comment(self, ref: str, text: str) -> dict:
        owner, repo, number = parse_ref(ref)
        if not text.strip():
            raise GitHubError("The comment is empty.")
        made = await self._request(
            "POST",
            f"/repos/{owner}/{repo}/issues/{number}/comments",
            what=_ref(owner, repo, number),
            json={"body": text},
        )
        return {"ref": _ref(owner, repo, number), "comment_id": made.get("id"), "link": made.get("html_url") or ""}

    async def assign(self, ref: str, add: list[str], remove: list[str]) -> dict:
        """Adds and removes assignees by login ("me" for the user). Raises GitHubError, changing nothing, when someone
        to add can't be assigned there."""
        owner, repo, number = parse_ref(ref)
        name = _ref(owner, repo, number)
        adding, removing = await self._logins(add), await self._logins(remove)
        if not adding and not removing:
            raise GitHubError("Say who to assign or unassign: a GitHub login, or me.")
        cannot = []
        for login in adding:
            try:
                await self._request("GET", f"/repos/{owner}/{repo}/assignees/{login}")
            except NotFoundError:
                cannot.append(login)
        if cannot:
            raise GitHubError(
                f"{', '.join(cannot)} can't be assigned in {owner}/{repo} (only its collaborators, and people who"
                " took part in an issue, can). Nothing was changed."
            )
        path = f"/repos/{owner}/{repo}/issues/{number}/assignees"
        found = None
        if adding:
            found = await self._request("POST", path, what=name, json={"assignees": adding})
        if removing:
            found = await self._request("DELETE", path, what=name, json={"assignees": removing})
        assignees = [_login(u) for u in (found or {}).get("assignees") or []]
        return {"ref": name, "assignees": assignees, "link": (found or {}).get("html_url") or ""}

    async def _logins(self, people: list[str]) -> list[str]:
        logins: list[str] = []
        for person in people:
            login = person.strip().removeprefix("@")
            if not login:
                continue
            if login.casefold() in ME:
                login = _login(await self.me())
            elif not _LOGIN.match(login):
                raise GitHubError(f"{person!r} isn't a GitHub login (such as octocat).")
            if login.casefold() not in {x.casefold() for x in logins}:
                logins.append(login)
        return logins


def _repo_of(item: dict) -> str:
    url = str(item.get("repository_url") or "")
    if "/repos/" in url:
        return url.split("/repos/", 1)[1]
    html = str(item.get("html_url") or "").removeprefix(WEB + "/")
    return "/".join(html.split("/")[:2])


def _brief(item: dict) -> dict:
    pr = item.get("pull_request")
    repo = _repo_of(item)
    state = item.get("state") or ""
    if isinstance(pr, dict) and pr.get("merged_at"):
        state = "merged"
    brief = {
        "ref": f"{repo}#{item.get('number')}",
        "title": item.get("title") or "",
        "type": "pr" if pr else "issue",
        "state": state,
        "repo": repo,
        "author": _login(item.get("user")),
        "assignees": [_login(u) for u in item.get("assignees") or []],
        "labels": _labels(item),
        "comments": item.get("comments", 0),
        "created": item.get("created_at") or "",
        "updated": item.get("updated_at") or "",
        "link": item.get("html_url") or "",
    }
    if pr:
        brief["draft"] = bool(item.get("draft"))
    return brief


def _rollup(pr: dict) -> dict:
    """The latest commit's checks summed up by GitHub; empty when it has none."""
    commits = (pr.get("commits") or {}).get("nodes") or []
    return ((commits[-1] or {}).get("commit") or {}).get("statusCheckRollup") or {} if commits else {}


def _failed_contexts(rollup: dict) -> list[dict]:
    checks = [check for check in (rollup.get("contexts") or {}).get("nodes") or [] if check]
    return [c for c in checks if str(c.get("conclusion") or c.get("state") or "") not in _PASSED | _UNFINISHED]


def _thread(thread: dict) -> dict:
    """A review comment on the code and its answers, oldest first."""
    said = (thread.get("comments") or {}).get("nodes") or []
    return {
        "path": thread.get("path") or "",
        "line": thread.get("line"),
        "outdated": bool(thread.get("isOutdated")),
        "comments": [{"author": _login(c.get("author")), "body": _words(c)} for c in said if c],
    }


def _by_people(found: dict | None) -> list[dict]:
    """What people wrote; bots' summaries are left out, as what they found is in their review comments."""
    said = [c for c in (found or {}).get("nodes") or [] if c and not _is_bot(c)]
    return [{"author": _login(c.get("author")), "body": _words(c)} for c in said if _words(c)]


def _is_bot(comment: dict) -> bool:
    return (comment.get("author") or {}).get("__typename") == "Bot"


def _words(comment: dict) -> str:
    """A comment's text without its hidden HTML comments, and a bot's without its folded parts (its settings, its
    prompts for other agents) and its badges' images."""
    text = re.sub(r"<!--.*?-->", "", str(comment.get("body") or ""), flags=re.S)
    if _is_bot(comment):
        inner, folds = re.compile(r"<details>(?:(?!<details>).)*?</details>", re.S), 1
        while folds:
            text, folds = inner.subn("", text)
        text = re.sub(r"<picture>.*?</picture>\s*|<img [^>]*>\s*", "", text, flags=re.S)
    text = re.sub(r"\n\s*\n\s*", "\n\n", text).strip()
    return text if len(text) <= _COMMENT_MAX else text[:_COMMENT_MAX].rstrip() + "…"


def _failed(rollup: dict) -> list[str]:
    names = [str(check.get("name") or check.get("context") or "") for check in _failed_contexts(rollup)]
    return list(dict.fromkeys(name for name in names if name))


def _decision(pr: dict) -> str:
    """GitHub's review decision; it gives none where the branch needs no review, so then what the reviews say."""
    if pr.get("reviewDecision"):
        return str(pr["reviewDecision"]).lower().replace("_", " ")
    said = {r.get("state") for r in (pr.get("latestOpinionatedReviews") or {}).get("nodes") or [] if r}
    if "CHANGES_REQUESTED" in said:
        return "changes requested"
    return "approved" if "APPROVED" in said else "no reviews"


def _open_pr(pr: dict, failed: dict[str, list[str]]) -> dict:
    repository, rollup = pr.get("repository") or {}, _rollup(pr)
    repo = repository.get("nameWithOwner") or ""
    return {
        "ref": f"{repo}#{pr.get('number')}",
        "title": pr.get("title") or "",
        "author": _login(pr.get("author")),
        "draft": bool(pr.get("isDraft")),
        "branch": pr.get("headRefName") or "",
        "base": pr.get("baseRefName") or "",
        "default_branch": (repository.get("defaultBranchRef") or {}).get("name") or "",
        "review": _decision(pr),
        "checks": _CHECK_STATES.get(rollup.get("state") or "", "none"),
        "failed_checks": failed.get(rollup.get("id") or "", []),
        # None while GitHub doesn't know.
        "conflicts": _CONFLICTS.get(pr.get("mergeable") or ""),
        "unresolved_comments": sum(
            not t.get("isResolved") for t in (pr.get("reviewThreads") or {}).get("nodes") or [] if t
        ),
        "created": pr.get("createdAt") or "",
        "updated": pr.get("updatedAt") or "",
        "link": pr.get("url") or "",
    }


def _review_status(reviews: list[dict], pr: dict) -> dict:
    """Each reviewer's latest say (an approval or changes asked for; a dismissal takes it back; a comment counts only
    when they said nothing else), who's still asked to review, and what that adds up to."""
    latest: dict[str, str] = {}
    for review in reviews:  # oldest first
        who, state = _login(review.get("user")), review.get("state")
        if not who or state == "PENDING":
            continue
        if state in ("APPROVED", "CHANGES_REQUESTED"):
            latest[who] = state
        elif state == "DISMISSED":
            latest.pop(who, None)
        elif state == "COMMENTED":
            latest.setdefault(who, state)
    approved = [w for w, s in latest.items() if s == "APPROVED"]
    changes = [w for w, s in latest.items() if s == "CHANGES_REQUESTED"]
    commented = [w for w, s in latest.items() if s == "COMMENTED"]
    requested = [_login(u) for u in pr.get("requested_reviewers") or []]
    requested += [f"team {t.get('slug') or t.get('name')}" for t in pr.get("requested_teams") or []]
    if changes:
        decision = "changes requested"
    elif approved:
        decision = "approved"
    elif requested:
        decision = "review required"
    else:
        decision = "no reviews"
    return {"decision": decision, "approved_by": approved, "changes_requested_by": changes,
            "commented_by": commented, "awaiting": requested}  # fmt: skip


def _mergeable(pr: dict) -> dict:
    if pr.get("merged"):
        return {"mergeable": "merged", "state": "merged"}
    if pr.get("state") == "closed":
        return {"mergeable": "closed", "state": "closed"}
    state = str(pr.get("mergeable_state") or "unknown")
    value = pr.get("mergeable")
    if value is None:
        said = "unknown: GitHub is still working it out, ask again in a moment"
    elif value:
        said = {
            "clean": "yes",
            "blocked": "blocked: needs approvals or checks the branch's rules require",
            "behind": "yes, but the branch is behind its base",
            "unstable": "yes, but some checks aren't passing",
            "draft": "not while it's a draft",
            "has_hooks": "yes",
        }.get(state, "yes")
    else:
        said = "no: it has conflicts with its base" if state == "dirty" else f"no ({state})"
    return {"mergeable": said, "state": state}


def _error(response: httpx.Response, credentials: Credentials, what: str) -> GitHubError:
    detail = ""
    try:
        body = response.json()
        messages = [str(body.get("message") or "")]
        for e in body.get("errors") or []:
            messages.append(str(e.get("message") or e.get("code") or "") if isinstance(e, dict) else str(e))
        detail = " ".join(m for m in messages if m).strip()
    except (ValueError, AttributeError):
        pass
    status = response.status_code
    if status == 401:
        if credentials.source == TOKEN:
            return RefusedError(
                "GitHub refused the token in the github plugin's settings: it may be wrong, expired or revoked. Create"
                " another at github.com/settings/tokens and enter it in Plugins, or empty it to use the GitHub CLI's"
                " login."
            )
        return RefusedError(
            "GitHub refused the GitHub CLI's login: run `gh auth login` again in a terminal, or enter a personal access"
            " token in the github plugin's settings."
        )
    if status in (403, 429) and (
        response.headers.get("x-ratelimit-remaining") == "0" or "rate limit" in detail.casefold() or status == 429
    ):
        reset = response.headers.get("x-ratelimit-reset", "")
        when = ""
        if reset.isdigit():
            when = f" It resets at {datetime.fromtimestamp(int(reset), UTC):%H:%M} UTC."
        return GitHubError(f"GitHub is limiting your account's requests right now; try again later.{when}")
    if status == 403:
        return GitHubError(f"GitHub doesn't let {credentials.described} do that. {detail}".strip())
    if status == 404:
        there = f" at {what}" if what else " there"
        return NotFoundError(
            f"GitHub found nothing{there}, or {credentials.described} can't see it: check the owner, repository"
            " and number."
        )
    if status == 410:
        return GitHubError(f"That's gone from GitHub (deleted, or issues are turned off there). {detail}".strip())
    if status >= 500:
        return GitHubError(f"GitHub answered with an error ({status}); try again later.")
    return GitHubError(detail or f"GitHub refused the request ({status}).")

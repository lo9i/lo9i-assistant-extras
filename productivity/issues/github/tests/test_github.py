import pytest
from conftest import REPO

from lo9i_github import github
from lo9i_github.errors import GitHubError, NotFoundError, RefusedError


def test_refs_from_owner_repo_number_and_links():
    assert github.parse_ref("acme/app#12") == ("acme", "app", 12)
    assert github.parse_ref(" acme/my.app # 12 ") == ("acme", "my.app", 12)
    assert github.parse_ref("https://github.com/acme/app/pull/7/files") == ("acme", "app", 7)
    assert github.parse_ref("github.com/acme/app/issues/3#issuecomment-1") == ("acme", "app", 3)
    for bad in ("acme/app", "#12", "app#12", "https://gitlab.com/acme/app/issues/1"):
        with pytest.raises(GitHubError, match="isn't an issue or pull request"):
            github.parse_ref(bad)


def test_repo_names():
    assert github.repo_name("https://github.com/acme/app.git") == "acme/app"
    with pytest.raises(GitHubError):
        github.repo_name("acme app")


async def test_search_gives_brief_items(client, fake):
    found = await client.search("is:issue assignee:@me", limit=5, sort="updated")
    assert found[0] == {
        "ref": f"{REPO}#1",
        "title": "Login fails",
        "type": "issue",
        "state": "open",
        "repo": REPO,
        "author": "ana",
        "assignees": ["me-dev"],
        "labels": ["bug"],
        "comments": 0,
        "created": "2026-12-01T10:00:00Z",
        "updated": "2026-12-14T10:00:00Z",
        "link": f"https://github.com/{REPO}/issues/1",
    }
    assert found[1]["type"] == "pr" and found[1]["draft"] is False
    method, path, params, _ = fake.requests[0]
    assert (method, path) == ("GET", "/search/issues")
    assert params == {"q": "is:issue assignee:@me", "per_page": "5", "sort": "updated", "order": "desc"}


async def test_search_caps_the_limit_and_githubs_own_error_reaches_the_user(client, fake):
    await client.search("is:pr", limit=500)
    assert fake.requests[-1][2]["per_page"] == "100"
    with pytest.raises(GitHubError, match="Validation Failed bad: no"):
        await client.search("is:issue bad:x")


async def test_refused_credentials_say_where_to_fix_them(client, gh_client, fake):
    fake.tokens = set()
    with pytest.raises(RefusedError, match=r"token in the github plugin's settings.*settings/tokens"):
        await client.me()
    with pytest.raises(RefusedError, match="gh auth login"):
        await gh_client.me()


async def test_an_issue_with_its_last_five_comments_oldest_first(client, fake):
    found = await client.issue(f"{REPO}#1")
    assert found["body"] == "Body of 1" and found["comments_total"] == 7
    assert [c["body"] for c in found["recent_comments"]] == [f"comment {i}" for i in range(3, 8)]
    assert found["recent_comments"][0]["author"] == "user3"
    pages = [r[2]["page"] for r in fake.requests if r[1].endswith("/comments")]
    assert pages == ["2", "1"]


async def test_a_missing_issue(client):
    with pytest.raises(NotFoundError, match=f"nothing at {REPO}#9"):
        await client.issue(f"{REPO}#9")


async def test_a_pull_request_with_reviews_checks_and_mergeability(client):
    pr = await client.pull_request(f"https://github.com/{REPO}/pull/2")
    assert pr["type"] == "pr" and pr["head"] == "ana:fix-login" and pr["base"] == "main"
    assert pr["review_status"] == {
        "decision": "approved",
        "approved_by": ["ana"],
        "changes_requested_by": [],
        "commented_by": ["bob"],
        "awaiting": ["dee", "team core"],
    }
    assert pr["checks"] == {
        "state": "failing",
        "total": 5,
        "passed": 2,
        "skipped": 1,
        "failed": ["lint"],
        "pending": ["e2e"],
    }
    assert pr["mergeable"] == {"mergeable": "yes, but some checks aren't passing", "state": "unstable"}


async def test_changes_requested_wins_and_mergeable_may_be_unknown(client, fake):
    fake.reviews.append({"user": {"login": "bob"}, "state": "CHANGES_REQUESTED"})
    fake.mergeable = None
    pr = await client.pull_request(f"{REPO}#2")
    assert pr["review_status"]["decision"] == "changes requested"
    assert pr["mergeable"]["mergeable"].startswith("unknown")


async def test_checks_it_cant_read_dont_fail_the_pull_request(client, fake):
    fake.checks_status = 403
    pr = await client.pull_request(f"{REPO}#2")
    assert pr["checks"]["state"] == "unknown" and "not accessible" in pr["checks"]["note"]


async def test_get_pr_on_an_issue_says_so(client):
    with pytest.raises(GitHubError, match="is an issue, not a pull request"):
        await client.pull_request(f"{REPO}#1")


async def test_close_an_issue_with_a_reason_and_reopen_it(client, fake):
    closed = await client.set_state(f"{REPO}#1", "closed", "not planned")
    assert closed["from"] == "open" and closed["state"] == "closed" and closed["changed"]
    assert ("PATCH", f"/repos/{REPO}/issues/1", {}, {"state": "closed", "state_reason": "not_planned"}) in fake.requests
    again = await client.set_state(f"{REPO}#1", "closed")
    assert again["changed"] is False
    reopened = await client.set_state(f"{REPO}#1", "open")
    assert reopened["state"] == "open" and fake.items[1]["state"] == "open"
    with pytest.raises(GitHubError, match="isn't a reason"):
        await client.set_state(f"{REPO}#1", "closed", "because")


async def test_close_a_pull_request_through_pulls_and_never_a_merged_one(client, fake):
    await client.set_state(f"{REPO}#2", "closed")
    assert ("PATCH", f"/repos/{REPO}/pulls/2", {}, {"state": "closed"}) in fake.requests
    with pytest.raises(GitHubError, match="is merged"):
        await client.set_state(f"{REPO}#3", "open")


async def test_a_comment(client, fake):
    made = await client.comment(f"{REPO}#1", "**Fixed** in #2")
    assert made == {"ref": f"{REPO}#1", "comment_id": 99, "link": f"https://github.com/{REPO}/issues/1#issuecomment-99"}
    assert fake.requests[-1][3] == {"body": "**Fixed** in #2"}
    with pytest.raises(GitHubError, match="empty"):
        await client.comment(f"{REPO}#1", "  ")


async def test_assign_me_and_others_and_unassign(client, fake):
    done = await client.assign(f"{REPO}#1", ["@bob", "me"], ["me-dev"])
    assert done["assignees"] == ["bob"]
    post = next(r for r in fake.requests if r[0] == "POST" and r[1].endswith("/assignees"))
    assert post[3] == {"assignees": ["bob", "me-dev"]}


async def test_someone_who_cant_be_assigned_changes_nothing(client, fake):
    with pytest.raises(GitHubError, match=r"zoe can't be assigned in acme/app.*Nothing was changed"):
        await client.assign(f"{REPO}#1", ["zoe", "bob"], [])
    assert not [r for r in fake.requests if r[0] in ("POST", "DELETE")]
    with pytest.raises(GitHubError, match="Say who"):
        await client.assign(f"{REPO}#1", [" "], [])
    with pytest.raises(GitHubError, match="isn't a GitHub login"):
        await client.assign(f"{REPO}#1", ["Ana García"], [])


def _open_pr(number: int, review: str | None, checks: str | None, opinions: tuple[str, ...] = ()) -> dict:
    rollup = {"id": f"R{number}", "state": checks} if checks else None
    return {
        "id": f"P{number}",
        "number": number,
        "title": f"PR {number}",
        "url": f"https://github.com/{REPO}/pull/{number}",
        "isDraft": False,
        "createdAt": "2026-12-01T10:00:00Z",
        "updatedAt": "2026-12-14T10:00:00Z",
        "headRefName": "fix-login",
        "baseRefName": "dev",
        "reviewDecision": review,
        "mergeable": "MERGEABLE",
        "author": {"login": "ana"},
        "repository": {"nameWithOwner": REPO, "defaultBranchRef": {"name": "main"}},
        "latestOpinionatedReviews": {"nodes": [{"state": state} for state in opinions]},
        "reviewThreads": {"nodes": [{"isResolved": True}, {"isResolved": False}]},
        "commits": {"nodes": [{"commit": {"statusCheckRollup": rollup}}]},
    }


async def test_open_pull_requests_with_their_reviews_and_checks_in_two_requests(client, fake):
    fake.open_prs = [
        _open_pr(1, "APPROVED", "FAILURE"),
        _open_pr(2, "CHANGES_REQUESTED", "ERROR"),
        _open_pr(3, "REVIEW_REQUIRED", "PENDING"),
        _open_pr(4, None, "SUCCESS", ("APPROVED",)),
        _open_pr(5, None, None, ("APPROVED", "CHANGES_REQUESTED")),
        _open_pr(6, None, None),
    ]
    fake.rollups = {
        "R1": [
            {"name": "build", "conclusion": "SUCCESS"},
            {"name": "docs", "conclusion": "SKIPPED"},
            {"name": "e2e", "conclusion": None},
            {"name": "lint", "conclusion": "FAILURE"},
            {"name": "lint", "conclusion": "FAILURE"},
            {"name": "slow", "conclusion": "TIMED_OUT"},
        ],
        "R2": [{"context": "ci/legacy", "state": "ERROR"}, {"context": "ci/new", "state": "PENDING"}],
    }
    found = await client.open_prs(REPO, limit=50)
    assert [(pr["review"], pr["checks"], pr["failed_checks"]) for pr in found] == [
        ("approved", "failing", ["lint", "slow"]),
        ("changes requested", "failing", ["ci/legacy"]),
        ("review required", "pending", []),
        ("approved", "passing", []),
        ("changes requested", "none", []),
        ("no reviews", "none", []),
    ]
    assert found[0]["ref"] == f"{REPO}#1" and found[0]["author"] == "ana"
    assert found[0]["unresolved_comments"] == 1 and found[0]["base"] == "dev"
    assert found[0]["default_branch"] == "main" and found[0]["branch"] == "fix-login"
    assert [r[1] for r in fake.requests] == ["/graphql", "/graphql"]
    assert fake.requests[1][3]["variables"] == {"ids": ["R1", "R2"]}


async def test_open_pull_requests_with_none_failing_take_one_request(client, fake):
    fake.open_prs = [_open_pr(1, "APPROVED", "SUCCESS")]
    # Part of it refused: what came is still listed.
    fake.graphql_errors = [{"message": "Resource not accessible"}]
    assert len(await client.open_prs(REPO)) == 1 and len(fake.requests) == 1


async def test_open_pull_requests_conflicts_are_asked_again_while_github_works_them_out(client, fake, monkeypatch):
    monkeypatch.setattr(github, "_MERGEABLE_WAITS", (0, 0))
    fake.open_prs = [
        _open_pr(n, "APPROVED", "SUCCESS") | {"mergeable": said}
        for n, said in enumerate(("CONFLICTING", "MERGEABLE", "UNKNOWN", "UNKNOWN", "UNKNOWN"))
    ]
    fake.mergeables = [
        {"P2": "CONFLICTING", "P3": "UNKNOWN", "P4": "UNKNOWN"},
        {"P3": "MERGEABLE", "P4": "UNKNOWN"},
    ]
    # Still unknown after the last time: said so, not taken as either.
    assert [pr["conflicts"] for pr in await client.open_prs(REPO)] == [True, False, True, False, None]
    asked = [r[3]["variables"].get("ids") for r in fake.requests]
    assert asked == [None, ["P2", "P3", "P4"], ["P3", "P4"]]


async def test_open_pull_requests_github_gives_nothing_for_say_why(client, fake):
    fake.open_prs, fake.graphql_errors = None, [{"message": "API rate limit exceeded"}]
    with pytest.raises(GitHubError, match="rate limit"):
        await client.open_prs(REPO)


async def test_a_pull_requests_feedback_says_its_conflicts_once_github_knows(client, fake, monkeypatch):
    monkeypatch.setattr(github, "_MERGEABLE_WAITS", (0, 0))
    fake.feedback = {"id": "P2", "baseRefName": "main", "mergeable": "UNKNOWN"}
    fake.mergeables = [{"P2": "CONFLICTING"}]
    assert (await client.feedback(f"{REPO}#2"))["conflicts"] is True and len(fake.requests) == 2


async def test_a_pull_requests_feedback_in_one_request(client, fake):
    ana, bot = {"__typename": "User", "login": "ana"}, {"__typename": "Bot", "login": "rabbit"}
    folded = "<picture><img src='b.svg'></picture> Defer it.<!-- id --><details>a<details>b</details>c</details>"
    fake.feedback = {
        "title": "Fix login",
        "url": f"https://github.com/{REPO}/pull/2",
        "headRefName": "fix-login",
        "baseRefName": "main",
        "reviewDecision": "CHANGES_REQUESTED",
        "latestOpinionatedReviews": {"nodes": [{"state": "CHANGES_REQUESTED", "author": bot}]},
        "reviews": {"nodes": [{"body": "A summary", "author": bot}, {"body": "", "author": ana}]},
        "comments": {"nodes": [{"body": "Add a test", "author": ana}, {"body": "Scan passed", "author": bot}]},
        "reviewThreads": {
            "nodes": [
                {"isResolved": True, "path": "old.py", "line": 1, "comments": {"nodes": []}},
                {
                    "isResolved": False,
                    "isOutdated": False,
                    "path": "app.py",
                    "line": 42,
                    "comments": {"nodes": [{"body": folded, "author": bot}, {"body": "x" * 4000, "author": ana}]},
                },
            ]
        },
        "commits": {
            "nodes": [
                {
                    "commit": {
                        "statusCheckRollup": {
                            "contexts": {
                                "nodes": [
                                    {"name": "lint", "conclusion": "FAILURE", "detailsUrl": "https://ci/1"},
                                    {"name": "build", "conclusion": "SUCCESS", "detailsUrl": "https://ci/2"},
                                ]
                            }
                        }
                    }
                }
            ]
        },
    }
    found = await client.feedback(f"{REPO}#2")
    assert (found["branch"], found["base"], found["changes_requested_by"]) == ("fix-login", "main", ["rabbit"])
    [thread] = found["review_comments"]
    assert (thread["path"], thread["line"]) == ("app.py", 42)
    # Without what's hidden or folded, and cut when it's long.
    assert thread["comments"][0] == {"author": "rabbit", "body": "Defer it."}
    assert len(thread["comments"][1]["body"]) == 3001
    assert found["comments"] == [{"author": "ana", "body": "Add a test"}]
    assert found["failed_checks"] == [{"name": "lint", "link": "https://ci/1"}]
    assert len(fake.requests) == 1
    fake.feedback = None
    with pytest.raises(NotFoundError):
        await client.feedback(f"{REPO}#2")

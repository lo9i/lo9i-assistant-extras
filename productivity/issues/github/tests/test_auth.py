import pytest
from conftest import GH_TOKEN

from lo9i_github import auth
from lo9i_github.auth import GH, TOKEN
from lo9i_github.errors import GitHubError


async def test_a_token_from_the_settings_wins_and_gh_isnt_run(monkeypatch, gh):
    monkeypatch.setenv("GITHUB_TOKEN", "  ghp_mine ")
    found = await auth.credentials()
    assert (found.token, found.source) == ("ghp_mine", TOKEN)
    assert gh.calls == []


async def test_without_a_token_it_takes_ghs_login(monkeypatch, gh):
    monkeypatch.setenv("GITHUB_TOKEN", "")
    found = await auth.credentials()
    assert (found.token, found.source) == (GH_TOKEN, GH)
    assert gh.calls == [("auth", "token", "--hostname", "github.com")]


async def test_gh_not_logged_in_says_how_to_fix_it(gh):
    gh.logged_in = False
    with pytest.raises(GitHubError, match=r"isn't logged in.*gh auth login.*token"):
        await auth.credentials()


async def test_neither_gh_nor_a_token(gh):
    gh.installed = False
    with pytest.raises(GitHubError, match=r"isn't installed.*cli\.github\.com.*token"):
        await auth.credentials()


async def test_gh_timing_out_is_an_error_too(monkeypatch, gh):
    async def slow(*args):
        raise TimeoutError

    monkeypatch.setattr(auth, "run_gh", slow)
    with pytest.raises(GitHubError, match="didn't give its login"):
        await auth.credentials()


def test_gh_is_found_outside_the_daemons_path(monkeypatch, tmp_path):
    place = tmp_path / "bin"
    place.mkdir()
    gh = place / "gh"
    gh.write_text("#!/bin/sh\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", "/nonexistent")
    monkeypatch.setattr(auth, "PLACES", (str(place),))
    assert auth.find_gh() == str(gh)


async def test_run_gh_leaves_out_an_empty_token_variable(monkeypatch, tmp_path):
    script = tmp_path / "gh"
    script.write_text('#!/bin/sh\necho "args=$* token=${GITHUB_TOKEN-unset} gh=${GH_TOKEN-unset}"\n')
    script.chmod(0o755)
    monkeypatch.setenv("GITHUB_TOKEN", "")
    monkeypatch.setenv("GH_TOKEN", "")
    code, out, _ = await auth.run_gh(str(script), "auth", "token")
    assert code == 0 and out.strip() == "args=auth token token=unset gh=unset"

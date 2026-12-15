"""Where the plugin's GitHub credentials come from: the personal access token the user entered in the plugin's settings
(GITHUB_TOKEN) when there is one; otherwise the GitHub CLI's login, through `gh auth token`. Raises GitHubError saying
how to fix it when neither works."""

import asyncio
import os
import shutil
from dataclasses import dataclass

from lo9i_github.errors import GitHubError

TOKEN_VARIABLE = "GITHUB_TOKEN"
HOST = "github.com"
# Where gh's installers put it, besides the PATH: a daemon started by a service manager has a PATH of its own.
PLACES = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/home/linuxbrew/.linuxbrew/bin", "/snap/bin")
GH_SECONDS = 15
# gh prints these instead of its stored login when they're set; an empty one from the plugin's settings must not count.
_GH_OVERRIDES = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")

TOKEN = "token"
GH = "gh"

NO_LOGIN = (
    "GitHub isn't set up: log in with the GitHub CLI (run `gh auth login` in a terminal), or enter a personal access"
    " token in the github plugin's settings (Plugins in the app)."
)


@dataclass(frozen=True)
class Credentials:
    token: str
    source: str  # TOKEN or GH

    @property
    def described(self) -> str:
        return "the token in the plugin's settings" if self.source == TOKEN else "the GitHub CLI's login"


def find_gh() -> str | None:
    path = os.pathsep.join([os.environ.get("PATH", ""), *PLACES])
    return shutil.which("gh", path=path)


async def run_gh(gh: str, *args: str) -> tuple[int, str, str]:
    """gh's exit code, stdout and stderr; raises TimeoutError when it takes longer than GH_SECONDS."""
    env = {k: v for k, v in os.environ.items() if k not in _GH_OVERRIDES}
    env.setdefault("GH_PROMPT_DISABLED", "1")
    proc = await asyncio.create_subprocess_exec(
        gh, *args, env=env, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=GH_SECONDS)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise
    return proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")


async def credentials() -> Credentials:
    """The token from the plugin's settings, or else gh's. Raises GitHubError when there's neither."""
    token = os.environ.get(TOKEN_VARIABLE, "").strip()
    if token:
        return Credentials(token, TOKEN)
    gh = find_gh()
    if gh is None:
        raise GitHubError(
            "GitHub isn't set up: the GitHub CLI (gh) isn't installed on this computer and there's no token in the"
            " github plugin's settings. Install gh (https://cli.github.com) and run `gh auth login`, or enter a"
            " personal access token in Plugins."
        )
    try:
        code, out, _ = await run_gh(gh, "auth", "token", "--hostname", HOST)
    except (TimeoutError, OSError) as e:
        raise GitHubError(f"The GitHub CLI didn't give its login ({e or 'it took too long'}). {NO_LOGIN}") from None
    token = out.strip()
    if code != 0 or not token:
        raise GitHubError(
            "The GitHub CLI isn't logged in to github.com: run `gh auth login` in a terminal, or enter a personal"
            " access token in the github plugin's settings (Plugins in the app)."
        )
    return Credentials(token, GH)

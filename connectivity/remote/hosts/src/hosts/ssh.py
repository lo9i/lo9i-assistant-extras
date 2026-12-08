"""Running commands on a host with the system's ssh, with the host's details from the plugin's list (connect.py),
and the user's keys, agent and known hosts as in their own terminal. Commands go to the host's `sh`, whatever its
login shell is.
"""

import asyncio
import os
import shlex
from dataclasses import dataclass
from typing import Protocol

from . import connect
from .errors import ConnectError

# ssh exits with this when it couldn't connect or lost the connection.
SSH_FAILED = 255
# What `run` reports when the command didn't end in time.
TIMED_OUT = -1
# A command that runs on its own never waits for an answer (connect.py's `unattended`): it fails instead.
_BATCH = ("-T", "-o", "ConnectTimeout=5")
# A terminal's connection notices a dead network within half a minute, so the page can reconnect.
_TERMINAL = ("-tt", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=3")
# What ssh says when it fails, in plain words. The first one found in its message is used.
_PROBLEMS = (
    ("could not resolve hostname", "its address couldn't be found. Is it on this network?"),
    ("timed out", "it didn't answer. It may be off, asleep or on another network."),
    ("no route to host", "there's no network path to it from here."),
    ("network is unreachable", "there's no network path to it from here."),
    ("connection refused", "it refused the connection. Is its SSH server running?"),
    ("identification has changed", "its host key changed: it isn't the one saved for it in ~/.ssh/known_hosts. If it was reinstalled, remove the old key from known_hosts."),
    ("host key verification failed", "its host key isn't the one saved for it in ~/.ssh/known_hosts, or none is saved."),
    ("permission denied", "sign-in was refused: it didn't accept this computer's SSH key, or the host's password."),
    ("too many authentication failures", "sign-in was refused: it didn't accept this computer's SSH key, or the host's password."),
    ("connection closed", "it closed the connection."),
    ("closed by remote host", "it closed the connection."),
    ("connection reset", "the connection was cut."),
    ("broken pipe", "the connection was cut."),
)
# What ssh says when the host itself didn't answer: it's down, or not on this network. Anything else means it
# answered (it's up) but the connection or sign-in failed.
_DOWN = ("could not resolve hostname", "timed out", "no route to host", "network is unreachable")
# Problems trying again won't fix: the user has to do something first.
_LASTING = ("host key verification failed", "identification has changed", "permission denied", "too many auth")


@dataclass(frozen=True)
class Result:
    code: int
    out: str
    err: str


class Ssh(Protocol):
    async def run(self, host: str, script: str, *args: str, timeout: float = 30) -> Result:
        """Runs `script` with `sh` on the host, with `args` as its $1, $2..."""
        ...


class OpenSsh:
    async def run(self, host: str, script: str, *args: str, timeout: float = 30) -> Result:
        try:
            async with connect.session(host) as c:
                return await _run(c, host, script, args, timeout)
        except ConnectError as e:
            return Result(SSH_FAILED, "", str(e))


async def _run(c: connect.Connection, host: str, script: str, args: tuple[str, ...], timeout: float) -> Result:
    """ssh with the connection's options and environment, while its config is there."""
    process = await asyncio.create_subprocess_exec(
        "ssh", *c.options, *c.unattended, *_BATCH, "--", host, remote(script, *args),
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        env=os.environ | c.env,
    )  # fmt: skip
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout)
    except TimeoutError:
        process.kill()
        await process.wait()
        return Result(TIMED_OUT, "", "")
    return Result(process.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace"))


def remote(script: str, *args: str) -> str:
    """The command line for the host's login shell: `sh -c` with the script and its arguments, quoted, so
    nothing in them is read by that shell."""
    return " ".join(["sh", "-c", shlex.quote(script), "sh", *(shlex.quote(a) for a in args)])


def terminal_command(host: str, script: str, options: list[str]) -> list[str]:
    """ssh in a terminal of its own, for a person: it may ask for a key's passphrase there. `options`: the
    connection's (connect.py)."""
    return ["ssh", *options, *_TERMINAL, "--", host, remote(script)]


def problem(err: str, otherwise: str | None = None) -> str:
    """Why ssh failed, in plain words, from what it wrote: `otherwise` if it's none of the usual problems,
    or its last line."""
    lowered = err.lower()
    for found, said in _PROBLEMS:
        if found in lowered:
            return said
    if otherwise is not None:
        return otherwise
    lines = [line.strip() for line in err.splitlines() if line.strip()]
    return lines[-1] if lines else "the connection failed."


def down(err: str) -> bool:
    """Whether the host didn't answer at all, as opposed to answering and refusing or failing the sign-in."""
    lowered = err.lower()
    return any(found in lowered for found in _DOWN)


def lasting(err: str) -> bool:
    """Whether trying again won't help until the user changes something (a key, a host key)."""
    lowered = err.lower()
    return any(found in lowered for found in _LASTING)

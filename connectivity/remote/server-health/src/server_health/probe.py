"""What a host says about itself: one ssh connection per check, which runs SCRIPT with the host's `sh` and reads its
`key=value` lines. ssh is the system's, with the user's ~/.ssh/config, keys and agent (server.yaml's ssh_agent), so a
host is named as in the user's terminal (`ssh sigsegv`). Nothing on the host is changed."""

import asyncio
import os
import shlex
from dataclasses import dataclass, field

# Read-only. In the C locale, so numbers come with a decimal point whatever the host's language. Apache and MySQL
# are looked for under their usual service names; one the host doesn't have says nothing.
SCRIPT = r"""
export LC_ALL=C
echo "cores=$(nproc 2>/dev/null || grep -c ^processor /proc/cpuinfo)"
echo "load=$(cut -d' ' -f1-3 /proc/loadavg)"
echo "uptime=$(cut -d' ' -f1 /proc/uptime)"
awk '/^MemTotal:/ {print "mem_total="$2} /^MemAvailable:/ {print "mem_available="$2}' /proc/meminfo
df -P -x tmpfs -x devtmpfs -x squashfs -x overlay -x efivarfs 2>/dev/null | awk 'NR > 1 {print "disk="$5" "$6}'
unit() { systemctl list-unit-files "$1.service" 2>/dev/null | grep -q "^$1\.service"; }
for s in apache2 httpd; do
  if unit "$s"; then
    echo "apache=$s $(systemctl is-active "$s")"
    command -v curl >/dev/null && echo "apache_http=$(curl -s -o /dev/null -m 5 -w '%{http_code}' http://127.0.0.1/)"
    { apache2ctl -S || apachectl -S || httpd -S; } 2>/dev/null \
      | sed -n 's/^ *port \([0-9]*\) namevhost \([^ ]*\).*/vhost=\1 \2/p'
    break
  fi
done
for s in mysql mariadb mysqld; do
  if unit "$s"; then
    echo "mysql=$s $(systemctl is-active "$s")"
    echo "mysql_ping=$(mysqladmin ping 2>&1 | tail -n 1)"
    mysql -NBe "SHOW GLOBAL STATUS WHERE Variable_name IN ('Threads_connected', 'Slow_queries');
                SHOW GLOBAL VARIABLES LIKE 'max_connections'" 2>/dev/null \
      | awk '{print "mysql_" tolower($1) "=" $2}'
    break
  fi
done
"""

SSH_OPTIONS = ("-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=10")
TIMEOUT = 60.0
# What ssh says when it fails, in plain words; the first one found in its message is used.
_PROBLEMS = (
    ("could not resolve hostname", "its address couldn't be found"),
    ("timed out", "it didn't answer"),
    ("no route to host", "there's no network path to it"),
    ("network is unreachable", "there's no network path to it"),
    ("connection refused", "it refused the SSH connection"),
    ("host key verification failed", "its host key isn't the one in ~/.ssh/known_hosts"),
    ("permission denied", "it didn't accept this computer's SSH key"),
    ("connection closed", "it closed the connection"),
    ("connection reset", "the connection was cut"),
)


@dataclass
class Facts:
    """A host's answer, or why there is none (`error`)."""

    host: str
    error: str = ""
    # Whether it answered a ping when ssh failed; None when not asked.
    pings: bool | None = None
    values: dict[str, str] = field(default_factory=dict)
    # Lines that come more than once: disk (use% mount), vhost (port name).
    disks: list[tuple[float, str]] = field(default_factory=list)
    vhosts: list[tuple[int, str]] = field(default_factory=list)

    @property
    def reached(self) -> bool:
        return not self.error


def parse(host: str, out: str) -> Facts:
    facts = Facts(host)
    for line in out.splitlines():
        key, sep, value = line.partition("=")
        if not sep:
            continue
        value = value.strip()
        if key == "disk":
            used, _, mount = value.partition(" ")
            try:
                facts.disks.append((float(used.rstrip("%")), mount))
            except ValueError:
                continue
        elif key == "vhost":
            port, _, name = value.partition(" ")
            if port.isdigit() and name:
                facts.vhosts.append((int(port), name))
        else:
            facts.values[key] = value
    return facts


async def gather(host: str) -> Facts:
    """The host's facts; when ssh fails, why, and whether the host answers a ping."""
    code, out, err = await _ssh(host)
    if code == 0 and "cores=" in out:
        return parse(host, out)
    why = "the check didn't end within a minute" if code is None else problem(err)
    return Facts(host, error=why, pings=await ping(await address(host)))


async def _ssh(host: str) -> tuple[int | None, str, str]:
    process = await asyncio.create_subprocess_exec(
        "ssh", *SSH_OPTIONS, "--", host, "sh -c " + shlex.quote(SCRIPT),
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        env=os.environ,
    )  # fmt: skip
    try:
        out, err = await asyncio.wait_for(process.communicate(), TIMEOUT)
    except TimeoutError:
        process.kill()
        await process.wait()
        return None, "", ""
    return process.returncode, out.decode(errors="replace"), err.decode(errors="replace")


def problem(err: str) -> str:
    lowered = err.lower()
    for found, said in _PROBLEMS:
        if found in lowered:
            return said
    lines = [line.strip() for line in err.splitlines() if line.strip()]
    return lines[-1] if lines else "ssh failed"


async def address(host: str) -> str:
    """The address ~/.ssh/config gives the host (`ssh -G`), or its name."""
    try:
        process = await asyncio.create_subprocess_exec(
            "ssh", "-G", "--", host, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
        out, _ = await asyncio.wait_for(process.communicate(), 10)
    except (OSError, TimeoutError):
        return host
    for line in out.decode(errors="replace").splitlines():
        key, _, value = line.partition(" ")
        if key == "hostname" and value.strip():
            return value.strip()
    return host


async def ping(address: str) -> bool:
    """Whether it answers one of three pings within a few seconds."""
    try:
        process = await asyncio.create_subprocess_exec(
            "ping", "-c", "3", "-i", "0.5", "-W", "2000" if _is_mac() else "2", address,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )  # fmt: skip
        return await asyncio.wait_for(process.wait(), 15) == 0
    except (OSError, TimeoutError):
        return False


def _is_mac() -> bool:
    return os.uname().sysname == "Darwin"

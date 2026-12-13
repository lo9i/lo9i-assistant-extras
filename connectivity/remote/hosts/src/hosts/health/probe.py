"""What a host says about itself: one ssh connection per check, the plugin's own (ssh.py, with the host's details
from its list, connect.py), which runs SCRIPT with the host's `sh` and reads its `key=value` lines. Nothing on the
host is changed."""

import asyncio
import os
from dataclasses import dataclass, field

from ..ssh import TIMED_OUT, Ssh, problem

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

TIMEOUT = 60.0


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


async def gather(host: str, ssh: Ssh, address: str = "") -> Facts:
    """The host's facts; when ssh fails, why, and whether the host answers a ping (at `address`, its hostname)."""
    result = await ssh.run(host, SCRIPT, timeout=TIMEOUT)
    if result.code == 0 and "cores=" in result.out:
        return parse(host, result.out)
    why = "the check didn't end within a minute" if result.code == TIMED_OUT else problem(result.err).rstrip(".")
    return Facts(host, error=why, pings=await ping(address or host))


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

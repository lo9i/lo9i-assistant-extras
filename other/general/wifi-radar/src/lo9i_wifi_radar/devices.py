"""The devices on the network the Mac is on: who answers on its subnet, by IP, MAC, name and maker.

Found without root, in three ways at once, in a few seconds:

- A ping to every address of the subnet (the /24 around the Mac at most), many at a time: each one makes the Mac ask
  the network who has that address (ARP), so the kernel's ARP table then holds every device that answered it, even
  one that ignores pings. macOS shows that table only to a process with local network access: `arp` and the
  plugin's own Python see it empty, so the WiFi Radar helper app reads it (wifi.py, helper/main.swift).
- Bonjour, through macOS's own mDNSResponder (`dns-sd`): the names devices give themselves ("Ana's iPhone",
  "[LG] webOS TV"), from the service types home devices announce.
- Reverse DNS: the names the router's DHCP knows them by.

The maker comes from the MAC's first half (its OUI), looked up in a copy of the IEEE registry in data/oui.tsv.gz,
never online. A MAC with its "locally administered" bit set is a phone's or a computer's private (random) address,
with no maker. Device names are chosen by whoever owns the device: they're outside data."""

import asyncio
import contextlib
import gzip
import ipaddress
import re
import socket
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from functools import cache
from pathlib import Path

from lo9i_wifi_radar import wifi

_OUI = Path(__file__).parent / "data" / "oui.tsv.gz"
_PING = "/sbin/ping"
_ROUTE = "/sbin/route"
_IPCONFIG = "/usr/sbin/ipconfig"
_DNS_SD = "/usr/bin/dns-sd"
_SCUTIL = "/usr/sbin/scutil"
# The most addresses swept: a /24.
MAX_HOSTS = 254
_PINGS_AT_ONCE = 128
_PING_WAIT_MS = 400
_BROWSE_SECONDS = 2.5
_RESOLVE_SECONDS = 1.5
# What home devices announce over Bonjour, the ones naming a device best first.
BONJOUR_TYPES = (
    "_companion-link._tcp",
    "_airplay._tcp",
    "_raop._tcp",
    "_googlecast._tcp",
    "_device-info._tcp",
    "_hap._tcp",
    "_ipp._tcp",
    "_printer._tcp",
    "_pdl-datastream._tcp",
    "_scanner._tcp",
    "_spotify-connect._tcp",
    "_sonos._tcp",
    "_amzn-wplay._tcp",
    "_androidtvremote2._tcp",
    "_matter._tcp",
    "_smb._tcp",
    "_afpovertcp._tcp",
    "_ssh._tcp",
    "_workstation._tcp",
    "_http._tcp",
)


class DevicesError(Exception):
    pass


@dataclass
class Device:
    ip: str
    mac: str | None = None
    names: list[str] = field(default_factory=list)
    hostname: str | None = None
    vendor: str | None = None
    private_mac: bool = False
    router: bool = False
    this_mac: bool = False

    @property
    def name(self) -> str | None:
        return self.names[0] if self.names else self.hostname

    @property
    def other_names(self) -> list[str]:
        """Its other names, each once whatever its case."""
        seen = {(self.name or "").casefold()}
        others = []
        for name in [*self.names[1:], *([self.hostname] if self.hostname else [])]:
            if name.casefold() not in seen:
                seen.add(name.casefold())
                others.append(name)
        return others

    def as_dict(self) -> dict:
        return asdict(self) | {"name": self.name, "other_names": self.other_names}


# MACs and makers.


def normalize_mac(mac: str) -> str:
    """aa:bb:cc:dd:ee:ff, from any of the ways it's written (macOS drops leading zeros: 7c:10:c9:6:f0:a8)."""
    parts = re.split(r"[:\-.]", mac.strip())
    if len(parts) == 6:
        return ":".join(p.zfill(2) for p in parts).lower()
    digits = re.sub(r"[^0-9a-fA-F]", "", mac)
    if len(digits) != 12:
        raise ValueError(f"{mac!r} isn't a MAC address")
    return ":".join(digits[i : i + 2] for i in range(0, 12, 2)).lower()


def is_private(mac: str) -> bool:
    """A locally administered address: what phones and computers use as a private (random) one per network."""
    return bool(int(normalize_mac(mac)[:2], 16) & 0x02)


@cache
def _vendors() -> dict[str, str]:
    found = {}
    with gzip.open(_OUI, "rt", encoding="utf-8") as lines:
        for line in lines:
            if line.startswith("#"):
                continue
            prefix, _, name = line.rstrip("\n").partition("\t")
            found[prefix] = name
    return found


def vendor(mac: str) -> str | None:
    """Who made the device, from its MAC's first three bytes; None for a private address or one not registered."""
    mac = normalize_mac(mac)
    if is_private(mac):
        return None
    return _vendors().get(mac.replace(":", "")[:6].upper())


# The network.


async def _output(*command: str, timeout: float = 10) -> str:
    process = await asyncio.create_subprocess_exec(
        *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout)
    except TimeoutError:
        process.kill()
        return ""
    return output.decode(errors="replace")


@dataclass
class Network:
    interface: str
    ip: str
    netmask: str
    gateway: str | None

    @property
    def subnet(self) -> ipaddress.IPv4Network:
        return ipaddress.IPv4Network(f"{self.ip}/{self.netmask}", strict=False)


def sweep_hosts(ip: str, netmask: str) -> tuple[list[str], bool]:
    """The addresses to sweep, and whether the subnet was bigger than that: the whole subnet up to a /24, else the
    /24 around the Mac."""
    subnet = ipaddress.IPv4Network(f"{ip}/{netmask}", strict=False)
    capped = subnet.num_addresses - 2 > MAX_HOSTS
    if capped:
        subnet = ipaddress.IPv4Network(f"{ip}/24", strict=False)
    return [str(h) for h in subnet.hosts() if str(h) != ip], capped


async def current_network() -> Network:
    """The network of the default route: its interface, the Mac's address and netmask there, and the router."""
    route = await _output(_ROUTE, "-n", "get", "default")
    fields = dict(
        (k.strip(), v.strip()) for k, _, v in (line.partition(":") for line in route.splitlines()) if v.strip()
    )
    interface = fields.get("interface")
    if not interface:
        raise DevicesError("The Mac isn't connected to a network.")
    ip = (await _output(_IPCONFIG, "getifaddr", interface)).strip()
    netmask = (await _output(_IPCONFIG, "getoption", interface, "subnet_mask")).strip()
    if not ip or not netmask:
        raise DevicesError(f"The Mac has no IPv4 address on {interface}.")
    return Network(interface, ip, netmask, fields.get("gateway"))


async def _ping(ip: str, limit: asyncio.Semaphore, done: Callable[[], None], answered: set[str] | None = None) -> None:
    async with limit:
        process = await asyncio.create_subprocess_exec(
            _PING, "-n", "-q", "-c", "1", "-W", str(_PING_WAIT_MS), ip,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )  # fmt: skip
        if await process.wait() == 0 and answered is not None:
            answered.add(ip)
    done()


async def sweep(hosts: list[str], done: Callable[[], None] = lambda: None, answered: set[str] | None = None) -> None:
    """Pings each address once, many at a time; `done` is called after each, and those that replied go in
    `answered`."""
    limit = asyncio.Semaphore(_PINGS_AT_ONCE)
    await asyncio.gather(*(_ping(ip, limit, done, answered) for ip in hosts))


def one_ip_per_mac(macs: dict[str, str], answered: set[str], names: dict[str, list[str]]) -> dict[str, str]:
    """IP → MAC with each MAC at one address. The kernel keeps an ARP entry for some 20 minutes after its device last
    answered there, so a device that just got a new address from DHCP (a NAS moved from .249 to .248) is in the table
    at both: the one that answered this sweep's ping is it, else the one with Bonjour names, else the lower."""
    at: dict[str, list[str]] = {}
    for ip, mac in macs.items():
        at.setdefault(mac, []).append(ip)
    kept = {}
    for mac, ips in at.items():
        best = min(ips, key=lambda ip: (ip not in answered, not names.get(ip), ipaddress.IPv4Address(ip)))
        kept[best] = mac
    return {ip: mac for ip, mac in macs.items() if kept.get(ip) == mac}


# Names.


async def _lines(command: list[str], seconds: float, done=None) -> list[str]:
    """What a command that never ends by itself (dns-sd) prints within `seconds`, or until `done(lines)`."""
    process = await asyncio.create_subprocess_exec(
        *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    lines: list[str] = []

    async def read() -> None:
        assert process.stdout
        async for raw in process.stdout:
            lines.append(raw.decode(errors="replace").rstrip("\n"))
            if done and done(lines):
                return

    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(read(), seconds)
    with contextlib.suppress(ProcessLookupError):
        process.kill()
    await process.wait()
    return lines


_BROWSED = re.compile(r"^\S+\s+Add\s+\S+\s+(\d+)\s+\S+\s+(\S+)\s+(.+)$")
_REACHED = re.compile(r"can be reached at (\S+?)\.?:(\d+) \(interface (\d+)\)")
_ADDRESS = re.compile(r"^\S+\s+Add\s+\S+\s+\d+\s+\S+\s+(\d+\.\d+\.\d+\.\d+)\s")


def parse_browse(lines: list[str], index: int) -> list[tuple[str, str]]:
    """(instance name, service type) for each one `dns-sd -B` found on the interface."""
    found = []
    for line in lines:
        if (m := _BROWSED.match(line)) and int(m.group(1)) == index:
            found.append((m.group(3).strip(), m.group(2).rstrip(".")))
    return found


_MAC_SUFFIX = re.compile(r"\s*\[[0-9a-fA-F:]{11,17}\]$")


def clean_name(name: str, service: str) -> str:
    # AirPlay's audio (RAOP) puts the device's MAC first (5C3A45A1B2C3@Living Room), a workstation's after it
    # (pi [2c:cf:67:ec:e0:c5]).
    if service.startswith("_raop.") and "@" in name:
        name = name.split("@", 1)[1]
    return _MAC_SUFFIX.sub("", name).strip()


async def bonjour(index: int) -> dict[str, list[str]]:
    """Names devices announce over Bonjour, by IP, the best first."""
    browses = await asyncio.gather(*(_lines([_DNS_SD, "-B", t, "local."], _BROWSE_SECONDS) for t in BONJOUR_TYPES))
    services = [s for lines in browses for s in parse_browse(lines, index)]
    limit = asyncio.Semaphore(24)

    async def host_of(name: str, service: str) -> str | None:
        async with limit:
            lines = await _lines(
                [_DNS_SD, "-L", name, service, "local."], _RESOLVE_SECONDS, lambda ls: bool(_REACHED.search(ls[-1]))
            )
        return next((m.group(1) for line in lines if (m := _REACHED.search(line))), None)

    hosts = await asyncio.gather(*(host_of(n, s) for n, s in services))

    async def address_of(host: str) -> str | None:
        async with limit:
            lines = await _lines([_DNS_SD, "-G", "v4", host], _RESOLVE_SECONDS, lambda ls: bool(_ADDRESS.match(ls[-1])))
        return next((m.group(1) for line in lines if (m := _ADDRESS.match(line))), None)

    unique = sorted({h for h in hosts if h})
    addresses = dict(zip(unique, await asyncio.gather(*(address_of(h) for h in unique)), strict=True))
    names: dict[str, list[str]] = {}
    rank = {t: i for i, t in enumerate(BONJOUR_TYPES)}
    for (name, service), host in sorted(zip(services, hosts, strict=True), key=lambda x: rank.get(x[0][1], 99)):
        ip = addresses.get(host) if host else None
        if ip and (label := clean_name(name, service)) and label not in names.setdefault(ip, []):
            names[ip].append(label)
    return names


def _reverse(ip: str) -> str | None:
    with contextlib.suppress(OSError):
        name = socket.gethostbyaddr(ip)[0]
        return None if name == ip else name.removesuffix(".")
    return None


async def reverse_names(ips: list[str]) -> dict[str, str]:
    found = await asyncio.gather(*(asyncio.to_thread(_reverse, ip) for ip in ips))
    return {ip: name for ip, name in zip(ips, found, strict=True) if name}


def _this_mac() -> tuple[str | None, str | None]:
    """This Mac's Wi-Fi MAC (CoreWLAN has the real one; ifconfig shows it hidden) and its name."""
    mac = None
    with contextlib.suppress(Exception):
        import CoreWLAN  # macOS only (pyobjc)

        interface = CoreWLAN.CWWiFiClient.sharedWiFiClient().interface()
        mac = interface.hardwareAddress() if interface else None
    return mac, socket.gethostname().removesuffix(".local")


# Everything.


@dataclass
class Found:
    network: Network
    devices: list[Device]
    capped: bool

    @property
    def router_mac(self) -> str | None:
        """What the network is known by in the cache (devices_cache.py)."""
        return next((d.mac for d in self.devices if d.router and d.mac), None)

    def as_dict(self) -> dict:
        return {
            "interface": self.network.interface,
            "subnet": str(self.network.subnet),
            "gateway": self.network.gateway,
            "network_key": self.router_mac,
            "capped": self.capped,
            "devices": [d.as_dict() for d in self.devices],
        }


async def network_key() -> tuple[Network, str | None]:
    """The network the Mac is on and its router's MAC, which the cache knows it by: from the ARP table, after a
    ping to the router if it isn't there yet. A second or so, so the page can show the cached devices at once."""
    network = await current_network()
    if not network.gateway:
        return network, None
    index = socket.if_nametoindex(network.interface)
    for attempt in range(2):
        macs = await _arp(index, {network.gateway})
        if network.gateway in macs:
            return network, macs[network.gateway]
        if attempt == 0:
            await _ping(network.gateway, asyncio.Semaphore(1), lambda: None)
    return network, None


# How often the devices found so far are read during the sweep, and progress said at most.
_PARTIAL_SECONDS = 1.0
_PROGRESS_SECONDS = 0.12


async def _arp(index: int, swept: set[str]) -> dict[str, str]:
    """IP → MAC on the interface, among the swept addresses."""
    try:
        entries = (await wifi.read("arp")).get("arp", [])
    except wifi.WifiError as e:
        raise DevicesError(str(e)) from None
    return {
        e["ip"]: normalize_mac(e["mac"])
        for e in entries
        if e["index"] == index and e["ip"] in swept and e["mac"] not in ("ff:ff:ff:ff:ff:ff", "00:00:00:00:00:00")
    }


async def list_devices(progress: Callable[[dict], None] | None = None) -> Found:
    """The devices on the network. `progress` hears how it goes, for the page: {"type": "progress", "phase": "ping",
    "done", "total"}, then {"phase": "names"}, and {"type": "devices", "partial": True, ...} with those found so far
    (without their Bonjour names) about once a second while the sweep runs."""
    if sys.platform != "darwin":
        raise DevicesError("Listing devices works only on macOS.")
    say = progress or (lambda event: None)
    network = await current_network()
    hosts, capped = sweep_hosts(network.ip, network.netmask)
    index = socket.if_nametoindex(network.interface)
    swept = set(hosts)
    loop = asyncio.get_running_loop()
    my_mac, my_name = await asyncio.to_thread(_this_mac)
    reverse: dict[str, str] = {}

    answered: set[str] = set()

    def build(macs: dict[str, str], names: dict[str, list[str]]) -> Found:
        macs = one_ip_per_mac(macs, answered, names)
        devices = {ip: Device(ip, mac) for ip, mac in macs.items()}
        devices[network.ip] = Device(network.ip, normalize_mac(my_mac) if my_mac else None, this_mac=True)
        devices[network.ip].hostname = my_name
        for ip, device in devices.items():
            device.names = names.get(ip, [])
            device.hostname = device.hostname or reverse.get(ip)
            device.router = ip == network.gateway
            if device.mac:
                device.private_mac = is_private(device.mac)
                device.vendor = vendor(device.mac)
        ordered = sorted(devices.values(), key=lambda d: (not d.router, not d.this_mac, ipaddress.IPv4Address(d.ip)))
        return Found(network, ordered, capped)

    pinged = 0
    said_at = 0.0

    def pinged_one() -> None:
        nonlocal pinged, said_at
        pinged += 1
        if pinged == len(hosts) or loop.time() - said_at >= _PROGRESS_SECONDS:
            said_at = loop.time()
            say({"type": "progress", "phase": "ping", "done": pinged, "total": len(hosts)})

    say({"type": "progress", "phase": "ping", "done": 0, "total": len(hosts)})
    sweeping = asyncio.create_task(sweep(hosts, pinged_one, answered))
    naming = asyncio.create_task(bonjour(index))
    try:
        # Those that answered so far, with their makers and the router's names for them.
        while not sweeping.done():
            await asyncio.wait({sweeping}, timeout=_PARTIAL_SECONDS)
            if sweeping.done() or progress is None:
                continue
            with contextlib.suppress(DevicesError):
                macs = await _arp(index, swept)
                reverse |= await reverse_names([ip for ip in macs if ip not in reverse])
                say({"type": "devices", "partial": True, **build(macs, {}).as_dict()})
        await sweeping
        say({"type": "progress", "phase": "names"})
        macs = await _arp(index, swept)
        reverse |= await reverse_names([ip for ip in macs if ip not in reverse])
        names = await naming
    finally:
        for task in (sweeping, naming):
            task.cancel()
    return build(macs, names)


def ago(seconds: float) -> str:
    if seconds < 3600:
        return f"{max(1, round(seconds / 60))} min ago"
    if seconds < 2 * 86400:
        return f"{round(seconds / 3600)} h ago"
    return f"{round(seconds / 86400)} days ago"


def describe(found: Found, offline: list[dict] = (), now: float | None = None) -> str:
    """The devices in plain lines, for the assistant; `offline`: those seen on this network before that didn't
    answer now (devices_cache.py), with when they were last seen."""
    lines = [f"{len(found.devices)} devices on {found.network.interface} ({found.network.subnet}):"]
    for d in found.devices:
        marks = [m for m, on in (("ROUTER", d.router), ("THIS MAC", d.this_mac)) if on]
        line = f"- {d.ip}" + (f" [{', '.join(marks)}]" if marks else "")
        if d.name:
            line += f": {d.name}"
        if others := d.other_names:
            line += f" (also {', '.join(others)})"
        if d.mac:
            line += f"; MAC {d.mac}"
        if d.private_mac:
            line += " (private address)"
        elif d.vendor:
            line += f"; {d.vendor}"
        lines.append(line)
    if offline:
        now = now or time.time()
        lines.append(f"Not answering now, seen on this network before ({len(offline)}):")
        for d in offline:
            line = f"- {d['ip']}" + (f": {d['name']}" if d.get("name") else "")
            if d.get("mac"):
                line += f"; MAC {d['mac']}" + (" (private address)" if d.get("private_mac") else "")
            if d.get("vendor") and not d.get("private_mac"):
                line += f"; {d['vendor']}"
            lines.append(line + f"; last seen {ago(now - d['last_seen'])}")
    if found.capped:
        lines.append("The subnet is larger than a /24: only the /24 around this Mac was checked.")
    lines.append("Devices that were asleep or offline may be missing; phones often use a private (random) MAC.")
    return "\n".join(lines)

"""Wi-Fi on the Mac: what's around, what it's connected to, and joining a network.

Reading is CoreWLAN's, in the helper (helper/main.swift): macOS gives network names (SSIDs) only to an app the user
allowed Location Services, and a command-line process can't be one. So the helper is built here into a small app,
"WiFi Radar", in the plugin's data folder (with the Mac's Swift compiler, the first time and after an update that
changes it), and started with `open`: macOS then asks about it, and the permission is its own. Joining is
`networksetup`'s, which uses the password the Mac keeps for a saved network."""

import asyncio
import hashlib
import json
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

_HELPER_SOURCE = Path(__file__).parent / "helper"
_APP_NAME = "WiFi Radar"
_OPEN = "/usr/bin/open"
_NETWORKSETUP = "/usr/sbin/networksetup"
_XCRUN = "/usr/bin/xcrun"
_CODESIGN = "/usr/bin/codesign"
# The helper waits up to 30 seconds for the user's answer to the Location prompt; a scan takes a few more.
_HELPER_SECONDS = 60
# How long a join may take, and how long to wait for the Mac to show the new network.
_JOIN_SECONDS = 45
_SETTLE_SECONDS = 15
# 5 and 6 GHz win over 2.4 GHz by up to this much signal.
FAST_BAND_MARGIN_DB = 5
_FAST_BANDS = {"5GHz", "6GHz"}
_OPEN_SECURITY = {"open", "Enhanced Open"}
_SETTINGS = "System Settings → Privacy & Security → Location Services"


class WifiError(Exception):
    """`code` names the problem for the page, which says it in the user's language: location_<status>, off,
    no_swift, or "" for one it shows as it is."""

    def __init__(self, message: str, code: str = "") -> None:
        super().__init__(message)
        self.code = code


def available() -> bool:
    return sys.platform == "darwin"


def data_dir() -> Path:
    folder = os.environ.get("WIFI_RADAR_DATA")
    return Path(folder) if folder else Path.home() / "Library" / "Application Support" / "lo9i-wifi-radar"


def location_message(status: str) -> str:
    """What to allow, for the helper's Location Services status, when it isn't "authorized"."""
    if status == "off":
        return (
            "Location Services is off on this Mac, and macOS hides Wi-Fi names without it: turn it on in "
            f"{_SETTINGS}, and allow WiFi Radar there."
        )
    if status == "denied":
        return (
            "macOS hides Wi-Fi names from WiFi Radar, this plugin's helper, because it isn't allowed Location "
            f"Services: turn on WiFi Radar in {_SETTINGS}, then ask again. It never reads your location."
        )
    if status == "restricted":
        return (
            "This Mac's management profile doesn't allow Location Services for WiFi Radar, and macOS hides Wi-Fi "
            "names without it: ask whoever manages the Mac."
        )
    return (
        "macOS hides Wi-Fi names until WiFi Radar, this plugin's helper, is allowed Location Services. It asked on "
        f"the Mac's screen: click Allow there (or turn on WiFi Radar in {_SETTINGS}), then ask again. It never "
        "reads your location."
    )


# The helper app.


def _source_hash() -> str:
    digest = hashlib.sha256()
    for name in ("main.swift", "Info.plist"):
        digest.update((_HELPER_SOURCE / name).read_bytes())
    return digest.hexdigest()


async def _run(*command: str, timeout: float) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(
        *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout)
    except TimeoutError:
        process.kill()
        raise WifiError(f"{Path(command[0]).name} didn't finish in {timeout:.0f} seconds.") from None
    return process.returncode or 0, output.decode(errors="replace").strip()


async def helper_app() -> Path:
    """The helper app, built if it's missing or its source changed."""
    folder = data_dir()
    app = folder / f"{_APP_NAME}.app"
    stamp = folder / "helper.sha256"
    wanted = _source_hash()
    if app.is_dir() and stamp.is_file() and stamp.read_text().strip() == wanted:
        return app
    if not Path(_XCRUN).exists() or (await _run(_XCRUN, "--find", "swiftc", timeout=30))[0] != 0:
        raise WifiError(
            "Reading Wi-Fi needs a small helper built with the Mac's Swift compiler, which isn't installed: "
            "run `xcode-select --install` in Terminal, then ask again.",
            code="no_swift",
        )
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as building:
        built = Path(building) / app.name
        (built / "Contents" / "MacOS").mkdir(parents=True)
        shutil.copy(_HELPER_SOURCE / "Info.plist", built / "Contents" / "Info.plist")
        code, output = await _run(
            _XCRUN, "swiftc", "-O", "-o", str(built / "Contents" / "MacOS" / _APP_NAME),
            str(_HELPER_SOURCE / "main.swift"), "-framework", "CoreWLAN", "-framework", "CoreLocation",
            timeout=300,
        )  # fmt: skip
        if code != 0:
            raise WifiError(f"The Wi-Fi helper didn't build: {output[-800:]}")
        # Signed (ad hoc) as a whole, so macOS knows it as the same app each time it asks about Location.
        code, output = await _run(_CODESIGN, "--force", "--sign", "-", str(built), timeout=60)
        if code != 0:
            raise WifiError(f"The Wi-Fi helper couldn't be signed: {output}")
        if app.exists():
            shutil.rmtree(app)
        built.rename(app)
    stamp.write_text(wanted)
    return app


async def read(command: str) -> dict:
    """What the helper prints for `scan` or `current`. It asks the user about Location Services the first time."""
    if not available():
        raise WifiError("wifi-radar works only on macOS.")
    app = await helper_app()
    with tempfile.TemporaryDirectory() as folder:
        out, err = Path(folder) / "out.json", Path(folder) / "err.txt"
        # -n: a new instance each time, -W: wait for it to end, -g: don't bring it to the front.
        code, output = await _run(
            _OPEN, "-n", "-W", "-g", "--stdout", str(out), "--stderr", str(err), str(app), "--args", command, "--ask",
            timeout=_HELPER_SECONDS,
        )  # fmt: skip
        if code != 0:
            raise WifiError(
                f"The Wi-Fi helper didn't start ({output or 'open failed'}). It opens as an app, so lo9i must run in "
                "your login session on the Mac (logged in, not only started at boot)."
            )
        text = out.read_text() if out.exists() else ""
        if not text.strip():
            problem = err.read_text().strip() if err.exists() else ""
            raise WifiError(f"The Wi-Fi helper printed nothing{': ' + problem[-500:] if problem else '.'}")
    answer = json.loads(text)
    if "error" in answer and "interface" not in answer:
        raise WifiError(answer["error"])
    return answer


# Networks.


async def interface_name() -> str:
    _, output = await _run(_NETWORKSETUP, "-listallhardwareports", timeout=15)
    lines = output.splitlines()
    for i, line in enumerate(lines):
        if line.strip() in ("Hardware Port: Wi-Fi", "Hardware Port: AirPort") and i + 1 < len(lines):
            return lines[i + 1].split(":", 1)[1].strip()
    raise WifiError("This Mac has no Wi-Fi interface.")


async def saved_networks(interface: str) -> list[str]:
    """The networks the Mac remembers, in its order of preference. networksetup shows their names without
    Location Services."""
    code, output = await _run(_NETWORKSETUP, "-listpreferredwirelessnetworks", interface, timeout=15)
    if code != 0:
        return []
    return [line.strip() for line in output.splitlines()[1:] if line.strip()]


@dataclass
class Network:
    """One SSID, with its access points (BSSs) around, strongest first."""

    ssid: str
    points: list[dict] = field(default_factory=list)
    saved: bool = False
    current: bool = False

    @property
    def best(self) -> dict:
        return self.points[0]

    @property
    def rssi(self) -> int:
        return self.best["rssi"]

    @property
    def security(self) -> str:
        return self.best.get("security", "unknown")

    @property
    def open(self) -> bool:
        return self.security in _OPEN_SECURITY

    def best_in(self, bands: set[str]) -> dict | None:
        return next((p for p in self.points if p.get("band") in bands), None)


def group(scanned: list[dict], saved: list[str], current: str | None) -> tuple[list[Network], int]:
    """The scan by SSID, strongest first, and how many access points hide their name."""
    networks: dict[str, Network] = {}
    hidden = 0
    for point in scanned:
        ssid = point.get("ssid")
        # Some send control bytes for a name: hidden too.
        if not ssid or not any(c.isprintable() and not c.isspace() for c in ssid) or "rssi" not in point:
            hidden += 1
            continue
        networks.setdefault(ssid, Network(ssid, saved=ssid in saved, current=ssid == current)).points.append(point)
    for network in networks.values():
        network.points.sort(key=lambda p: p["rssi"], reverse=True)
    return sorted(networks.values(), key=lambda n: n.rssi, reverse=True), hidden


def describe_point(point: dict) -> str:
    parts = [f"{point['rssi']} dBm"]
    if point.get("noise"):
        parts.append(f"noise {point['noise']} dBm, SNR {point['rssi'] - point['noise']} dB")
    channel = f"channel {point['channel']}" if point.get("channel") else ""
    if point.get("band"):
        channel += f" ({point['band']}" + (f", {point['width_mhz']} MHz)" if point.get("width_mhz") else ")")
    if channel:
        parts.append(channel.strip())
    return ", ".join(parts)


def describe_network(network: Network) -> str:
    marks = [m for m, on in (("CURRENT", network.current), ("saved", network.saved)) if on]
    line = f"- {network.ssid}" + (f" [{', '.join(marks)}]" if marks else "")
    line += f": {describe_point(network.best)}; {network.security}"
    others = sorted({p.get("band") for p in network.points[1:] if p.get("band")} - {network.best.get("band")})
    for band in others:
        point = network.best_in({band})
        line += f"; also {band} at {point['rssi']} dBm (channel {point.get('channel', '?')})"
    if len(network.points) > 1:
        line += f"; {len(network.points)} access points"
    return line


@dataclass
class Choice:
    """The network to switch to. `fast_band`: it won on its 5 or 6 GHz band over `strongest`, a stronger 2.4 GHz
    network within FAST_BAND_MARGIN_DB; else it's the strongest itself."""

    network: Network
    point: dict
    fast_band: bool = False
    strongest: Network | None = None
    strongest_point: dict | None = None

    @property
    def reason(self) -> str:
        if not self.fast_band or not self.strongest or not self.strongest_point:
            return f"it has the strongest signal ({self.point['rssi']} dBm)"
        band = self.point["band"]
        return (
            f"its {band} signal ({self.point['rssi']} dBm) is within {FAST_BAND_MARGIN_DB} dB of the strongest "
            f"({self.strongest.ssid}, {self.strongest_point['rssi']} dBm on 2.4GHz), and {band} is faster"
        )


def choose_best(networks: list[Network]) -> Choice | None:
    """The network to be on: the strongest saved or open one, except that a 5 or 6 GHz one within
    FAST_BAND_MARGIN_DB of it wins (faster, less crowded). macOS picks the access point within the SSID it joins."""
    candidates = [(n, p) for n in networks if n.saved or n.open for p in n.points]
    if not candidates:
        return None
    candidates.sort(key=lambda c: c[1]["rssi"], reverse=True)
    strongest, strongest_point = candidates[0]
    if strongest_point.get("band") not in _FAST_BANDS:
        fast = next((c for c in candidates if c[1].get("band") in _FAST_BANDS), None)
        if fast and strongest_point["rssi"] - fast[1]["rssi"] <= FAST_BAND_MARGIN_DB:
            return Choice(fast[0], fast[1], fast_band=True, strongest=strongest, strongest_point=strongest_point)
    return Choice(strongest, strongest_point)


@dataclass
class Snapshot:
    """One scan: the networks by SSID, how many access points hide their name, and the Wi-Fi interface."""

    networks: list[Network]
    hidden: int
    interface: dict


async def snapshot() -> Snapshot:
    """Scans. Raises WifiError when Wi-Fi is off, or macOS hides the names (`location_message`)."""
    answer = await read("scan")
    if answer.get("location") != "authorized":
        raise WifiError(location_message(answer.get("location", "")), code=f"location_{answer.get('location')}")
    if answer.get("error"):
        raise WifiError(answer["error"])
    interface = answer["interface"]
    if not interface.get("power"):
        raise WifiError("Wi-Fi is off on this Mac.", code="off")
    saved = await saved_networks(interface["name"])
    networks, hidden = group(answer.get("networks", []), saved, interface.get("ssid"))
    return Snapshot(networks, hidden, interface)


async def join(interface: str, ssid: str, password: str = "") -> None:
    """Joins the network with networksetup: with the password given, else the one the Mac keeps for it."""
    command = [_NETWORKSETUP, "-setairportnetwork", interface, ssid]
    if password:
        command.append(password)
    code, output = await _run(*command, timeout=_JOIN_SECONDS)
    # networksetup says what went wrong on its output, mostly with a 0 exit code.
    if code != 0 or output:
        problem = output.replace(password, "•••") if password else output
        if not password and "password" not in problem.lower():
            problem += " (if it needs a password the Mac doesn't keep, give it)"
        raise WifiError(f"Couldn't join {ssid}: {problem or f'networksetup exited with {code}'}")


async def wait_for(ssid: str) -> dict | None:
    """The interface once it's on `ssid`, or None if it isn't after a few seconds."""
    loop = asyncio.get_running_loop()
    until = loop.time() + _SETTLE_SECONDS
    while True:
        interface = (await read("current")).get("interface", {})
        if interface.get("ssid") == ssid and interface.get("rssi"):
            return interface
        if loop.time() >= until:
            return None
        await asyncio.sleep(1.5)

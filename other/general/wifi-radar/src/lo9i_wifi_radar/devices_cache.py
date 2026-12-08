"""The devices seen on each network, kept on disk, so the page shows them at once and the tool can say when a device
not answering now was last seen.

A network is known by its router's MAC: the same LAN whatever SSID the Mac joined it by (a router's 2.4 and 5 GHz
names, a mesh's nodes), and another network even when it reuses an address range (192.168.1.0/24 at home and at a
friend's). Its devices are known by their MAC (a phone's private MAC stays the same on the same network), else their
IP. A device that stops answering stays, marked offline with when it was last seen, for `KEEP_SECONDS`; then it's
dropped. The file is only the user's (0600), in the plugin's data folder."""

import contextlib
import json
import os
import tempfile
import time
from pathlib import Path

from lo9i_wifi_radar import wifi

KEEP_SECONDS = 7 * 24 * 3600
_FILE = "devices.json"
# What a device's entry keeps from a listing (devices.Device.as_dict()).
_FIELDS = ("ip", "mac", "name", "names", "other_names", "hostname", "vendor", "private_mac", "router", "this_mac")


def device_key(device: dict) -> str:
    return device.get("mac") or f"ip:{device['ip']}"


def merge(cached: list[dict], fresh: list[dict], now: float, keep: float = KEEP_SECONDS) -> list[dict]:
    """The network's devices after a listing: those that answered (online, seen now, at the address and with the names
    the listing found), and those that didn't (offline, as last seen) unless unseen for longer than `keep`. A device
    is matched by its MAC, so one with a new address moves there rather than leaving a row at the old one. A name kept
    from before is used only for a device that gave none this time and is at the same address, or that announced it
    itself (Bonjour): a name from the router's DNS belongs to the address, and an old lease's name stays behind
    with it. The router and this Mac first, then by IP."""
    before = {device_key(d): d for d in cached}
    merged: dict[str, dict] = {}
    for device in fresh:
        key = device_key(device)
        if key in merged:
            continue
        old = before.get(key, {})
        entry = {k: device.get(k) for k in _FIELDS}
        same_place = old.get("ip") == entry["ip"] or old.get("name") in (old.get("names") or [])
        if not entry.get("name") and old.get("name") and same_place:
            entry["name"] = old["name"]
        entry |= {"online": True, "first_seen": old.get("first_seen", now), "last_seen": now}
        merged[key] = entry
    taken = {d["ip"] for d in merged.values()}
    for key, old in before.items():
        if key in merged or now - old.get("last_seen", 0) > keep:
            continue
        # Known only by its address, now another device's: it was that one before its MAC was seen.
        if not old.get("mac") and old.get("ip") in taken:
            continue
        merged[key] = old | {"online": False, "router": False, "this_mac": False}
    return sorted(merged.values(), key=_order)


def _order(device: dict) -> tuple:
    try:
        address = tuple(int(part) for part in device["ip"].split("."))
    except (KeyError, ValueError):
        address = (999,)
    return (not device.get("router"), not device.get("this_mac"), address)


class DeviceCache:
    """devices.json: {router MAC: {"subnet", "gateway", "updated", "devices": [...]}}."""

    def __init__(self, folder: Path | None = None) -> None:
        self.path = (folder or wifi.data_dir()) / _FILE

    def load(self) -> dict:
        try:
            found = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}
        return found if isinstance(found, dict) else {}

    def network(self, key: str | None) -> dict | None:
        return self.load().get(key) if key else None

    def update(self, key: str, fresh: list[dict], now: float | None = None, **about: str) -> dict:
        """Merges a listing into the network's devices and saves it; the network's entry after it."""
        now = now or time.time()
        networks = self.load()
        old = networks.get(key, {})
        entry = {**old, **about, "updated": now, "devices": merge(old.get("devices", []), fresh, now)}
        networks[key] = entry
        self._save(networks)
        return entry

    def _save(self, networks: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=self.path.parent, prefix=".devices-")
        try:
            with os.fdopen(handle, "w") as file:
                json.dump(networks, file)
            os.chmod(temporary, 0o600)
            os.replace(temporary, self.path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temporary)
            raise

"""MCP server over stdio: the Wi-Fi networks around the Mac, the one it's on, and joining one. lo9i starts it (see
server.yaml). How it reads Wi-Fi, and why through an app of its own: wifi.py."""

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from lo9i_wifi_radar import wifi

INSTRUCTIONS = """\
The Wi-Fi networks around the user's Mac (scan_networks), the one it's on (current_network), joining one (connect)
and switching to the best one (connect_best). macOS shows network names only with Location Services allowed for
WiFi Radar, this plugin's helper: when a tool says so, tell the user what to allow, as it says.
"""

mcp = MCPServer("wifi-radar", instructions=INSTRUCTIONS)
_READS = ToolAnnotations(readOnlyHint=True)


async def _scan() -> tuple[list[wifi.Network], int, dict, str]:
    """The networks around by SSID, how many hide their name, the interface, and its name."""
    answer = await wifi.read("scan")
    if answer.get("location") != "authorized":
        raise wifi.WifiError(wifi.location_message(answer.get("location", "")))
    if answer.get("error"):
        raise wifi.WifiError(answer["error"])
    interface = answer["interface"]
    if not interface.get("power"):
        raise wifi.WifiError("Wi-Fi is off on this Mac.")
    saved = await wifi.saved_networks(interface["name"])
    networks, hidden = wifi.group(answer.get("networks", []), saved, interface.get("ssid"))
    return networks, hidden, interface, interface["name"]


def _describe_current(interface: dict) -> str:
    if not interface.get("power"):
        return "Wi-Fi is off."
    if not interface.get("connected"):
        return "Wi-Fi is on but not connected to a network."
    name = interface.get("ssid") or "(name hidden by macOS)"
    text = f"Connected to {name}: {wifi.describe_point(interface)}"
    if interface.get("tx_rate_mbps"):
        text += f", transmit rate {interface['tx_rate_mbps']:g} Mbps"
    if interface.get("security"):
        text += f", {interface['security']}"
    if interface.get("bssid"):
        text += f", access point {interface['bssid']}"
    return text + f" (interface {interface.get('name', '?')})."


@mcp.tool(annotations=_READS)
async def scan_networks() -> str:
    """Scan the Wi-Fi networks around the user's Mac: each one's name (SSID), signal (RSSI) and noise in dBm,
    channel and band, security, whether the Mac has it saved, and which one it's on (CURRENT). Strongest first;
    a network with several access points shows its strongest, and its other bands."""
    try:
        networks, hidden, _, _ = await _scan()
    except wifi.WifiError as e:
        raise ToolError(str(e)) from None
    if not networks:
        return "No Wi-Fi networks in range." + (f" ({hidden} hide their name.)" if hidden else "")
    lines = [f"{len(networks)} Wi-Fi networks, strongest first (RSSI: -50 is excellent, -70 fair, -80 weak):"]
    lines += [wifi.describe_network(n) for n in networks]
    if hidden:
        lines.append(f"Plus {hidden} access points that hide their name.")
    return "\n".join(lines)


@mcp.tool(annotations=_READS)
async def current_network() -> str:
    """The Wi-Fi network the user's Mac is on: its name (SSID), signal (RSSI), noise, channel and band, and
    transmit rate."""
    try:
        answer = await wifi.read("current")
    except wifi.WifiError as e:
        raise ToolError(str(e)) from None
    interface = answer["interface"]
    text = _describe_current(interface)
    if interface.get("connected") and answer.get("location") != "authorized":
        text += "\n" + wifi.location_message(answer.get("location", ""))
    return text


async def _connect(interface: str, ssid: str, password: str = "") -> str:
    await wifi.join(interface, ssid, password)
    try:
        now = await wifi.wait_for(ssid)
    except wifi.WifiError:
        now = None
    if now is None:
        return f"Asked the Mac to join {ssid}; it didn't show it as connected yet, so check with current_network."
    return _describe_current(now)


@mcp.tool()
async def connect(ssid: str, password: str = "") -> str:
    """Connect the user's Mac to the Wi-Fi network `ssid`. For a network the Mac has saved, leave `password`
    empty: it uses the one it keeps. Give it only for a new network, as the user wrote it."""
    if not ssid.strip():
        raise ToolError("Which network? Give its name (SSID).")
    try:
        interface = await wifi.interface_name()
        return await _connect(interface, ssid, password)
    except wifi.WifiError as e:
        raise ToolError(str(e)) from None


@mcp.tool()
async def connect_best() -> str:
    """Switch the user's Mac to the best Wi-Fi network among the saved and open ones around: the strongest signal,
    preferring 5 or 6 GHz when it's within 5 dB of the strongest. Connects only if it isn't on it already, and
    says which it chose and why."""
    try:
        networks, _, current, interface = await _scan()
        choice = wifi.choose_best(networks)
        if choice is None:
            return "None of the networks around is saved on this Mac or open, so there's none to switch to."
        network = choice.network
        kind = "saved" if network.saved else "open, not saved"
        why = f"{network.ssid} ({wifi.describe_point(choice.point)}; {kind}): {choice.reason}."
        if network.current:
            return f"Already on the best network, {why}"
        before = f" Before, it was on {current['ssid']} ({current['rssi']} dBm)." if current.get("ssid") else ""
        result = await _connect(interface, network.ssid)
        return f"Switched to {why}{before}\n{result}"
    except wifi.WifiError as e:
        raise ToolError(str(e)) from None


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()

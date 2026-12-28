import re

import httpx

from lo9i_wifi_radar import wifi
from lo9i_wifi_radar.web.app import Radar, create_app


def _snapshot(current: str) -> wifi.Snapshot:
    scanned = [
        {"ssid": "home-2g", "rssi": -50, "band": "2.4GHz", "channel": 1, "security": "WPA2 Personal"},
        {"ssid": "home-5g", "rssi": -53, "band": "5GHz", "channel": 149, "security": "WPA2 Personal"},
        {"ssid": "neighbour", "rssi": -40, "band": "5GHz", "channel": 36, "security": "WPA3 Personal"},
    ]
    networks, hidden = wifi.group(scanned, ["home-2g", "home-5g"], current)
    return wifi.Snapshot(networks, hidden, {"name": "en0", "power": True, "ssid": current, "rssi": -50})


async def test_state_lists_networks_with_the_best_and_switching_joins_it():
    current = {"ssid": "home-2g"}
    joined = []

    async def scan():
        return _snapshot(current["ssid"])

    async def join(interface, ssid, password=""):
        joined.append((interface, ssid, password))
        current["ssid"] = ssid

    app = create_app(Radar(scan), join)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://page") as client:
        state = (await client.get("/api/state")).json()
        assert [n["ssid"] for n in state["networks"]] == ["neighbour", "home-2g", "home-5g"]
        assert state["best"]["ssid"] == "home-5g" and state["best"]["fast_band"]
        assert state["history"]["home-2g"][0][1] == -50

        # A change comes only as JSON, so a form on another site can't make one.
        assert (await client.post("/api/connect-best", data={"x": "1"})).status_code == 400
        answer = (await client.post("/api/connect-best", json={})).json()
        assert answer["ssid"] == "home-5g" and joined == [("en0", "home-5g", "")]
        assert (await client.post("/api/connect-best", json={})).json()["already"]

        await client.post("/api/connect", json={"ssid": "neighbour", "password": "secret"})
        assert joined[-1] == ("en0", "neighbour", "secret")
        assert (await client.get("/")).status_code == 200


async def test_a_scan_that_fails_says_why():
    async def scan():
        raise wifi.WifiError("hidden", code="location_denied")

    app = create_app(Radar(scan))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://page") as client:
        assert (await client.get("/api/state")).json()["error"]["code"] == "location_denied"


async def test_the_cards_are_laid_out_by_lo9i():
    async def scan():
        return _snapshot("home-2g")

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(Radar(scan))), base_url="http://page") as client:
        html = (await client.get("/")).text
        assert (await client.get("/static/cards.js")).status_code == 200
    assert '<script src="/_lo9i/cards.js" defer>' in html
    # Each card is the grid's own child (six spaces), with a header to move it by.
    grid = html.split('id="content">')[1]
    cards = re.findall(r'^      <section [^>]*data-card="([a-z]+)"[^>]*>\n        <header', grid, re.M)
    assert cards == ["networks", "signal", "channels", "devices", "stability"] and grid.count("<section") == 5

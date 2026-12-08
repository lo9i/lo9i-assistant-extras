import pytest

from lo9i_wifi_radar import devices


@pytest.mark.parametrize(
    ("written", "mac"),
    [
        ("7c:10:c9:6:f0:a8", "7c:10:c9:06:f0:a8"),
        ("7C-10-C9-06-F0-A8", "7c:10:c9:06:f0:a8"),
        ("7c10c906f0a8", "7c:10:c9:06:f0:a8"),
    ],
)
def test_macs_are_written_one_way(written, mac):
    assert devices.normalize_mac(written) == mac


def test_vendors_come_from_the_bundled_registry_and_private_addresses_have_none():
    assert devices.vendor("3c:22:fb:00:00:01") == "Apple"
    assert devices.vendor("50:eb:f6:73:2e:00") == "ASUSTek COMPUTER"
    assert devices.is_private("ee:b6:d2:db:99:1e") and devices.vendor("ee:b6:d2:db:99:1e") is None
    assert not devices.is_private("3c:22:fb:00:00:01")


def test_the_sweep_covers_the_subnet_up_to_a_24():
    hosts, capped = devices.sweep_hosts("192.168.50.163", "255.255.255.0")
    assert len(hosts) == 253 and "192.168.50.163" not in hosts and not capped
    hosts, capped = devices.sweep_hosts("10.0.5.20", "255.255.0.0")
    assert capped and hosts[0] == "10.0.5.1" and hosts[-1] == "10.0.5.254"
    assert devices.sweep_hosts("192.168.1.10", "255.255.255.252") == (["192.168.1.9"], False)


def test_bonjour_lines_give_names_on_the_interface():
    lines = [
        "Timestamp     A/R    Flags  if Domain               Service Type         Instance Name",
        "22:48:22.320  Add        2  14 local.               _airplay._tcp.       Ana\u2019s MacBook Pro",
        "22:48:22.336  Add        2  26 local.               _airplay._tcp.       on another interface",
        "22:48:22.400  Rmv        0  14 local.               _airplay._tcp.       gone",
    ]
    assert devices.parse_browse(lines, 14) == [("Ana\u2019s MacBook Pro", "_airplay._tcp")]
    assert devices.clean_name("5C3A45A1B2C3@Living Room", "_raop._tcp") == "Living Room"
    assert devices.clean_name("pi [2c:cf:67:ec:e0:c5]", "_workstation._tcp") == "pi"


async def test_the_page_streams_progress_then_the_devices_and_keeps_them(tmp_path):
    import json

    import httpx

    from lo9i_wifi_radar.devices_cache import DeviceCache
    from lo9i_wifi_radar.web.app import create_app

    network = devices.Network("en0", "192.168.1.10", "255.255.255.0", "192.168.1.1")

    async def find(progress):
        progress({"type": "progress", "phase": "ping", "done": 100, "total": 253})
        progress({"type": "progress", "phase": "names"})
        return devices.Found(network, [devices.Device("192.168.1.1", "50:eb:f6:73:2e:00", router=True)], False)

    async def find_key():
        return network, "50:eb:f6:73:2e:00"

    app = create_app(find_devices=find, cache=DeviceCache(tmp_path), find_key=find_key)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://page") as client:
        assert (await client.get("/api/devices/cached")).json()["devices"] is None
        text = (await client.get("/api/devices/stream")).text
        kept = (await client.get("/api/devices/cached")).json()
    events = [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]
    assert [e.get("phase") or e["type"] for e in events] == ["start", "ping", "names", "devices"]
    assert events[-1]["devices"][0]["router"] and not events[-1]["partial"]
    assert [d["ip"] for d in kept["devices"]] == ["192.168.1.1"] and kept["updated"]


def test_a_mac_at_two_addresses_is_kept_where_it_answered():
    # A stale ARP entry at the old address (.249) and the live one at the new (.248).
    macs = {"192.168.50.248": "3c:7c:3f:20:44:ca", "192.168.50.249": "3c:7c:3f:20:44:ca", "192.168.50.2": "aa:00"}
    assert devices.one_ip_per_mac(macs, {"192.168.50.248"}, {}) == {
        "192.168.50.248": "3c:7c:3f:20:44:ca", "192.168.50.2": "aa:00",
    }  # fmt: skip
    assert devices.one_ip_per_mac(macs, {"192.168.50.249"}, {}) == {
        "192.168.50.249": "3c:7c:3f:20:44:ca", "192.168.50.2": "aa:00",
    }  # fmt: skip
    # Neither answered (pings ignored): the one with Bonjour names, else the lower address.
    assert "192.168.50.249" in devices.one_ip_per_mac(macs, set(), {"192.168.50.249": ["NAS"]})
    assert "192.168.50.248" in devices.one_ip_per_mac(macs, set(), {})

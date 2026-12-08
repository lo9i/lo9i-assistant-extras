from lo9i_wifi_radar import devices_cache
from lo9i_wifi_radar.devices_cache import DeviceCache, merge

DAY = 24 * 3600


def device(ip, mac, name=None, **more):
    return {"ip": ip, "mac": mac, "name": name, **more}


def test_answering_devices_are_online_and_silent_ones_stay_offline_until_a_week_unseen():
    cached = [
        {**device("192.168.1.20", "aa:00:00:00:00:01", "TV"), "online": True, "first_seen": 0, "last_seen": 10 * DAY},
        {**device("192.168.1.30", "aa:00:00:00:00:02", "Pho"), "online": True, "first_seen": 0, "last_seen": 10 * DAY},
        {**device("192.168.1.40", "aa:00:00:00:00:03", "Old"), "online": False, "first_seen": 0, "last_seen": 2 * DAY},
    ]
    now = 10 * DAY + 3600
    fresh = [device("192.168.1.20", "aa:00:00:00:00:01"), device("192.168.1.5", "aa:00:00:00:00:04", router=True)]
    merged = {d["mac"][-1]: d for d in merge(cached, fresh, now)}
    assert set(merged) == {"1", "2", "4"}  # unseen for 8 days: dropped
    assert merged["1"]["online"] and merged["1"]["name"] == "TV" and merged["1"]["first_seen"] == 0
    assert merged["4"]["online"] and merged["4"]["first_seen"] == now
    assert not merged["2"]["online"] and merged["2"]["last_seen"] == 10 * DAY
    assert [d["mac"][-1] for d in merge(cached, fresh, now)] == ["4", "1", "2"]  # router first, then by IP


def test_each_network_is_kept_apart_on_disk(tmp_path):
    cache = DeviceCache(tmp_path)
    cache.update("router-a", [device("192.168.1.2", "aa:00:00:00:00:01")], now=100, gateway="192.168.1.1")
    cache.update("router-b", [device("192.168.1.2", "bb:00:00:00:00:01")], now=200)
    again = DeviceCache(tmp_path)
    assert again.network("router-a")["devices"][0]["mac"] == "aa:00:00:00:00:01"
    assert again.network("router-a")["updated"] == 100
    assert again.network("router-b")["devices"][0]["mac"] == "bb:00:00:00:00:01"
    assert (tmp_path / devices_cache._FILE).stat().st_mode & 0o777 == 0o600


NAS = "3c:7c:3f:20:44:ca"


def test_a_device_with_a_new_address_moves_there_with_its_new_name():
    # The NAS was at .249 as the router's old lease named it; DHCP moved it to .248 under its new name.
    cached = [{**device("192.168.50.249", NAS, "lo9inas-nordel", hostname="lo9inas-nordel", names=[]), "online": True,
               "first_seen": 0, "last_seen": 100}]  # fmt: skip
    merged = merge(cached, [device("192.168.50.248", NAS, "lo9i-nd", hostname="lo9i-nd", names=[])], 200)
    assert [(d["ip"], d["name"], d["online"]) for d in merged] == [("192.168.50.248", "lo9i-nd", True)]
    assert merged[0]["first_seen"] == 0


def test_an_old_address_name_does_not_follow_a_moved_device_but_a_bonjour_name_does():
    cached = [
        {**device("192.168.50.249", NAS, "lo9inas-nordel", names=[]), "online": True, "last_seen": 100},
        {**device("192.168.50.30", "aa:00:00:00:00:05", "Ana's iPhone", names=["Ana's iPhone"]), "last_seen": 100},
    ]
    fresh = [device("192.168.50.248", NAS), device("192.168.50.31", "aa:00:00:00:00:05")]
    merged = {d["mac"]: d for d in merge(cached, fresh, 200)}
    assert merged[NAS]["name"] is None
    assert merged["aa:00:00:00:00:05"]["name"] == "Ana's iPhone"


def test_devices_missing_from_a_listing_go_offline_at_once():
    cached = [{**device("192.168.50.12", "aa:00:00:00:00:06", "TV"), "online": True, "last_seen": 100}]
    (tv,) = merge(cached, [], 200)
    assert not tv["online"] and tv["last_seen"] == 100 and tv["name"] == "TV"


def test_a_row_known_only_by_address_goes_when_a_device_with_a_mac_has_it():
    cached = [{**device("192.168.50.40", None, "printer"), "online": True, "last_seen": 100}]
    merged = merge(cached, [device("192.168.50.40", "aa:00:00:00:00:07", "printer")], 200)
    assert [(d["ip"], d["mac"]) for d in merged] == [("192.168.50.40", "aa:00:00:00:00:07")]

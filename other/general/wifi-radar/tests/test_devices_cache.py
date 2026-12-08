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

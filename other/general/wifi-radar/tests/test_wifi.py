from lo9i_wifi_radar import wifi


def _point(ssid, rssi, band, security="WPA2 Personal", channel=1):
    return {"ssid": ssid, "rssi": rssi, "band": band, "security": security, "channel": channel}


def test_group_by_ssid_strongest_first_counting_hidden_ones():
    scanned = [
        _point("home", -70, "2.4GHz"),
        _point("home", -60, "5GHz"),
        _point("cafe", -50, "2.4GHz"),
        {"rssi": -40},
        _point("\x04\x00", -60, "2.4GHz"),
    ]
    networks, hidden = wifi.group(scanned, saved=["home"], current="home")
    assert [(n.ssid, n.rssi, n.saved, n.current) for n in networks] == [
        ("cafe", -50, False, False),
        ("home", -60, True, True),
    ]
    assert hidden == 2
    assert "also 2.4GHz at -70 dBm" in wifi.describe_network(networks[1])


def test_best_skips_unsaved_secured_networks_and_prefers_5ghz_within_5_db():
    scanned = [
        _point("neighbour", -40, "5GHz"),
        _point("home-2g", -55, "2.4GHz"),
        _point("home-5g", -59, "5GHz"),
        _point("cafe", -70, "2.4GHz", security="open"),
    ]
    networks, _ = wifi.group(scanned, saved=["home-2g", "home-5g"], current=None)
    choice = wifi.choose_best(networks)
    assert choice.network.ssid == "home-5g" and "within 5 dB" in choice.reason


def test_best_keeps_the_strongest_when_5ghz_is_much_weaker():
    scanned = [_point("home-2g", -50, "2.4GHz"), _point("home-5g", -70, "5GHz"), _point("cafe", -45, "2.4GHz", "open")]
    networks, _ = wifi.group(scanned, saved=["home-2g", "home-5g"], current=None)
    assert wifi.choose_best(networks).network.ssid == "cafe"


def test_no_candidate_when_nothing_is_saved_or_open():
    networks, _ = wifi.group([_point("neighbour", -40, "5GHz")], saved=[], current=None)
    assert wifi.choose_best(networks) is None

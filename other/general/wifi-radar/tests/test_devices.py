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

"""What a host says, read into checks with the thresholds in the settings."""

from conftest import answers

from hosts.health import probe, sites
from hosts.health.checks import host_checks, site_checks, slow_queries
from hosts.health.settings import Settings, from_env

OUT = """\
cores=2
load=0.06 4.50 0.00
uptime=4540000.12
mem_total=6063936
mem_available=303196
disk=45% /
disk=85% /var
disk=95% /data
apache=apache2 active
apache_http=403
vhost=80 _
vhost=80 heartbeat.lo9i.com.ar
vhost=80 lo9i.com.ar
vhost=443 lo9i.com.ar
vhost=443 *.zohartours.com
mysql=mysql active
mysql_ping=mysqld is alive
mysql_slow_queries=7
mysql_threads_connected=130
mysql_max_connections=151
"""


def levels(checks):
    return {c.key: (c.level, c.value) for c in checks}


def test_a_host_is_judged_by_the_thresholds():
    facts = probe.parse("sigsegv", OUT)
    got = levels(host_checks(facts, Settings()))
    assert got == {
        "sigsegv:online": ("ok", "up 52 d 13 h"),
        "sigsegv:cpu": ("warn", "2.25 per core"),
        "sigsegv:memory": ("warn", "95%"),
        "sigsegv:disk:/": ("ok", "45%"),
        "sigsegv:disk:/var": ("warn", "85%"),
        "sigsegv:disk:/data": ("crit", "95%"),
        "sigsegv:apache": ("ok", "running"),
        "sigsegv:mysql": ("ok", "running"),
        "sigsegv:mysql:connections": ("warn", "86%"),
    }
    assert slow_queries(facts) == 7


def test_services_down():
    out = "cores=1\nload=0 0 0\napache=apache2 failed\nmysql=mysql active\nmysql_ping=error: 'Can't connect'\n"
    got = levels(host_checks(probe.parse("h", out), Settings()))
    assert got["h:apache"] == ("crit", "failed")
    assert got["h:mysql"] == ("crit", "not answering")
    out = "cores=1\nload=0 0 0\napache=apache2 active\napache_http=000\n"
    assert levels(host_checks(probe.parse("h", out), Settings()))["h:apache"] == ("crit", "not answering")


def test_a_host_without_apache_or_mysql_has_no_such_checks():
    keys = levels(host_checks(probe.parse("h", "cores=1\nload=0 0 0\n"), Settings()))
    assert set(keys) == {"h:online", "h:cpu"}


def test_an_unreachable_host_says_why():
    facts = probe.Facts("h", error="it didn't answer", pings=False)
    [check] = host_checks(facts, Settings())
    assert (check.key, check.level) == ("h:online", "crit")
    assert "ping either" in check.note


def test_sites_are_found_in_apache():
    vhosts = probe.parse("sigsegv", OUT).vhosts
    assert sites.discover(vhosts) == ["https://lo9i.com.ar/", "http://heartbeat.lo9i.com.ar/"]


def test_sites_are_judged_by_status_and_time():
    answers = [
        sites.Answer("https://a/", 200, 100),
        sites.Answer("https://b/", 302, 4000),
        sites.Answer("https://c/", 502, 50),
        sites.Answer("https://d/", error="no answer within 20 s"),
        sites.Answer("https://e/", 200, 90, certificate="its certificate chain is incomplete"),
    ]
    got = [(c.level, c.value) for c in site_checks(answers, Settings(), "sites")]
    assert got == [
        ("ok", "HTTP 200"), ("warn", "4000 ms"), ("crit", "HTTP 502"), ("crit", "down"), ("warn", "HTTP 200"),
    ]  # fmt: skip


def test_settings_default_when_empty_or_unreadable():
    assert from_env({}) == Settings()
    s = from_env({
        "HEALTH_INTERVAL": "abc", "HEALTH_SITES": "example.com http://b.com/x",
        "HEALTH_DISK_WARN": "70%", "HEALTH_LOAD": "1,5",
    })  # fmt: skip
    assert s.interval_minutes == 5
    assert s.sites == ("https://example.com/", "http://b.com/x")
    assert (s.disk_warn, s.load_per_core) == (70, 1.5)


async def test_a_host_is_asked_over_the_plugins_own_ssh(ssh, monkeypatch):
    ssh.answers[probe.SCRIPT] = answers(0, OUT)
    facts = await probe.gather("sigsegv", ssh, "sigsegv.example")
    assert facts.reached and facts.values["cores"] == "2"
    assert ssh.calls == [("sigsegv", probe.SCRIPT, ())]


async def test_when_ssh_fails_it_says_why_and_whether_it_pings(ssh, monkeypatch):
    pinged = []

    async def ping(address):
        pinged.append(address)
        return True

    monkeypatch.setattr(probe, "ping", ping)
    ssh.answers[probe.SCRIPT] = answers(255, "", "ssh: connect to host x port 22: Connection refused")
    facts = await probe.gather("sigsegv", ssh, "sigsegv.example")
    assert (facts.reached, facts.pings, pinged) == (False, True, ["sigsegv.example"])
    [check] = host_checks(facts, Settings())
    assert "refused the connection" in check.note and "answers ping" in check.note

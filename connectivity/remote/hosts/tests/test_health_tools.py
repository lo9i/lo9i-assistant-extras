"""The health tools, the Monitoring switch, the health card on the Hosts page, and bringing in what the
server-health plugin had found."""

import json

import pytest
from conftest import answers
from fastapi.testclient import TestClient

from hosts import db, mcp_server, service
from hosts.health import expiry, migrate, monitor, notify, probe, sites
from hosts.health.checks import Check
from hosts.health.folder import folder
from hosts.health.monitor import Monitor, Report, State
from hosts.health.settings import Settings
from hosts.web.app import create_app

CHECKS = [
    Check("pi:online", "pi", "online", "ok", "up 3 d 2 h"),
    Check("pi:disk:/", "pi", "disk /", "crit", "95%", "limit 90%"),
    Check("pi:memory", "pi", "memory", "warn", "92%", "limit 90%"),
    Check("pi:site:https://a.com/", "pi", "https://a.com/", "ok", "HTTP 200", "80 ms"),
    Check("pi:cert:a.com", "pi", "certificate a.com", "ok", "100 days left", "expires 2027-03-23"),
    Check("domains:domain:a.com", "domains", "domain a.com", "unknown", "unknown", "no RDAP server for it"),
    Check("nas:online", "nas", "online", "ok", "up 1 d 0 h"),
]


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    """The plugin's data folder inside lo9i's of the test (data/hosts), so server-health's is data/server-health."""
    monkeypatch.setenv("HOSTS_DB", str(tmp_path / "data" / "hosts" / "hosts.db"))


def saved() -> State:
    state = State(monitor.state_path())
    state.report = Report(1_700_000_000, CHECKS, discovered={"pi": ["https://a.com/"]}, slow_queries={"pi": 7})
    state.alert = {"at": 1_700_000_000, "text": "Server health: a problem", "deliveries": [
        {"channel": "telegram", "ok": True, "detail": "sent to your chat (1 message(s))"},
        {"channel": "email", "ok": False, "detail": "No email account is set up."}]}  # fmt: skip
    state.save()
    return state


def test_health_status():
    saved()
    status = mcp_server.health_status()
    assert status["problems"] == ["pi disk /: 95% (limit 90%)", "pi memory: 92% (limit 90%)"]
    assert "MySQL slow queries since it started: 7" in status["report"]
    assert "❔ domain a.com: unknown" in status["report"]
    assert status["last_alert"]["deliveries"][1] == {
        "channel": "email", "ok": False, "detail": "No email account is set up."}  # fmt: skip


def test_no_check_yet():
    assert "No automatic check" in mcp_server.health_status()["report"]


async def test_check_health_checks_watched_hosts_fresh_without_alerting(monkeypatch, ssh):
    ssh.answers[probe.SCRIPT] = answers(0, "cores=2\nload=0.1 0.1 0.1\n")
    asked = {}

    async def online():
        return True

    async def check(urls, slow_ms=3000):
        return [sites.Answer(u, 200, 50) for u in urls]

    async def refresh(cache, urls, s, fresh=False, now=None):
        asked["fresh"] = fresh

    monkeypatch.setattr(monitor, "online", online)
    monkeypatch.setattr(sites, "check", check)
    monkeypatch.setattr(expiry, "refresh", refresh)
    monkeypatch.setattr(mcp_server, "OpenSsh", lambda: ssh)
    assert "No host's monitoring is on" in (await mcp_server.check_health())["report"]
    await service.set_monitored("pi", True)
    result = await mcp_server.check_health()
    assert "pi:" in result["report"] and "nas:" not in result["report"]
    assert asked["fresh"] is True
    # Any host by name, watched or not.
    result = await mcp_server.check_health("nas")
    assert "nas:" in result["report"]
    assert [host for host, _, _ in ssh.calls] == ["pi", "nas"]
    assert State(monitor.state_path()).report is None


async def test_the_switch_is_off_until_turned_on_and_follows_a_rename():
    assert await service.monitored_hosts() == []
    await service.set_monitored("pi", True)
    assert [h.name for h in await service.monitored_hosts()] == ["pi"]
    await service.change_host("pi", "raspberry", await service.details("pi"))
    assert [h.name for h in await service.monitored_hosts()] == ["raspberry"]


@pytest.fixture
def page(fake_herdr):
    sent = []

    async def send(text):
        sent.append(text)
        return [notify.Delivery("telegram", True, "sent")]

    async def targets():
        return [(h.name, h.address.hostname) for h in await service.monitored_hosts()]

    watcher = Monitor(saved(), Settings(), send, targets, None)
    client = TestClient(create_app(fake_herdr, monitor=watcher, watch=False))
    return client, watcher


async def test_the_card_shows_a_watched_hosts_health(page):
    client, _ = page
    await service.set_monitored("pi", True)
    card = client.get("/hosts/pi/health").text
    assert 'aria-checked="true"' in card
    assert "pill--danger" in card and "disk /: 95%" in card  # critical: red
    assert "pill--warning" in card and "memory: 92%" in card  # a warning: amber, never red
    assert card.count("pill--danger") == 1
    assert "certificate a.com" in card and "expires 2027-03-23" in card
    assert "domain a.com" in card and "status-dot offline" in card
    assert "nas" not in card.split("Health")[1].split("Last alert")[0].replace("Watch nas", "")
    assert "sent on telegram" in card
    assert '<span class="warn-text">not sent on email: No email account is set up.</span>' in card


async def test_an_unwatched_host_shows_only_its_switch(page):
    client, _ = page
    card = client.get("/hosts/nas/health").text
    assert 'aria-checked="false"' in card and "Not watched" in card and "up 1 d" not in card


async def test_the_switch_and_check_now(page, monkeypatch):
    client, watcher = page
    rounds = []

    async def now():
        rounds.append(1)
        return watcher.state.report

    monkeypatch.setattr(watcher, "now", now)
    card = client.post("/hosts/nas/health/monitoring?on=1").text
    assert 'aria-checked="true"' in card
    assert [h.name for h in await service.monitored_hosts()] == ["nas"]
    client.post("/hosts/nas/health/check")
    client.post("/hosts/nas/health/monitoring?on=0")
    assert await service.monitored_hosts() == []
    assert len(rounds) == 2


def test_the_details_and_the_terminal_page_have_the_card(page):
    client, _ = page
    assert "hosts/pi/health" in client.get("/hosts/pi/details").text
    terminal = client.get("/hosts/pi").text
    assert 'id="health-toggle"' in terminal and "hosts/pi/health" in terminal


async def test_server_healths_findings_are_brought_in_once():
    await service.all_hosts()
    old = folder().parent.parent / "server-health"
    old.mkdir(parents=True)
    report = {"checked_at": 1.0, "checks": [c.as_dict() for c in CHECKS[:2]]}
    levels = {"pi:site:http://admin.a.com/": "crit"}
    alert = {"at": 1.0, "text": "Server health: a problem", "to": "you"}
    (old / "state.json").write_text(json.dumps({"levels": levels, "report": report, "alert": alert}))
    (old / "expiry.json").write_text(json.dumps({"certs": {"a.com:443": {"expires": "2027-03-23T00:00:00+00:00"}}}))
    conn = db.connect()
    try:
        assert migrate.from_server_health(conn) == ["pi"]
        assert migrate.from_server_health(conn) == []
    finally:
        conn.close()
    state = State(monitor.state_path())
    assert state.levels == levels and state.alert == alert
    assert expiry.Cache(expiry.cache_path()).certs["a.com:443"]["expires"] == "2027-03-23T00:00:00+00:00"
    assert [h.name for h in await service.monitored_hosts()] == ["pi"]


async def test_without_server_health_nothing_is_brought_in():
    await service.all_hosts()
    conn = db.connect()
    try:
        assert migrate.from_server_health(conn) == []
    finally:
        conn.close()
    assert await service.monitored_hosts() == []


async def test_the_page_starts_from_what_was_brought_in(fake_herdr, monkeypatch):
    """The monitor is made before the page starts; what server-health had told must be its state once it runs, or
    its first round tells it all again."""
    await service.all_hosts()
    old = folder().parent.parent / "server-health"
    old.mkdir(parents=True)
    levels = {"pi:site:http://admin.a.com/": "crit"}
    (old / "state.json").write_text(json.dumps({"levels": levels, "report": {"checked_at": 1.0, "checks": [
        CHECKS[0].as_dict()]}, "alert": {"at": 1.0, "text": "told", "to": "you"}}))  # fmt: skip

    async def later(self, first_delay=0):
        return None

    monkeypatch.setattr(Monitor, "run", later)
    app = create_app(fake_herdr)
    with TestClient(app):
        assert app.state.monitor.state.levels == levels
        assert app.state.monitor.state.alert["text"] == "told"


async def test_the_ask_card_gets_the_picked_hosts_health(page):
    client, _ = page
    await service.set_monitored("pi", True)
    context = client.get("/hosts/pi/ask-context").text
    assert context.startswith("The host picked on the Hosts page: pi (lo9i@lo9i-pi.local).")
    assert "Problems: pi disk /: 95% (limit 90%); pi memory: 92% (limit 90%)" in context
    assert "certificate a.com 100 days left (expires 2027-03-23)" in context
    assert "disk / 95% [crit]" in context and "domain a.com unknown [unknown]" in context
    assert "Last alert, sent on telegram; not sent on email (No email account is set up.)" in context
    assert "nas" not in context
    unwatched = client.get("/hosts/nas/ask-context").text
    assert "nas" in unwatched and "monitoring is off" in unwatched and "disk" not in unwatched
    assert client.get("/hosts/nobody/ask-context").status_code == 404


def test_the_ask_card_is_on_the_hosts_page_and_beside_the_terminal(page):
    client, _ = page
    hosts = client.get("/").text
    assert '<div id="ask" data-ask></div>' in hosts and "/_lo9i/ask-card.js" in hosts and "ask.js" in hosts
    # Outside the picked host's cards, which change as rows are clicked.
    assert hosts.index('id="ask"') > hosts.index('id="details"')
    terminal = client.get("/hosts/pi").text
    assert 'data-ask data-host="pi"' in terminal and "/_lo9i/ask-card.js" in terminal

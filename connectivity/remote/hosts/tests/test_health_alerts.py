"""Alerts go out only when a check's level changes: once when a problem appears, once when it's back to normal,
never again while it stays as it was."""

import pytest

from hosts.health import alerts, monitor, notify
from hosts.health.checks import Check
from hosts.health.monitor import Report, State, check_round
from hosts.health.settings import Settings


def disk(level: str, used: str = "92%", host: str = "sigsegv") -> Check:
    return Check(f"{host}:disk:/", host, "disk /", level, used, "limit 90%" if level != "ok" else "")


def online(host: str = "sigsegv", up: bool = True) -> Check:
    return Check(f"{host}:online", host, "online", "ok" if up else "crit", "up" if up else "unreachable")


def site(level: str, url: str = "https://a.com/") -> Check:
    return Check(f"sigsegv:site:{url}", "sigsegv", url, level, "HTTP 200" if level == "ok" else "HTTP 502")


def test_a_new_problem_is_told():
    levels, changes = alerts.compare({}, [online(), disk("crit")], {"sigsegv"})
    assert levels == {"sigsegv:disk:/": "crit"}
    assert [c.check.key for c in changes] == ["sigsegv:disk:/"]
    assert alerts.message(changes) == "Server health: a problem\n🔴 sigsegv disk /: 92% (limit 90%)"


def test_a_problem_that_stays_is_not_told_again():
    levels, _ = alerts.compare({}, [disk("crit")], {"sigsegv"})
    for _ in range(3):
        levels, changes = alerts.compare(levels, [disk("crit", "93%")], {"sigsegv"})
        assert changes == []
    assert levels == {"sigsegv:disk:/": "crit"}


def test_getting_better_or_worse_is_told():
    _, changes = alerts.compare({"sigsegv:disk:/": "warn"}, [disk("crit")], {"sigsegv"})
    assert [(c.before, c.check.level) for c in changes] == [("warn", "crit")]


def test_back_to_normal_is_told_once():
    levels, changes = alerts.compare({"sigsegv:disk:/": "crit"}, [disk("ok", "40%")], {"sigsegv"})
    assert levels == {}
    assert alerts.message(changes) == "Back to normal:\n✅ sigsegv disk /: 40%"
    _, changes = alerts.compare(levels, [disk("ok", "40%")], {"sigsegv"})
    assert changes == []


def test_ok_checks_say_nothing_the_first_time():
    assert alerts.compare({}, [online(), disk("ok")], {"sigsegv"}) == ({}, [])


def test_an_unreached_host_keeps_its_problems_without_telling_them_recovered():
    before = {"sigsegv:disk:/": "crit"}
    levels, changes = alerts.compare(before, [online(up=False)], set())
    assert levels == {"sigsegv:disk:/": "crit", "sigsegv:online": "crit"}
    assert [c.check.key for c in changes] == ["sigsegv:online"]
    # Back: only its coming back is told; the disk is still full, so nothing about it.
    levels, changes = alerts.compare(levels, [online(), disk("crit")], {"sigsegv"})
    assert [(c.check.key, c.recovered) for c in changes] == [("sigsegv:online", True)]
    assert levels == {"sigsegv:disk:/": "crit"}


def test_a_check_gone_from_a_host_that_was_reached_is_forgotten_silently():
    levels, changes = alerts.compare({"sigsegv:site:https://old.com/": "crit"}, [online()], {"sigsegv"})
    assert (levels, changes) == ({}, [])


def test_problems_and_recoveries_in_one_message():
    _, changes = alerts.compare({"sigsegv:disk:/": "crit"}, [disk("ok", "40%"), site("crit")], {"sigsegv"})
    assert alerts.message(changes) == (
        "Server health: a problem\n🔴 https://a.com/: HTTP 502\n\nBack to normal:\n✅ sigsegv disk /: 40%"
    )


class Rounds:
    """check_round with each round's checks given, and the alerts it sends kept."""

    def __init__(self, tmp_path, monkeypatch):
        self.state = State(tmp_path / "state.json")
        self.sent: list[str] = []
        # The channels that don't take alerts now, with why.
        self.failing: dict[str, str] = {}
        self.checks: list[Check] = []
        # The watched hosts, with their hostnames.
        self.hosts = [("sigsegv", "sigsegv.example")]
        monkeypatch.setattr(monitor, "run_checks", self._run_checks)

    async def _run_checks(self, s, hosts, ssh, discovered=None, fresh=False):
        return Report(1.0, list(self.checks), {c.scope for c in self.checks if c.key.endswith(":online")})

    async def send(self, text: str) -> list[notify.Delivery]:
        done = [notify.Delivery(c, c not in self.failing, self.failing.get(c, "sent")) for c in ("telegram", "email")]
        if any(d.ok for d in done):
            self.sent.append(text)
        return done

    async def round(self, *checks: Check) -> None:
        self.checks = list(checks)
        await check_round(self.state, Settings(), self.send, self.hosts, None)


@pytest.fixture
def rounds(tmp_path, monkeypatch):
    return Rounds(tmp_path, monkeypatch)


async def test_every_interval_tells_only_changes(rounds):
    await rounds.round(online(), disk("ok"))
    await rounds.round(online(), disk("crit"))
    await rounds.round(online(), disk("crit"))
    await rounds.round(online(), disk("crit"))
    await rounds.round(online(), disk("ok", "40%"))
    await rounds.round(online(), disk("ok", "40%"))
    assert len(rounds.sent) == 2
    assert rounds.sent[0].startswith("Server health: a problem")
    assert rounds.sent[1].startswith("Back to normal")


async def test_what_was_told_survives_a_restart(rounds, tmp_path):
    await rounds.round(online(), disk("crit"))
    rounds.state = State(tmp_path / "state.json")
    await rounds.round(online(), disk("crit"))
    assert len(rounds.sent) == 1


async def test_an_alert_no_channel_took_is_tried_again(rounds):
    rounds.failing = {"telegram": "Telegram is offline.", "email": "No email account is set up."}
    await rounds.round(online(), disk("crit"))
    assert monitor.delivered(rounds.state.alert) == (
        [],
        [("telegram", "Telegram is offline."), ("email", "No email account is set up.")],
    )
    assert rounds.state.levels == {}
    rounds.failing = {}
    await rounds.round(online(), disk("crit"))
    await rounds.round(online(), disk("crit"))
    assert len(rounds.sent) == 1
    assert monitor.delivered(rounds.state.alert) == (["telegram", "email"], [])


async def test_one_channel_failing_doesnt_stop_the_other(rounds):
    """Sent on Telegram, the email failing: told, so not sent again, and the failure kept for the page and tools."""
    rounds.failing = {"email": "The server said no."}
    await rounds.round(online(), disk("crit"))
    await rounds.round(online(), disk("crit"))
    assert len(rounds.sent) == 1
    assert rounds.state.levels == {"sigsegv:disk:/": "crit"}
    assert monitor.delivered(State(rounds.state.path).alert) == (["telegram"], [("email", "The server said no.")])


async def test_nothing_is_told_while_this_computer_is_offline(rounds, monkeypatch):
    await rounds.round(online(), disk("crit"))

    async def offline(s, hosts, ssh, discovered=None, fresh=False):
        return Report(2.0, offline=True)

    monkeypatch.setattr(monitor, "run_checks", offline)
    await check_round(rounds.state, Settings(), rounds.send, rounds.hosts, None)
    assert len(rounds.sent) == 1
    assert rounds.state.levels == {"sigsegv:disk:/": "crit"}


async def test_a_host_switched_off_is_forgotten_without_telling(rounds):
    await rounds.round(online(), disk("crit"))
    rounds.hosts = []
    await rounds.round()
    assert rounds.state.levels == {}
    assert len(rounds.sent) == 1
    # Switched on again with the disk still full: told again, as a new problem.
    rounds.hosts = [("sigsegv", "sigsegv.example")]
    await rounds.round(online(), disk("crit"))
    assert len(rounds.sent) == 2


async def test_its_sites_disappear_with_it_but_listed_sites_stay(rounds):
    listed = Check("sites:site:https://b.com/", "sites", "https://b.com/", "crit", "HTTP 502")
    await rounds.round(online(), site("crit"), listed)
    rounds.hosts = []
    rounds.checks = [listed]
    await check_round(rounds.state, Settings(), rounds.send, [], None)
    assert rounds.state.levels == {"sites:site:https://b.com/": "crit"}

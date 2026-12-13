"""Certificates' and domains' expiry: thresholds, the daily cache, one domain per registrable name, RDAP and whois
parsing, and dates that can't be read, which show as unknown and are never alerted on."""

from datetime import date

import pytest

from server_health import alerts, expiry
from server_health.checks import Check
from server_health.monitor import Report
from server_health.settings import Settings, from_env

TODAY = date(2026, 12, 13)
SITES = [
    "https://propadmin.com.ar/",
    "http://admin.propadmin.com.ar/",
    "https://lo9i.com.ar/",
    "http://heartbeat.lo9i.com.ar/",
    "https://app.zohartours.com/",
    "https://zohartours.com/",
    "https://zohartours.com:8443/x",
    "http://10.0.0.5/",
]

# NIC Argentina's answer for a .com.ar (rdap.nic.ar), trimmed.
RDAP_AR = {
    "objectClassName": "domain",
    "ldhName": "propadmin.com.ar",
    "events": [
        {"eventAction": "registration", "eventDate": "2020-05-05T12:58:30+00:00"},
        {"eventAction": "expiration", "eventDate": "2027-05-05T09:00:00+00:00"},
        {"eventAction": "last changed", "eventDate": "2020-05-05T13:00:40+00:00"},
    ],
}
# Verisign's for a .com.
RDAP_COM = {
    "ldhName": "ZOHARTOURS.COM",
    "events": [
        {"eventAction": "registration", "eventDate": "2001-03-03T20:21:41Z"},
        {"eventAction": "expiration", "eventDate": "2027-03-03T20:21:41Z"},
    ],
}
BOOTSTRAP = {"services": [[["com", "net"], ["https://rdap.verisign.com/com/v1/"]]]}


def test_registrable_domains_once_each():
    assert expiry.registrable("admin.propadmin.com.ar") == "propadmin.com.ar"
    assert expiry.registrable("app.zohartours.com") == "zohartours.com"
    assert expiry.registrable("10.0.0.5") is None
    assert expiry.registrable("localhost") is None
    assert expiry.domains(SITES) == ["propadmin.com.ar", "lo9i.com.ar", "zohartours.com"]


def test_certificates_of_https_sites_once_each():
    assert expiry.certificates(SITES) == [
        ("propadmin.com.ar", 443), ("lo9i.com.ar", 443), ("app.zohartours.com", 443), ("zohartours.com", 443),
        ("zohartours.com", 8443),
    ]  # fmt: skip


def test_rdap_parsing():
    assert expiry.parse_rdap(RDAP_AR) == "2027-05-05T09:00:00+00:00"
    assert expiry.parse_rdap(RDAP_COM) == "2027-03-03T20:21:41+00:00"
    assert expiry.parse_rdap({"events": [{"eventAction": "registration", "eventDate": "2020-01-01"}]}) == ""
    assert expiry.parse_rdap({}) == ""


def test_rdap_servers_from_the_bootstrap_and_nic_ar_without_it():
    assert expiry.rdap_base("zohartours.com", BOOTSTRAP) == "https://rdap.verisign.com/com/v1/"
    assert expiry.rdap_base("propadmin.com.ar", BOOTSTRAP) == "https://rdap.nic.ar/"
    assert expiry.rdap_base("propadmin.com.ar", None) == "https://rdap.nic.ar/"
    assert expiry.rdap_base("example.zz", BOOTSTRAP) is None


def test_whois_parsing():
    ar = "domain:\t\tlo9i.com.ar\nregistered:\t2014-01-26 00:00:00\nexpire:\t\t2027-01-26 00:00:00\n"
    assert expiry.parse_whois(ar) == "2027-01-26T00:00:00+00:00"
    com = "   Domain Name: X.COM\n   Registry Expiry Date: 2027-03-03T20:21:41Z\n"
    assert expiry.parse_whois(com) == "2027-03-03T20:21:41+00:00"
    assert expiry.parse_whois("Expiration Date: 03-mar-2027\n") == "2027-03-03T00:00:00+00:00"
    assert expiry.parse_whois("No match for domain") == ""


@pytest.mark.parametrize(
    ("days", "level"), [(90, "ok"), (31, "ok"), (30, "warn"), (8, "warn"), (7, "crit"), (0, "crit"), (-3, "crit")]
)
def test_thresholds(days, level):
    assert expiry.level(days, 30, 7) == level


def test_thresholds_come_from_the_settings():
    s = from_env(
        {"HEALTH_CERT_WARN": "60", "HEALTH_CERT_CRIT": "14", "HEALTH_DOMAIN_WARN": "", "HEALTH_DOMAIN_CRIT": "x"}
    )
    assert (s.cert_warn, s.cert_crit, s.domain_warn, s.domain_crit) == (60, 14, 30, 7)


def cache_with(tmp_path, certs=None, domains=None) -> expiry.Cache:
    c = expiry.Cache(tmp_path / "expiry.json")
    c.certs = certs or {}
    c.domains = domains or {}
    return c


def test_checks_say_days_left_with_the_date(tmp_path):
    c = cache_with(
        tmp_path,
        certs={"lo9i.com.ar:443": {"expires": "2027-01-06T21:58:10+00:00"}},
        domains={
            "lo9i.com.ar": {"expires": "2026-12-18T10:00:00+00:00"},
            "propadmin.com.ar": {"expires": "", "error": "RDAP answered HTTP 404, and whois gives no date"},
        },
    )
    jobs = [("sigsegv", ["https://lo9i.com.ar/", "http://propadmin.com.ar/"])]
    checks = {k.key: k for k in expiry.expiry_checks(c, jobs, Settings(), TODAY)}
    cert = checks["sigsegv:cert:lo9i.com.ar"]
    assert (cert.level, cert.value, cert.note) == ("warn", "24 days left", "expires 2027-01-06")
    assert cert.line() == "certificate lo9i.com.ar: 24 days left (expires 2027-01-06)"
    domain = checks["domains:domain:lo9i.com.ar"]
    assert (domain.level, domain.line()) == ("crit", "domain lo9i.com.ar: 5 days left (expires 2026-12-18)")
    unknown = checks["domains:domain:propadmin.com.ar"]
    assert (unknown.level, unknown.value) == ("unknown", "unknown")
    assert "RDAP answered HTTP 404" in unknown.note
    report = Report(0, list(checks.values()))
    assert [c.key for c in report.problems] == ["sigsegv:cert:lo9i.com.ar", "domains:domain:lo9i.com.ar"]
    assert "❔ domain propadmin.com.ar: unknown" in report.text()
    assert "Domains:" in report.text()


def test_an_unknown_expiry_is_never_alerted_and_keeps_the_last_level():
    unknown = Check("domains:domain:x.com", "domains", "domain x.com", "unknown", "unknown", "no RDAP")
    assert alerts.compare({}, [unknown], {"domains"}) == ({}, [])
    # A domain in warning whose lookup then fails: no recovery told, its warning kept.
    levels, changes = alerts.compare({"domains:domain:x.com": "warn"}, [unknown], {"domains"})
    assert (levels, changes) == ({"domains:domain:x.com": "warn"}, [])


def test_crossing_a_threshold_is_told_once_with_the_date():
    def domain(days_left: int, level: str) -> Check:
        return Check("domains:domain:x.com", "domains", "domain x.com", level, f"{days_left} days left",
                     "expires 2027-01-10")  # fmt: skip

    levels, changes = alerts.compare({}, [domain(28, "warn")], {"domains"})
    assert alerts.message(changes) == "Server health: a problem\n⚠️ domain x.com: 28 days left (expires 2027-01-10)"
    levels, changes = alerts.compare(levels, [domain(27, "warn")], {"domains"})
    assert changes == []
    levels, changes = alerts.compare(levels, [domain(7, "crit")], {"domains"})
    assert [c.check.level for c in changes] == ["crit"]
    levels, changes = alerts.compare(levels, [domain(365, "ok")], {"domains"})
    assert alerts.message(changes).startswith("Back to normal:\n✅ domain x.com: 365 days left")


class Lookups:
    """expiry.refresh with the network replaced, counting each lookup."""

    def __init__(self, monkeypatch):
        self.certs: list[str] = []
        self.domains: list[str] = []
        monkeypatch.setattr(expiry, "certificate", self.certificate)
        monkeypatch.setattr(expiry, "domain", self.domain)
        monkeypatch.setattr(expiry, "BOOTSTRAP", "http://127.0.0.1:9/")  # unreachable: NIC.ar's is known anyway

    async def certificate(self, host, port=443):
        self.certs.append(host)
        return expiry.Found("2027-04-02T23:59:59+00:00", source="tls")

    async def domain(self, name, client, bootstrap):
        self.domains.append(name)
        return expiry.Found("2027-05-05T09:00:00+00:00", source="rdap")


async def test_looked_up_at_most_once_a_day(tmp_path, monkeypatch):
    lookups = Lookups(monkeypatch)
    sites = ["https://propadmin.com.ar/", "http://admin.propadmin.com.ar/"]
    c = expiry.Cache(tmp_path / "expiry.json")
    await expiry.refresh(c, sites, now=1000.0)
    assert (lookups.certs, lookups.domains) == (["propadmin.com.ar"], ["propadmin.com.ar"])
    # Every interval that day: nothing looked up, the dates read from the file.
    for hours in (1, 6, 23):
        c = expiry.Cache(tmp_path / "expiry.json")
        await expiry.refresh(c, sites, now=1000.0 + hours * 3600)
    assert len(lookups.certs) == 1 and len(lookups.domains) == 1
    assert c.domains["propadmin.com.ar"]["expires"] == "2027-05-05T09:00:00+00:00"
    # A new site is looked up at once; the others wait for their day.
    await expiry.refresh(c, [*sites, "https://lo9i.com.ar/"], now=1000.0 + 7200)
    assert lookups.certs == ["propadmin.com.ar", "lo9i.com.ar"]
    # A day later, again.
    await expiry.refresh(c, sites, now=1000.0 + 86400)
    assert lookups.certs.count("propadmin.com.ar") == 2
    # check_health's: fresh, whatever the cache says.
    await expiry.refresh(c, sites, fresh=True, now=1000.0 + 86401)
    assert lookups.certs.count("propadmin.com.ar") == 3 and lookups.domains.count("propadmin.com.ar") == 3


async def test_a_failed_lookup_is_unknown_and_kept_for_the_day(tmp_path, monkeypatch):
    lookups = Lookups(monkeypatch)

    async def nothing(name, client, bootstrap):
        lookups.domains.append(name)
        return expiry.Found(error="no RDAP server for it, and whois gives no date")

    monkeypatch.setattr(expiry, "domain", nothing)
    c = expiry.Cache(tmp_path / "expiry.json")
    await expiry.refresh(c, ["http://example.zz/"], now=0.0)
    await expiry.refresh(c, ["http://example.zz/"], now=3600.0)
    assert lookups.domains == ["example.zz"]
    [check] = expiry.expiry_checks(c, [("sites", ["http://example.zz/"])], Settings(), TODAY)
    assert check.level == "unknown"


async def test_rdap_first_then_whois(monkeypatch):
    import httpx

    asked = []

    def answer(request):
        asked.append(str(request.url))
        if request.url.host == "rdap.nic.ar":
            return httpx.Response(200, json=RDAP_AR)
        return httpx.Response(404)

    async def whois(name):
        return "Registry Expiry Date: 2027-03-03T20:21:41Z\n" if name == "zohartours.com" else ""

    monkeypatch.setattr(expiry, "whois", whois)
    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
        ar = await expiry.domain("propadmin.com.ar", client, None)
        com = await expiry.domain("zohartours.com", client, BOOTSTRAP)
        none = await expiry.domain("example.com", client, BOOTSTRAP)
    assert asked[0] == "https://rdap.nic.ar/domain/propadmin.com.ar"
    assert (ar.expires, ar.source) == ("2027-05-05T09:00:00+00:00", "rdap")
    assert (com.expires, com.source) == ("2027-03-03T20:21:41+00:00", "whois")
    assert none.expires == "" and "RDAP answered HTTP 404" in none.error

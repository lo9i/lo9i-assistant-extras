"""When things expire: each HTTPS site's certificate (its notAfter) and the registration of each site's domain (its
registrable domain, so admin.propadmin.com.ar and propadmin.com.ar are one: propadmin.com.ar). A domain's date comes
from RDAP, the registry IANA's bootstrap names for its TLD (.ar's is NIC Argentina's, rdap.nic.ar, even if the
bootstrap can't be read), or from whois when RDAP has none.

Dates change rarely, so they're kept in {data}/expiry.json (Cache) and each round counts the days left down from the
saved date (`due` says when to look one up again):

- one with a saved date is left alone while its days left are above its warning threshold (cert_warn, domain_warn,
  as the settings say in that round, so a changed threshold applies at once);
- inside that window, or past expiry, it's looked up again at most once a day, so a renewal is noticed (and told
  as recovered);
- a new one (never looked up) at once; one whose lookup failed (unknown) again at most once a day.

check_health looks everything up fresh. A date that can't be read is unknown: shown, never alerted on. A lookup that
fails for one with a saved date keeps that date."""

import asyncio
import contextlib
import ipaddress
import json
import os
import re
import ssl
import time
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from cryptography import x509
from publicsuffixlist import PublicSuffixList

from .checks import Check, Level
from .settings import Settings

BOOTSTRAP = "https://data.iana.org/rdap/dns.json"
# Registries whose RDAP is known, for a TLD the bootstrap lacks or when it can't be read.
KNOWN_RDAP = {"ar": "https://rdap.nic.ar/"}
DAY_SECONDS = 86400.0
TIMEOUT = 20.0


@dataclass(frozen=True)
class Found:
    """A certificate's or domain's expiry, or why it couldn't be read."""

    expires: str = ""  # ISO 8601, UTC
    error: str = ""
    source: str = ""

    def as_dict(self) -> dict[str, str]:
        return {"expires": self.expires, "error": self.error, "source": self.source}


@cache
def _suffixes() -> PublicSuffixList:
    return PublicSuffixList()


def registrable(host: str) -> str | None:
    """The domain one registers (propadmin.com.ar for admin.propadmin.com.ar); None for an address or a bare name."""
    host = host.strip(".").lower()
    with contextlib.suppress(ValueError):
        ipaddress.ip_address(host)
        return None
    return _suffixes().privatesuffix(host) if "." in host else None


def certificates(urls: Iterable[str]) -> list[tuple[str, int]]:
    """The (host, port) of each HTTPS site, once each."""
    found = []
    for url in urls:
        parts = urlsplit(url)
        if parts.scheme == "https" and parts.hostname:
            found.append((parts.hostname.lower(), parts.port or 443))
    return list(dict.fromkeys(found))


def domains(urls: Iterable[str]) -> list[str]:
    names = (registrable(urlsplit(u).hostname or "") for u in urls)
    return list(dict.fromkeys(n for n in names if n))


# Certificates.


async def certificate(host: str, port: int = 443) -> Found:
    """The notAfter of the certificate the site sends, read without verifying it (an expired or incomplete one still
    has a date; the site check says whether it verifies)."""
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port, ssl=context, server_hostname=host), TIMEOUT
        )
    except (OSError, TimeoutError, ssl.SSLError) as e:
        return Found(error=f"can't connect: {e or type(e).__name__}")
    try:
        der = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
    finally:
        writer.close()
    if not der:
        return Found(error="it sent no certificate")
    after = x509.load_der_x509_certificate(der).not_valid_after_utc
    return Found(after.isoformat(), source="tls")


# Domains.


def rdap_base(domain: str, bootstrap: dict[str, Any] | None) -> str | None:
    tld = domain.rsplit(".", 1)[-1].lower()
    for tlds, urls in (bootstrap or {}).get("services", []):
        if tld in tlds and urls:
            return next((u for u in urls if u.startswith("https://")), urls[0])
    return KNOWN_RDAP.get(tld)


def parse_rdap(data: dict[str, Any]) -> str:
    """The `expiration` event's date, as ISO 8601 in UTC; "" when there's none."""
    for event in data.get("events", []):
        if event.get("eventAction") == "expiration" and event.get("eventDate"):
            when = _date(event["eventDate"])
            if when:
                return when.isoformat()
    return ""


# whois writes the date in many ways; these are the usual labels, and .ar's `expire:`.
_WHOIS = re.compile(
    r"^\s*(?:registry expiry date|registrar registration expiration date|expiration date|expiry date|expires on"
    r"|expires|expire|paid-till|renewal date)\s*:\s*(.+?)\s*$",
    re.IGNORECASE | re.MULTILINE,
)


def parse_whois(text: str) -> str:
    for match in _WHOIS.finditer(text):
        when = _date(match.group(1))
        if when:
            return when.isoformat()
    return ""


def _date(text: str) -> datetime | None:
    text = text.strip().replace("Z", "+00:00")
    with contextlib.suppress(ValueError):
        when = datetime.fromisoformat(text)
        return when if when.tzinfo else when.replace(tzinfo=UTC)
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y.%m.%d", "%d-%b-%Y", "%Y/%m/%d", "%d.%m.%Y", "%Y-%m-%d"):
        with contextlib.suppress(ValueError):
            return datetime.strptime(text.split(" (")[0].strip(), pattern).replace(tzinfo=UTC)
    return None


async def domain(name: str, client: httpx.AsyncClient, bootstrap: dict[str, Any] | None) -> Found:
    """RDAP first; whois when RDAP has no registry for it, fails, or gives no date."""
    why = "no RDAP server for it"
    if base := rdap_base(name, bootstrap):
        try:
            response = await client.get(f"{base.rstrip('/')}/domain/{name}", follow_redirects=True)
            if response.status_code == 200:
                if expires := parse_rdap(response.json()):
                    return Found(expires, source="rdap")
                why = "RDAP gives no expiration"
            else:
                why = f"RDAP answered HTTP {response.status_code}"
        except (httpx.HTTPError, ValueError) as e:
            why = f"RDAP failed: {e or type(e).__name__}"
    if expires := parse_whois(await whois(name)):
        return Found(expires, source="whois")
    return Found(error=why + ", and whois gives no date")


async def whois(name: str) -> str:
    try:
        process = await asyncio.create_subprocess_exec(
            "whois", name, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
        out, _ = await asyncio.wait_for(process.communicate(), TIMEOUT)
    except (OSError, TimeoutError):
        return ""
    return out.decode(errors="replace")


# The saved dates.


class Cache:
    """{data}/expiry.json: each certificate's (`host:port`) and domain's last lookup, when, and IANA's bootstrap."""

    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            data = {}
        self.certs: dict[str, dict] = data.get("certs", {})
        self.domains: dict[str, dict] = data.get("domains", {})
        self.checked: dict[str, float] = data.get("checked", {})
        self.bootstrap: dict[str, Any] | None = data.get("bootstrap")

    def save(self) -> None:
        data = {"certs": self.certs, "domains": self.domains, "checked": self.checked, "bootstrap": self.bootstrap}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=1))
        os.replace(temporary, self.path)

    def due(self, key: str, found: dict | None, warn: float, now: float) -> bool:
        """Whether to look `key` up again now (the rules above)."""
        if found is None or key not in self.checked:
            return True
        a_day_ago = now - self.checked[key] >= DAY_SECONDS
        if not found.get("expires"):
            return a_day_ago
        return days_left(found["expires"], datetime.fromtimestamp(now).date()) <= warn and a_day_ago


def cache_path() -> Path:
    return Path(os.environ.get("HEALTH_DATA", "~/.lo9i/data/server-health")).expanduser() / "expiry.json"


async def refresh(c: Cache, urls: Iterable[str], s: Settings, fresh: bool = False, now: float | None = None) -> None:
    """Looks up what's due (Cache.due), or everything when `fresh`, and saves the cache."""
    now = time.time() if now is None else now
    urls = list(urls)
    certs = [
        (h, p) for h, p in certificates(urls)
        if fresh or c.due(f"cert:{h}:{p}", c.certs.get(f"{h}:{p}"), s.cert_warn, now)
    ]  # fmt: skip
    names = [n for n in domains(urls) if fresh or c.due(f"domain:{n}", c.domains.get(n), s.domain_warn, now)]
    if not certs and not names:
        return
    async with httpx.AsyncClient(timeout=TIMEOUT, headers={"User-Agent": "server-health"}) as client:
        if names and (fresh or c.bootstrap is None or now - c.checked.get("bootstrap", 0) >= DAY_SECONDS):
            with contextlib.suppress(httpx.HTTPError, ValueError):
                c.bootstrap = (await client.get(BOOTSTRAP)).raise_for_status().json()
                c.checked["bootstrap"] = now
        found_certs = await asyncio.gather(*(certificate(h, p) for h, p in certs))
        found_names = await asyncio.gather(*(domain(n, client, c.bootstrap) for n in names))
    for (h, p), f in zip(certs, found_certs, strict=True):
        c.certs[f"{h}:{p}"] = _kept(c.certs.get(f"{h}:{p}"), f)
        c.checked[f"cert:{h}:{p}"] = now
    for n, f in zip(names, found_names, strict=True):
        c.domains[n] = _kept(c.domains.get(n), f)
        c.checked[f"domain:{n}"] = now
    c.save()


def _kept(before: dict | None, found: Found) -> dict:
    """The new lookup, unless it failed and a date was saved before: that date stands, with why it wasn't renewed."""
    if not found.expires and before and before.get("expires"):
        return {**before, "error": found.error}
    return found.as_dict()


def days_left(expires: str, today: date) -> int:
    return (datetime.fromisoformat(expires).astimezone(UTC).date() - today).days


# Judging them.


def level(days: int, warn: float, crit: float) -> Level:
    return "crit" if days <= crit else "warn" if days <= warn else "ok"


def expiry_checks(c: Cache, jobs: list[tuple[str, list[str]]], s: Settings, today: date) -> list[Check]:
    """A check per certificate, in its site's scope, and one per domain, in `domains`."""
    out = []
    for scope, urls in jobs:
        for h, p in certificates(urls):
            name = h if p == 443 else f"{h}:{p}"
            out.append(_judged(f"{scope}:cert:{name}", scope, f"certificate {name}", c.certs.get(f"{h}:{p}"),
                               s.cert_warn, s.cert_crit, today))  # fmt: skip
    for n in domains(u for _, urls in jobs for u in urls):
        out.append(_judged(f"domains:domain:{n}", "domains", f"domain {n}", c.domains.get(n), s.domain_warn,
                           s.domain_crit, today))  # fmt: skip
    return out


def _judged(key: str, scope: str, label: str, found: dict | None, warn: float, crit: float, today: date) -> Check:
    expires = (found or {}).get("expires", "")
    if not expires:
        why = (found or {}).get("error") or "not looked up yet"
        return Check(key, scope, label, "unknown", "unknown", why)
    day = datetime.fromisoformat(expires).astimezone(UTC).date()
    days = days_left(expires, today)
    value = f"expired {-days} day{'s' * (days != -1)} ago" if days < 0 else f"{days} day{'s' * (days != 1)} left"
    return Check(key, scope, label, level(days, warn, crit), value, f"expires {day.isoformat()}")

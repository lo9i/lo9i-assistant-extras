"""The plugin's settings: its fields in server.yaml, which lo9i gives its processes as env values, changed in its
details in Plugins. Every one may be left empty, which means its default here; a value that doesn't read as one
(a word where a number goes) is taken as empty too, so a typo never stops the checks."""

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    # The hosts, by their name in ~/.ssh/config.
    hosts: tuple[str, ...] = ("sigsegv",)
    interval_minutes: float = 5
    # The sites to check; none means the ones each host's Apache serves by name (sites.discover).
    sites: tuple[str, ...] = ()
    disk_warn: float = 80
    disk_crit: float = 90
    memory_warn: float = 90
    # The 5-minute load average divided by the host's cores.
    load_per_core: float = 2.0
    site_ms: float = 3000
    mysql_connections: float = 80
    # Days left before a site's certificate, or its domain's registration, expires.
    cert_warn: float = 30
    cert_crit: float = 7
    domain_warn: float = 30
    domain_crit: float = 7
    # Who gets the alerts on WhatsApp: a phone number with its country code, or "" for the user's own chat.
    whatsapp_to: str = ""


def from_env(env: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if env is None else env
    d = Settings()
    return Settings(
        hosts=_words(env.get("HEALTH_HOSTS")) or d.hosts,
        interval_minutes=max(1.0, _number(env.get("HEALTH_INTERVAL"), d.interval_minutes)),
        sites=tuple(_url(s) for s in _words(env.get("HEALTH_SITES"))),
        disk_warn=_number(env.get("HEALTH_DISK_WARN"), d.disk_warn),
        disk_crit=_number(env.get("HEALTH_DISK_CRIT"), d.disk_crit),
        memory_warn=_number(env.get("HEALTH_MEMORY"), d.memory_warn),
        load_per_core=_number(env.get("HEALTH_LOAD"), d.load_per_core),
        site_ms=_number(env.get("HEALTH_SITE_MS"), d.site_ms),
        mysql_connections=_number(env.get("HEALTH_MYSQL_CONNECTIONS"), d.mysql_connections),
        cert_warn=_number(env.get("HEALTH_CERT_WARN"), d.cert_warn),
        cert_crit=_number(env.get("HEALTH_CERT_CRIT"), d.cert_crit),
        domain_warn=_number(env.get("HEALTH_DOMAIN_WARN"), d.domain_warn),
        domain_crit=_number(env.get("HEALTH_DOMAIN_CRIT"), d.domain_crit),
        whatsapp_to=(env.get("HEALTH_WHATSAPP_TO") or "").strip(),
    )


def _words(value: str | None) -> tuple[str, ...]:
    """Separated by commas, spaces or lines."""
    return tuple(w for w in re.split(r"[\s,;]+", value or "") if w)


def _number(value: str | None, default: float) -> float:
    try:
        number = float((value or "").strip().rstrip("%").replace(",", "."))
    except ValueError:
        return default
    return number if number > 0 else default


def _url(site: str) -> str:
    """example.com is https://example.com/."""
    return site if "://" in site else f"https://{site}/"

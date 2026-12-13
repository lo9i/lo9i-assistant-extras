"""The sites: the ones the user listed, or the ones each host's Apache serves by name, each asked for from this
computer as a visitor would, with how long it took to answer."""

import asyncio
import time
from dataclasses import dataclass

import httpx

TIMEOUT = 20.0
# A failed site is asked again once after this long, so a moment's hiccup isn't an alert.
RETRY_SECONDS = 3.0


@dataclass(frozen=True)
class Answer:
    url: str
    status: int = 0
    ms: float = 0
    # Why there's no answer: a timeout, a certificate, a name that doesn't resolve.
    error: str = ""
    # It answered, but its certificate doesn't verify (a chain without its intermediate certificate, which some
    # browsers and phones refuse): what's wrong with it.
    certificate: str = ""


def discover(vhosts: list[tuple[int, str]]) -> list[str]:
    """`port name` pairs from `apachectl -S`: https://name/ when it's served on 443, else http://name/ on 80. The
    catch-all (`_`), wildcards and names without a domain are left out, and so are sites on other ports."""
    names = {(port, name) for port, name in vhosts if "." in name and "*" not in name and name != "localhost"}
    secure = {name for port, name in names if port == 443}
    plain = {name for port, name in names if port == 80} - secure
    return sorted(f"https://{n}/" for n in secure) + sorted(f"http://{n}/" for n in plain)


def client(verify: bool = True) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=TIMEOUT, follow_redirects=False, verify=verify, headers={"User-Agent": "server-health"}
    )


async def check(urls: list[str], slow_ms: float = 3000) -> list[Answer]:
    """Each site's answer. One that fails or is slower than `slow_ms` is asked again, and the better answer kept."""
    async with client() as strict, client(verify=False) as lenient:
        return list(await asyncio.gather(*(_twice(strict, lenient, url, slow_ms) for url in urls)))


async def _twice(strict: httpx.AsyncClient, lenient: httpx.AsyncClient, url: str, slow_ms: float) -> Answer:
    answer = await _once(strict, lenient, url)
    if answer.error or answer.status >= 400 or answer.ms > slow_ms:
        await asyncio.sleep(RETRY_SECONDS)
        again = await _once(strict, lenient, url)
        answer = min(answer, again, key=_badness)
    return answer


def _badness(a: Answer) -> tuple[int, float]:
    return (2 if a.error else 1 if a.status >= 400 else 0, a.ms)


async def _once(strict: httpx.AsyncClient, lenient: httpx.AsyncClient, url: str) -> Answer:
    start = time.monotonic()
    try:
        response = await strict.get(url)
    except httpx.TimeoutException:
        return Answer(url, error=f"no answer within {TIMEOUT:.0f} s")
    except httpx.ConnectError as e:
        if "certificate" not in str(e).lower() or "expired" in str(e).lower():
            return Answer(url, error=_connect_error(e))
        # It may answer all the same, as most browsers would: then it's up, with a certificate to fix.
        found = await _once(lenient, lenient, url)
        return found if found.error else Answer(url, found.status, found.ms, certificate=_certificate(e))
    except httpx.HTTPError as e:
        return Answer(url, error=str(e) or type(e).__name__)
    return Answer(url, response.status_code, (time.monotonic() - start) * 1000)


def _certificate(e: Exception) -> str:
    text = str(e).lower()
    if "local issuer" in text or "first certificate" in text:
        return "its certificate chain is incomplete: the intermediate certificate is missing"
    if "hostname" in text or "doesn't match" in text or "mismatch" in text:
        return "its certificate is for another name"
    if "self-signed" in text or "self signed" in text:
        return "its certificate is self-signed"
    return "its certificate doesn't verify"


def _connect_error(e: Exception) -> str:
    text = str(e)
    lowered = text.lower()
    if "certificate" in lowered:
        return "its certificate isn't valid" + (" (expired)" if "expired" in lowered else "")
    if "nodename" in lowered or "name or service not known" in lowered or "getaddrinfo" in lowered:
        return "its name doesn't resolve"
    if "refused" in lowered:
        return "connection refused"
    return text or "can't connect"

"""Wikipedia, Wikivoyage and Wikidata, as their API etiquette asks: saying who asks (online.USER_AGENT), one request
after another, never at once, and keeping the answers (about.py, sights.py)."""

import threading
from typing import Any
from urllib.parse import quote

from .online import OnlineError, read

WIKIDATA = "https://www.wikidata.org/w/api.php"
# What one request may ask about.
EACH = 50
OTHER = {"es": "en", "en": "es"}

_one_at_a_time = threading.Lock()


def get(url: str, params: dict[str, Any] | None = None) -> dict:
    with _one_at_a_time:
        try:
            found = read(url, params).json()
        except ValueError as e:
            raise OnlineError(f"Couldn't read {url}") from e
    if "error" in found:
        raise OnlineError(str(found["error"]))
    return found


def _by_each(items: list[str]) -> list[str]:
    items = list(dict.fromkeys(items))
    return ["|".join(items[i : i + EACH]) for i in range(0, len(items), EACH)]


def entities(ids: list[str], props: str) -> dict[str, dict]:
    """Wikidata's items by their id; `props`: sitelinks, descriptions, claims."""
    found: dict[str, dict] = {}
    for some in _by_each(ids):
        params = {"action": "wbgetentities", "format": "json", "ids": some, "props": props, "languages": "es|en"}
        found |= get(WIKIDATA, params).get("entities", {})
    return found


def description(entity: dict, lang: str) -> str:
    said = entity.get("descriptions") or {}
    return (said.get(lang) or {}).get("value", "")


def located(entity: dict) -> tuple[float, float] | None:
    """Where Wikidata says it is (P625)."""
    for claim in (entity.get("claims") or {}).get("P625", ()):
        at = claim["mainsnak"].get("datavalue", {}).get("value")
        if at:
            return at["latitude"], at["longitude"]
    return None


def article(id: str, lang: str) -> dict:
    """What's written about a Wikidata item: the start of its article (`summary`, `url`, `source`) in the language, in
    Wikipedia or else Wikivoyage; in the other one when there's none. Its `description` is a few words."""
    entity = entities([id], "sitelinks|descriptions").get(id, {})
    links = entity.get("sitelinks") or {}
    found = {"description": description(entity, lang), "summary": "", "url": "", "source": ""}
    for code, site in ((lang, "wiki"), (lang, "wikivoyage"), (OTHER[lang], "wiki")):
        title = (links.get(code + site) or {}).get("title")
        if not title:
            continue
        host = f"{code}.{'wikipedia' if site == 'wiki' else site}.org"
        try:
            page = get(f"https://{host}/api/rest_v1/page/summary/{quote(title.replace(' ', '_'), safe='')}")
        except OnlineError as e:
            if e.status == 404:
                continue
            raise
        if page.get("extract") and page.get("type") != "disambiguation":
            source = "Wikipedia" if site == "wiki" else "Wikivoyage"
            url = f"https://{host}/wiki/{quote(title.replace(' ', '_'))}"
            return found | {"summary": page["extract"], "url": url, "source": source}
    return found


def wikitext(lang: str, title: str) -> str:
    """A Wikivoyage page as it's written."""
    params = {"action": "parse", "prop": "wikitext", "page": title, "format": "json", "formatversion": 2,
              "redirects": 1}  # fmt: skip
    return get(f"https://{lang}.wikivoyage.org/w/api.php", params)["parse"]["wikitext"]


def items(lang: str, titles: list[str]) -> list[dict]:
    """The Wikipedia articles by those titles that are somewhere: `title`, `wikidata`, `lat`, `lon`."""
    found = []
    for some in _by_each(titles):
        params = {"action": "query", "titles": some, "prop": "pageprops|coordinates", "ppprop": "wikibase_item",
                  "colimit": "max", "redirects": 1, "format": "json", "formatversion": 2}  # fmt: skip
        for page in get(f"https://{lang}.wikipedia.org/w/api.php", params).get("query", {}).get("pages", ()):
            id, at = page.get("pageprops", {}).get("wikibase_item"), page.get("coordinates")
            if id and at:
                found.append({"title": page["title"], "wikidata": id, "lat": at[0]["lat"], "lon": at[0]["lon"]})
    return found

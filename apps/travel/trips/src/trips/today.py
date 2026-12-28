"""The day's travel, for lo9i's list of the user's day (`today:` in server.yaml; lo9i's docs/today-lists.md): the
flights that leave, the ones whose check-in is open or opens, and the rest of the bookings that start. A check-in to do
says so, which lo9i keeps as an open loop until it's done and leaves the list. And the count beside the Trips page in
lo9i's sidebar (`badge:`; its docs/plugin-badges.md): the flights with check-in open and not done."""

import sqlite3
from datetime import date
from typing import Any

from . import db, service
from .words import Words, language


def listed(conn: sqlite3.Connection, day: date, lang: str) -> dict[str, Any]:
    db.set_setting(conn, "language", language(lang))
    t, now = Words(lang), day.isoformat()
    items = []
    for b in service.list_bookings(conn, from_date=now):
        if b["type"] == "flight":
            item = _flight(t, b, now)
        elif b["type"] in ("hotel", "rental") and b["start_date"] == now:
            label = t("check_in" if b["type"] == "hotel" else "pick_up")
            subtitle = " · ".join(p for p in (label, b["address"]) if p)
            item = {"title": b["provider"], "subtitle": subtitle, "kind": "stay", "needs": ""}
        elif b["type"] in (*service.BY_LAND, *service.ACTIVITIES) and b["start_date"] == now:
            by_land = b["type"] in service.BY_LAND
            subtitle = " · ".join(p for p in (t(f"type_{b['type']}"), "" if by_land else b["address"]) if p)
            item = {"title": t.flight(b), "subtitle": subtitle, "kind": "ride" if by_land else "activity", "needs": ""}
        else:
            continue
        if item:
            place = {"date": b["start_date"], "time": b["start_time"] or "", "page_path": f"trips/{b['trip_id']}"}
            items.append(item | place | {"key": f"trips booking {b['id']}"})
    return {"heading": t("title"), "items": items[:30], "note": "" if items else t("list_none")}


def _flight(t: Words, b: dict, day: str) -> dict | None:
    check = b["checkin"]
    opens = check["opens_at"] or ""
    to_do = check["state"] == "open" or (check["state"] == "scheduled" and opens[:10] <= day)
    if not to_do and b["start_date"] != day:
        return None
    notes = [b["trip_name"], b["confirmation_code"]]
    if check["state"] == "scheduled" and opens[:10] == day:
        notes.append(t("opens_today", time=opens[11:]))
    needs = t("needs_checkin", flight=t.flight(b), when=t.leaves(b)) if to_do else ""
    subtitle = " · ".join(n for n in notes if n)
    return {"title": t.flight(b), "subtitle": subtitle, "kind": "flight", "needs": needs}


def to_check_in(conn: sqlite3.Connection, lang: str) -> dict[str, Any]:
    db.set_setting(conn, "language", language(lang))
    count = sum(b["checkin"]["state"] == "open" for b in service.list_bookings(conn, type="flight"))
    return {"count": count, "label": Words(lang).count("badge", count) if count else ""}

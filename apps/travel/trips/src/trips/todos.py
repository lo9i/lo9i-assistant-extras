"""What a trip still lacks, worked out from what it has, so it goes away by itself once it's there: nights without a
hotel, a flight's number, code or fare, the travelers' documents, a visa, check-in and the packing. The user can say one
isn't needed (the `dismissed` table)."""

import sqlite3

from . import service

# How many days before it the packing starts to count.
PACK = 3


def of(conn: sqlite3.Connection, trip: dict) -> dict[str, list[dict]]:
    """Those `open` and those `dismissed`, of a trip as view.get has it; none once it's over."""
    found = _all(trip) if trip["phase"] != "past" else []
    gone = {r["key"] for r in conn.execute("SELECT key FROM dismissed WHERE trip_id = ?", (trip["id"],))}
    return {
        "open": [t for t in found if t["key"] not in gone],
        "dismissed": [t for t in found if t["key"] in gone],
    }


def _all(trip: dict) -> list[dict]:
    """Each with its `key`, its `kind` and what it's about; `booking` or `traveler`, whose form solves it."""
    out: list[dict] = []
    for b in trip["bookings"]:
        if b["type"] != "flight" or b["checkin"]["state"] == "departed":
            continue
        lacks = [k for k in ("flight_number", "confirmation_code") if not b[k]]
        # A fare says something only when the airline's are known.
        lacks += ["fare"] if not b["fare"] and b["baggage"] and b["baggage"]["fares"] else []
        if lacks:
            out.append({"key": f"flight/{b['id']}", "kind": "flight", "booking": b["id"], "lacks": lacks})
        if b["checkin"]["state"] in ("scheduled", "open"):
            opens = b["checkin"]["opens_at"] if b["checkin"]["state"] == "scheduled" else None
            out.append({"key": f"checkin/{b['id']}", "kind": "checkin", "booking": b["id"], "opens_at": opens})
    for s in trip["stays"]:
        if s["kind"] != "flight" and s["nights_without_hotel"]:
            about = {"place": s["place"], "nights": s["nights_without_hotel"]}
            # The whole stay's dates, when none of it has a hotel.
            whole = s["nights_without_hotel"] == s["nights"]
            days = {"start_date": s["start_date"], "end_date": s["end_date"]} if whole else {}
            out.append({"key": f"hotel/{s['place']}", "kind": "hotel"} | about | days)
    for d in trip["documents"]:
        about = {"kind": "document", "traveler": d["traveler"]}
        if not d["document"]:
            out.append(about | {"key": f"document/{d['traveler']}", "problem": "missing"})
        elif d["problem"]:
            out.append(about | {"key": f"document/{d['traveler']}/{d['problem']}", "problem": d["problem"]})
    for n in trip["entry"]:
        if n["needs"] in ("visa", "e_visa", "eta"):
            key = f"entry/{n['traveler']}/{n['country']}"
            out.append({"key": key, "kind": "entry"} | {k: n[k] for k in ("traveler", "country", "needs")})
    left = sum(not p["done"] for p in trip["packing"])
    if trip["phase"] == "upcoming" and trip["days"] <= PACK and (left or not trip["packing"]):
        out.append({"key": "packing", "kind": "packing", "left": left})
    return out


def dismiss(conn: sqlite3.Connection, trip_id: str, key: str) -> None:
    service.get_trip(conn, trip_id)
    with conn:
        conn.execute("INSERT OR IGNORE INTO dismissed VALUES (?, ?)", (trip_id, key[:200]))


def restore(conn: sqlite3.Connection, trip_id: str) -> None:
    """All of the trip's."""
    service.get_trip(conn, trip_id)
    with conn:
        conn.execute("DELETE FROM dismissed WHERE trip_id = ?", (trip_id,))

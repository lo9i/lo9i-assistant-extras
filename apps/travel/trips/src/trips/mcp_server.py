"""MCP server over the service layer, over stdio. lo9i starts it (see server.yaml) with TRIPS_DB set:

TRIPS_DB=/path/trips.db trips-mcp
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from . import calendar_sync, db, packing, rates, service, share, suggestions, view
from . import today as today_list
from .online import OnlineError
from .words import Words

INSTRUCTIONS = """\
The user's trips: dates, travelers, a day-by-day itinerary, bookings (flights,
buses, trains, transfers, rentals, hotels, and museums, tours, restaurants and
shows) with their confirmation codes, and a budget.

- Trip ids are slugs, e.g. "bariloche-2027"; the rest have numeric ids.
- Dates are YYYY-MM-DD and times HH:MM, 24-hour, local to the place.
- A flight's airports are IATA codes; its web check-in opens 48 h before
  departure unless its airline or the flight says otherwise, and lo9i tells
  the user on their chat when it does, when to leave for the airport, and
  when the flight is delayed, canceled or changes gate: never schedule a job
  for any of that.
- Budgets are in ARS or USD; costs and expenses in the currency paid, converted
  by itself to the budget's at that day's rate. Spent is the bookings' costs
  plus the extra expenses.
- What travelers need to enter a country (`entry`) is a hint: always say to
  confirm it.
- Add bookings only from what the user sends or says, never guessing a code,
  a date or an amount.

list_trips lists the trips, get_trip gives everything in one, list_bookings
finds a booking across trips. Errors list the valid choices.
"""

mcp = MCPServer("trips", instructions=INSTRUCTIONS)

# Lets clients run these without approval.
READ_ONLY = ToolAnnotations(read_only_hint=True)

Status = Literal["idea", "planned", "booked", "done"]
BookingType = Literal[
    "flight", "bus", "train", "transfer", "rental", "hotel", "museum", "tour", "restaurant", "show", "other"
]
Currency = Annotated[str, Field(description="The one paid, like CLP, EUR or USD: converted by itself, never by you")]
BagKind = Literal["personal_item", "carry_on", "checked_bag"]


class Bag(BaseModel):
    """The most it can be, as the airline says; what it doesn't say, left out."""

    size_cm: Annotated[list[float] | None, Field(description="Its three sides, like [55, 35, 25]")] = None
    linear_cm: Annotated[float | None, Field(description="Its three sides added up, like 158")] = None
    weight_kg: float | None = None


class Fare(BaseModel):
    name: Annotated[str, Field(description='As the airline calls it, like "Light"')]
    includes: list[BagKind]


SpotKind = Literal["food", "sight", "tour", "shop", "other"]
Day = Annotated[str | None, Field(description="YYYY-MM-DD")]
Time = Annotated[str | None, Field(description="HH:MM, 24-hour, local to the place")]


@contextmanager
def _db() -> Iterator[sqlite3.Connection]:
    """A connection per call. Service errors reach the model as tool errors it can act on."""
    conn = db.connect()
    try:
        yield conn
    except service.TripsError as e:
        raise ToolError(f"{type(e).__name__}: {e}") from None
    finally:
        conn.close()


def _changes(clear: list[str] | None, clearable: set[str], **given: Any) -> dict[str, Any]:
    """The fields to change: given values, plus None for fields named in `clear`. Absent fields are left out, so
    they stay as they are."""
    out = {k: v for k, v in given.items() if v is not None}
    for f in clear or []:
        if f not in clearable:
            raise ToolError(f"cannot clear {f!r}, clearable fields: {sorted(clearable)}")
        out[f] = None
    return out


def _priced(conn: sqlite3.Connection, part: str, row: dict) -> dict:
    """With what its amount is in the budget's currency, reading that day's rate when it's the first of the day; without
    it when it can't be read now, which the page does later."""
    try:
        if rates.update(conn, service.days_to_price(conn, row["trip_id"])):
            return service.get_part(conn, part, row["id"])
    except OnlineError:
        pass
    return row


def _on_page(trip: dict) -> dict:
    """With where it is on the plugin's web page, which lo9i's Home links an item to."""
    return trip | {"page_path": f"trips/{trip['id']}"}


# --- For lo9i ---


@mcp.tool(annotations=READ_ONLY)
def today(
    day: Annotated[str, Field(description="The user's day, YYYY-MM-DD")],
    language: Annotated[str, Field(description="en or es")] = "en",
) -> dict:
    """For lo9i, which calls it itself (server.yaml's today:): the day's flights, check-ins to do and stays that
    start, in lo9i's list format (its docs/today-lists.md)."""
    with _db() as conn:
        return today_list.listed(conn, date.fromisoformat(day), language)


@mcp.tool(annotations=READ_ONLY)
def badge(
    day: Annotated[str, Field(description="The user's day, YYYY-MM-DD")],
    language: Annotated[str, Field(description="en or es")] = "en",
) -> dict:
    """For lo9i, which calls it itself (server.yaml's badge:): how many flights have check-in open and not done, the
    count beside the Trips page in its sidebar (its docs/plugin-badges.md)."""
    with _db() as conn:
        return today_list.to_check_in(conn, language)


# --- Trips ---


@mcp.tool(annotations=READ_ONLY)
def list_trips(status: Status | None = None) -> list[dict]:
    """The trips with their dates, travelers, status and budget (budget, spent and left per currency): current and
    coming ones first, then those without dates, then past ones."""
    with _db() as conn:
        return [_on_page(t) for t in service.list_trips(conn, status)]


@mcp.tool(annotations=READ_ONLY)
def get_trip(id: str) -> dict:
    """Everything in one trip: its details, budget, itinerary, bookings, extra expenses and its travelers' documents,
    each with its problem when it expires before the trip ends or soon after. `stays` are the nights in each place, from
    the flights and hotels, how many have no hotel, and how far its clock is ahead of `compared_to` (home when null).
    `weather` by day (`usual`: not a forecast yet), each flight's `leave` (when to leave for the airport) and `status`
    (its delay, gate and terminal, from the day before), `spots` saved to go to, what its places are (`about`, by `spots/id` or `itinerary/id`), the `packing` list, what travelers need
    to enter (`entry`), and a `summary` once it's over."""
    with _db() as conn:
        return _on_page(view.get(conn, id)[0])


@mcp.tool()
def add_trip(
    name: Annotated[str, Field(description='Like "Bariloche 2027"')],
    destination: Annotated[str, Field(description='A city or country; several separated by ";"')] = "",
    start_date: Day = None,
    end_date: Annotated[str | None, Field(description="YYYY-MM-DD, its last day")] = None,
    travelers: Annotated[list[str] | None, Field(description="Their names")] = None,
    status: Status = "idea",
    notes: str = "",
    budget_ars: float | None = None,
    budget_usd: float | None = None,
) -> dict:
    """Create a trip. Its id is made from its name."""
    with _db() as conn:
        trip = service.add_trip(
            conn,
            name=name,
            destination=destination,
            start_date=start_date,
            end_date=end_date,
            travelers=travelers,
            status=status,
            notes=notes,
            budget_ars=budget_ars,
            budget_usd=budget_usd,
        )
        return _on_page(trip)


@mcp.tool()
def update_trip(
    id: str,
    name: str | None = None,
    destination: str | None = None,
    start_date: Day = None,
    end_date: Day = None,
    travelers: Annotated[list[str] | None, Field(description="Replaces the whole list")] = None,
    status: Status | None = None,
    notes: Annotated[str | None, Field(description="Replaces the notes")] = None,
    budget_ars: float | None = None,
    budget_usd: float | None = None,
    clear: Annotated[
        list[str] | None, Field(description="Fields to empty: start_date, end_date, budget_ars, budget_usd")
    ] = None,
) -> dict:
    """Change a trip or its budget. Omitted fields stay as they are; its id too."""
    changes = _changes(
        clear,
        {"start_date", "end_date", "budget_ars", "budget_usd"},
        name=name,
        destination=destination,
        start_date=start_date,
        end_date=end_date,
        travelers=travelers,
        status=status,
        notes=notes,
        budget_ars=budget_ars,
        budget_usd=budget_usd,
    )
    with _db() as conn:
        return _on_page(service.update_trip(conn, id, **changes))


@mcp.tool()
def remove_trip(id: str) -> str:
    """Delete a trip with its itinerary, bookings and expenses."""
    with _db() as conn:
        service.remove_trip(conn, id)
    return f"removed trip {id}"


# --- Itinerary ---


@mcp.tool()
def add_itinerary_item(
    trip_id: str,
    title: Annotated[str, Field(description='What it is, like "Dinner with Ana"')],
    date: Annotated[str, Field(description="YYYY-MM-DD")],
    time: Time = None,
    place: Annotated[str, Field(description="Place or address")] = "",
    notes: str = "",
) -> dict:
    """Add something to do on a day of a trip."""
    with _db() as conn:
        exact = suggestions.pin(conn, service.get_trip(conn, trip_id), place)
        fields = {"title": title, "date": date, "time": time, "place": place, "notes": notes}
        return service.add_part(conn, "itinerary", trip_id, **fields, **exact)


@mcp.tool()
def update_itinerary_item(
    id: int,
    title: str | None = None,
    date: Day = None,
    time: Time = None,
    place: str | None = None,
    notes: str | None = None,
    clear: Annotated[list[str] | None, Field(description="Fields to empty: time")] = None,
) -> dict:
    """Change an itinerary item. Omitted fields stay as they are."""
    changes = _changes(clear, {"time"}, title=title, date=date, time=time, place=place, notes=notes)
    with _db() as conn:
        item = service.get_part(conn, "itinerary", id)
        if place and place.strip() != item["place"]:
            changes |= suggestions.pin(conn, service.get_trip(conn, item["trip_id"]), place)
        return service.update_part(conn, "itinerary", id, **changes)


@mcp.tool()
def remove_itinerary_item(id: int) -> str:
    """Delete an itinerary item."""
    with _db() as conn:
        service.remove_part(conn, "itinerary", id)
    return f"removed itinerary item {id}"


# --- Bookings ---


@mcp.tool(annotations=READ_ONLY)
def list_bookings(
    trip_id: Annotated[str | None, Field(description="Only this trip's")] = None,
    type: BookingType | None = None,
    from_date: Annotated[
        str | None, Field(description="YYYY-MM-DD: leaves out those that ended before it; today for the coming ones")
    ] = None,
) -> list[dict]:
    """Bookings across trips, by date, with their confirmation codes and each flight's check-in (`opens_at`, local to
    the departure airport, and its state): "what's my flight code?", "when can I check in?"."""
    with _db() as conn:
        return service.list_bookings(conn, trip_id, type, from_date)


@mcp.tool()
def add_booking(
    trip_id: str,
    type: BookingType,
    provider: Annotated[
        str,
        Field(description="Airline, bus or rental company, hotel; an activity's own name: the museum, tour or show"),
    ],
    confirmation_code: str = "",
    start_date: Annotated[
        str | None, Field(description="YYYY-MM-DD: departure, check-in, pick-up, or the activity's day")
    ] = None,
    start_time: Time = None,
    end_date: Annotated[str | None, Field(description="YYYY-MM-DD: arrival, check-out or return")] = None,
    end_time: Time = None,
    cost: Annotated[float | None, Field(description="The total; needs currency")] = None,
    currency: Currency | None = None,
    flight_number: Annotated[str, Field(description="With the airline's code, like IB6844")] = "",
    from_airport: Annotated[str | None, Field(description="IATA code, like EZE")] = None,
    to_airport: Annotated[str | None, Field(description="IATA code")] = None,
    from_place: Annotated[
        str, Field(description="Where a bus, train or transfer leaves from: the station, with its city")
    ] = "",
    to_place: Annotated[str, Field(description="Where it arrives")] = "",
    address: Annotated[str, Field(description="The hotel's, the pick-up's or the activity's, for the map")] = "",
    checkin_opens_at: Annotated[
        str | None,
        Field(description="YYYY-MM-DDTHH:MM at the departure airport, only when it isn't the airline's usual time"),
    ] = None,
    fare: Annotated[
        str, Field(description="The flight's, as the airline calls it, like Light: says what bags it includes")
    ] = "",
    airport_hours: Annotated[
        float | None, Field(description="Hours at the airport before departure, only when not the usual")
    ] = None,
    notes: Annotated[str, Field(description="Terminal, seat, baggage, cancellation deadline...")] = "",
) -> dict:
    """Add a booking to a trip: what moves them (flight, bus, train, transfer, rental), a hotel, or an activity (museum,
    tour, restaurant, show, other) with its day, time, address, code and cost. One per flight leg. A flight's check-in reminder comes
    with it. When the answer's `baggage` is null or `old`, read the airline's rules on its site and set_airline_baggage."""
    with _db() as conn:
        added = service.add_part(
            conn,
            "bookings",
            trip_id,
            type=type,
            provider=provider,
            confirmation_code=confirmation_code,
            start_date=start_date,
            start_time=start_time,
            end_date=end_date,
            end_time=end_time,
            cost=cost,
            currency=currency,
            flight_number=flight_number,
            from_airport=from_airport,
            to_airport=to_airport,
            from_place=from_place,
            to_place=to_place,
            address=address,
            checkin_opens_at=checkin_opens_at,
            airport_hours=airport_hours,
            fare=fare,
            notes=notes,
        )
        return _priced(conn, "bookings", added)


@mcp.tool()
def update_booking(
    id: int,
    type: BookingType | None = None,
    provider: str | None = None,
    confirmation_code: str | None = None,
    start_date: Day = None,
    start_time: Time = None,
    end_date: Day = None,
    end_time: Time = None,
    cost: float | None = None,
    currency: Currency | None = None,
    flight_number: Annotated[str | None, Field(description="With the airline's code, like IB6844")] = None,
    from_airport: Annotated[str | None, Field(description="IATA code, like EZE")] = None,
    to_airport: Annotated[str | None, Field(description="IATA code")] = None,
    from_place: Annotated[str | None, Field(description="Where a bus, train or transfer leaves from")] = None,
    to_place: Annotated[str | None, Field(description="Where it arrives")] = None,
    address: Annotated[
        str | None, Field(description="The hotel's, the pick-up's or the activity's, for the map")
    ] = None,
    checkin_opens_at: Annotated[
        str | None,
        Field(description="YYYY-MM-DDTHH:MM at the departure airport, only when it isn't the airline's usual time"),
    ] = None,
    airport_hours: Annotated[float | None, Field(description="Hours at the airport before departure")] = None,
    fare: Annotated[str | None, Field(description="The flight's fare, as the airline calls it")] = None,
    checked_in: Annotated[bool | None, Field(description="Whether the user checked in for this flight")] = None,
    notes: Annotated[str | None, Field(description="Replaces the notes")] = None,
    clear: Annotated[
        list[str] | None,
        Field(
            description="Fields to empty: start_date, start_time, end_date, end_time, cost, from_airport, to_airport, "
            "checkin_opens_at (back to the airline's), airport_hours (back to the usual)"
        ),
    ] = None,
) -> dict:
    """Change a booking. Omitted fields stay as they are. A flight's check-in and its reminder move with it."""
    changes = _changes(
        clear,
        {
            "start_date",
            "start_time",
            "end_date",
            "end_time",
            "cost",
            "from_airport",
            "to_airport",
            "checkin_opens_at",
            "airport_hours",
        },
        type=type,
        provider=provider,
        confirmation_code=confirmation_code,
        start_date=start_date,
        start_time=start_time,
        end_date=end_date,
        end_time=end_time,
        cost=cost,
        currency=currency,
        flight_number=flight_number,
        from_airport=from_airport,
        to_airport=to_airport,
        from_place=from_place,
        to_place=to_place,
        address=address,
        checkin_opens_at=checkin_opens_at,
        airport_hours=airport_hours,
        fare=fare,
        checked_in=checked_in,
        notes=notes,
    )
    with _db() as conn:
        return _priced(conn, "bookings", service.update_part(conn, "bookings", id, **changes))


@mcp.tool()
def remove_booking(id: int) -> str:
    """Delete a booking from its trip. It cancels nothing with the provider."""
    with _db() as conn:
        service.remove_part(conn, "bookings", id)
    return f"removed booking {id}"


@mcp.tool()
def set_airline_checkin(
    airline: Annotated[str, Field(description="Its name, as its flights' provider")],
    hours_before: Annotated[float | None, Field(description="Omit for the usual 48")] = None,
) -> str:
    """How long before departure an airline opens web check-in, for all its flights without a time of their own."""
    with _db() as conn:
        service.set_airline_checkin(conn, airline, None if hours_before is None else round(hours_before * 60))
    return f"{airline} opens check-in {48 if hours_before is None else hours_before:g} h before departure"


@mcp.tool()
def set_airline_baggage(
    airline: Annotated[str, Field(description="Its name, as its flights' provider")],
    source: Annotated[str, Field(description="The https address of the airline's own page that says it")],
    personal_item: Bag | None = None,
    carry_on: Bag | None = None,
    checked_bag: Bag | None = None,
    fares: Annotated[
        list[Fare] | None, Field(description="What each fare includes; leave out those the page doesn't say")
    ] = None,
    notes: Annotated[str, Field(description="Only what changes a limit, like a lower one on some routes")] = "",
) -> dict:
    """Save an airline's baggage limits, as read today on its official site, for all its flights. Never from memory or
    another site. Replaces what it had."""
    bags = {"personal_item": personal_item, "carry_on": carry_on, "checked_bag": checked_bag}
    with _db() as conn:
        given = {k: b.model_dump() if b else None for k, b in bags.items()}
        return (
            service.set_airline_baggage(conn, airline, source, given, [f.model_dump() for f in fares or []], notes)
            or {}
        )


# --- Travelers' documents ---


@mcp.tool()
def set_traveler_document(
    traveler: Annotated[str, Field(description="Their name, as in the trip's travelers")],
    document: Annotated[str, Field(description='What they travel with, like "Passport"')],
    expires: Day = None,
    nationality: Annotated[
        str, Field(description="Two-letter country code, like AR; for what they need to enter")
    ] = "",
    notes: Annotated[str, Field(description="Visa, second nationality...")] = "",
) -> dict:
    """Keep a traveler's document and when it expires, for all their trips. Replaces the one they had."""
    with _db() as conn:
        return service.set_document(conn, traveler, document, expires, notes, nationality)


@mcp.tool()
def remove_traveler_document(traveler: str) -> str:
    """Forget a traveler's document."""
    with _db() as conn:
        service.remove_document(conn, traveler)
    return f"removed {traveler}'s document"


# --- Extra expenses ---


@mcp.tool()
def add_expense(
    trip_id: str,
    description: str,
    amount: float,
    currency: Currency,
    date: Day = None,
) -> dict:
    """Add something spent on a trip besides its bookings, which already count as spent."""
    with _db() as conn:
        added = service.add_part(
            conn, "expenses", trip_id, description=description, amount=amount, currency=currency, date=date
        )
        return _priced(conn, "expenses", added)


@mcp.tool()
def update_expense(
    id: int,
    description: str | None = None,
    amount: float | None = None,
    currency: Currency | None = None,
    date: Day = None,
    clear: Annotated[list[str] | None, Field(description="Fields to empty: date")] = None,
) -> dict:
    """Change a trip's extra expense. Omitted fields stay as they are."""
    changes = _changes(clear, {"date"}, description=description, amount=amount, currency=currency, date=date)
    with _db() as conn:
        return _priced(conn, "expenses", service.update_part(conn, "expenses", id, **changes))


@mcp.tool()
def remove_expense(id: int) -> str:
    """Delete a trip's extra expense."""
    with _db() as conn:
        service.remove_part(conn, "expenses", id)
    return f"removed expense {id}"


# --- Saved places ---


@mcp.tool()
def save_place(
    trip_id: str,
    name: str,
    kind: SpotKind = "other",
    address: Annotated[str, Field(description="With its city, for the map")] = "",
    notes: str = "",
) -> dict:
    """Save a restaurant, sight or tour they may go to: a pin on the trip's map, without a day yet. A tour's address is
    where it starts."""
    with _db() as conn:
        return service.add_part(conn, "spots", trip_id, name=name, kind=kind, address=address, notes=notes)


@mcp.tool()
def plan_place(id: int, date: Annotated[str, Field(description="YYYY-MM-DD")]) -> dict:
    """Put a saved place (get_trip's `spots`) on a day of the itinerary. update_itinerary_item gives it a time."""
    with _db() as conn:
        return service.plan_spot(conn, id, date)


@mcp.tool()
def remove_place(id: int) -> str:
    """Forget a saved place. What was put in the itinerary stays."""
    with _db() as conn:
        service.remove_part(conn, "spots", id)
    return f"removed saved place {id}"


# --- Packing ---


@mcp.tool()
def add_to_packing_list(
    trip_id: str,
    items: Annotated[list[str] | None, Field(description="In the user's language")] = None,
    suggested: Annotated[bool, Field(description="Add what the days, weather and destination call for")] = False,
    template: Annotated[str | None, Field(description="Add a saved template's items, by its name")] = None,
) -> list[dict]:
    """Add to a trip's packing list, which it answers whole; what's there already isn't repeated."""
    with _db() as conn:
        wanted = list(items or [])
        if suggested:
            trip, _ = view.get(conn, trip_id)
            wanted += packing.suggested(Words(db.setting(conn, "language")), trip, trip["weather"])
        if template:
            wanted += packing.template(conn, template)
        return packing.add(conn, trip_id, wanted)


@mcp.tool()
def update_packing_item(id: int, packed: bool = True, remove: bool = False) -> str:
    """Tick an item of a packing list (get_trip's `packing`), untick it, or remove it."""
    with _db() as conn:
        if remove:
            packing.remove(conn, id)
        else:
            packing.mark(conn, id, packed)
    return f"{'removed' if remove else 'packed' if packed else 'unpacked'} item {id}"


@mcp.tool()
def save_packing_template(trip_id: str, name: str) -> list[str]:
    """Keep a trip's packing list by a name, to use on others. Answers the templates there are."""
    with _db() as conn:
        packing.save_template(conn, trip_id, name)
        return packing.templates(conn)


# --- The calendar and sharing ---


@mcp.tool()
def set_trip_calendar(
    trip_id: str,
    on: bool,
    calendar: Annotated[
        str, Field(description="Which, by its id in the calendar plugin's list_calendars; empty: the one they picked")
    ] = "",
) -> str:
    """Keep a trip's flights, hotels and itinerary in the user's calendar, up to date by itself, or take them out. Only
    when the user asks. Never create those events yourself. All their trips go to one calendar: ask which when none was
    picked, never choose it yourself. Giving another moves every trip's events there."""
    with _db() as conn:
        try:
            if calendar:
                calendar_sync.pick(conn, calendar)
        except OnlineError as e:
            raise ToolError(f"The calendars couldn't be read: {e}") from None
        calendar_sync.turn(conn, trip_id, on)
        name = calendar_sync.picked_name(conn)
    return f"in about a minute they're in {name}" if on else "in about a minute they're out of the calendar"


@mcp.tool()
def share_trip(trip_id: str, on: bool = True) -> str:
    """A read-only link to a trip for the family (itinerary, bookings, map, useful facts and packing list; no costs, codes or documents), or stop
    sharing it. Only when the user asks: whoever has the link sees it."""
    with _db() as conn:
        if on and not share.base():
            return (
                "no link: the plugin's TRIPS_SHARE_URL isn't set. The Trips page's Share button downloads it as a file"
            )
        token = share.token_of(conn, trip_id) if on else None
        return share.link(token or share.turn(conn, trip_id, on)) or "it isn't shared any more"


def main() -> None:
    # Fail now on a bad database path, not on the first tool call.
    db.connect().close()
    mcp.run()


if __name__ == "__main__":
    main()

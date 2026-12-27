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
from pydantic import Field

from . import db, service
from . import today as today_list

INSTRUCTIONS = """\
The user's trips: dates, travelers, a day-by-day itinerary, bookings (flights,
hotels, rentals) with their confirmation codes, and a budget.

- Trip ids are slugs, e.g. "bariloche-2027"; the rest have numeric ids.
- Dates are YYYY-MM-DD and times HH:MM, 24-hour, local to the place.
- A flight's airports are IATA codes; its web check-in opens 48 h before
  departure unless its airline or the flight says otherwise, and lo9i tells
  the user on their chat when it does: never schedule a job for that.
- Amounts are plain numbers in ARS or USD, never converted. Spent is the
  bookings' costs plus the extra expenses, per currency.
- Add bookings only from what the user sends or says, never guessing a code,
  a date or an amount.

list_trips lists the trips, get_trip gives everything in one, list_bookings
finds a booking across trips. Errors list the valid choices.
"""

mcp = MCPServer("trips", instructions=INSTRUCTIONS)

# Lets clients run these without approval.
READ_ONLY = ToolAnnotations(read_only_hint=True)

Status = Literal["idea", "planned", "booked", "done"]
BookingType = Literal["flight", "hotel", "rental", "other"]
Currency = Literal["ARS", "USD"]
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
    the flights and hotels, how many have no hotel, and how far its clock is ahead of `compared_to` (home when null)."""
    with _db() as conn:
        return _on_page(service.get_trip(conn, id))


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
        return service.add_part(conn, "itinerary", trip_id, title=title, date=date, time=time, place=place, notes=notes)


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
    provider: Annotated[str, Field(description="Airline, hotel, rental company...")],
    confirmation_code: str = "",
    start_date: Annotated[str | None, Field(description="YYYY-MM-DD: departure, check-in or pick-up")] = None,
    start_time: Time = None,
    end_date: Annotated[str | None, Field(description="YYYY-MM-DD: arrival, check-out or return")] = None,
    end_time: Time = None,
    cost: Annotated[float | None, Field(description="The total; needs currency")] = None,
    currency: Currency | None = None,
    flight_number: str = "",
    from_airport: Annotated[str | None, Field(description="IATA code, like EZE")] = None,
    to_airport: Annotated[str | None, Field(description="IATA code")] = None,
    address: Annotated[str, Field(description="The hotel's or the pick-up's, for the map")] = "",
    checkin_opens_at: Annotated[
        str | None,
        Field(description="YYYY-MM-DDTHH:MM at the departure airport, only when it isn't the airline's usual time"),
    ] = None,
    notes: Annotated[str, Field(description="Terminal, seat, baggage, cancellation deadline...")] = "",
) -> dict:
    """Add a flight, hotel, rental or other booking to a trip. One per flight leg. A flight's check-in reminder comes
    with it."""
    with _db() as conn:
        return service.add_part(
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
            address=address,
            checkin_opens_at=checkin_opens_at,
            notes=notes,
        )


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
    flight_number: str | None = None,
    from_airport: Annotated[str | None, Field(description="IATA code, like EZE")] = None,
    to_airport: Annotated[str | None, Field(description="IATA code")] = None,
    address: Annotated[str | None, Field(description="The hotel's or the pick-up's, for the map")] = None,
    checkin_opens_at: Annotated[
        str | None,
        Field(description="YYYY-MM-DDTHH:MM at the departure airport, only when it isn't the airline's usual time"),
    ] = None,
    checked_in: Annotated[bool | None, Field(description="Whether the user checked in for this flight")] = None,
    notes: Annotated[str | None, Field(description="Replaces the notes")] = None,
    clear: Annotated[
        list[str] | None,
        Field(
            description="Fields to empty: start_date, start_time, end_date, end_time, cost, from_airport, to_airport, "
            "checkin_opens_at (back to the airline's)"
        ),
    ] = None,
) -> dict:
    """Change a booking. Omitted fields stay as they are. A flight's check-in and its reminder move with it."""
    changes = _changes(
        clear,
        {"start_date", "start_time", "end_date", "end_time", "cost", "from_airport", "to_airport", "checkin_opens_at"},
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
        address=address,
        checkin_opens_at=checkin_opens_at,
        checked_in=checked_in,
        notes=notes,
    )
    with _db() as conn:
        return service.update_part(conn, "bookings", id, **changes)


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


# --- Travelers' documents ---


@mcp.tool()
def set_traveler_document(
    traveler: Annotated[str, Field(description="Their name, as in the trip's travelers")],
    document: Annotated[str, Field(description='What they travel with, like "Passport"')],
    expires: Day = None,
    notes: Annotated[str, Field(description="Visa, second nationality...")] = "",
) -> dict:
    """Keep a traveler's document and when it expires, for all their trips. Replaces the one they had."""
    with _db() as conn:
        return service.set_document(conn, traveler, document, expires, notes)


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
        return service.add_part(
            conn, "expenses", trip_id, description=description, amount=amount, currency=currency, date=date
        )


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
        return service.update_part(conn, "expenses", id, **changes)


@mcp.tool()
def remove_expense(id: int) -> str:
    """Delete a trip's extra expense."""
    with _db() as conn:
        service.remove_part(conn, "expenses", id)
    return f"removed expense {id}"


def main() -> None:
    # Fail now on a bad database path, not on the first tool call.
    db.connect().close()
    mcp.run()


if __name__ == "__main__":
    main()

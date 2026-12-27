"""The words of the page, the reminders and the day's list in English and Spanish, the languages of lo9i's apps, with
dates and amounts written each language's way. lo9i gives the app's language in the page's first address (?lang=es) and
to the tools it calls itself; the last one is kept for the reminders, which nobody asks for (db.setting)."""

from datetime import date

LANGUAGES = ("en", "es")

TEXTS = {
    "en": {
        "title": "Trips",
        "new_trip": "New trip",
        "your_trips": "Your trips",
        "empty": "No trips yet. Add one here, or send the assistant a booking confirmation.",
        "trip": "Trip",
        "name": "Name",
        "destination": "Destination",
        "start": "Start",
        "end": "End",
        "travelers": "Travelers",
        "travelers_hint": "separated by commas",
        "status": "Status",
        "status_idea": "Idea",
        "status_planned": "Planned",
        "status_booked": "Booked",
        "status_done": "Done",
        "notes": "Notes",
        "save": "Save",
        "add": "Add",
        "cancel": "Cancel",
        "remove": "Remove",
        "remove_trip": "Remove trip",
        "remove_trip_ask": "Remove this trip, with its bookings, itinerary and expenses?",
        "remove_ask": "Remove it?",
        "bookings": "Bookings",
        "add_booking": "Add booking",
        "no_bookings": "No bookings yet.",
        "type": "Type",
        "type_flight": "Flight",
        "type_hotel": "Hotel",
        "type_rental": "Rental",
        "type_other": "Other",
        "provider": "Provider",
        "code": "Confirmation code",
        "start_time": "Start time",
        "end_time": "End time",
        "cost": "Cost",
        "currency": "Currency",
        "itinerary": "Itinerary",
        "add_item": "Add item",
        "no_items": "Nothing planned yet.",
        "item_title": "What",
        "date": "Date",
        "time": "Time",
        "place": "Place or address",
        "budget": "Budget",
        "budget_in": "Budget in {currency}",
        "spent": "Spent",
        "spent_of": "{spent} of {budget}",
        "left": "{amount} left",
        "over": "{amount} over budget",
        "nothing_spent": "Nothing spent yet.",
        "expenses": "Other expenses",
        "expenses_hint": "Bookings count as spent already.",
        "add_expense": "Add expense",
        "description": "Description",
        "amount": "Amount",
        "added": "Added.",
        "saved": "Saved.",
        "removed": "Removed.",
        "gone": "It isn't there any more. Reload the page.",
        "error": "Something went wrong",
        "error_required": "Fill in the required fields.",
        "error_bad_amount": "Write the amount as a number, like 1,234.50.",
        "error_bad_date": "That date isn't valid.",
        "error_bad_time": "That time isn't valid.",
        "error_end_before_start": "The end date is before the start date.",
        "error_time_alone": "A time needs its date.",
        "edit": "Edit",
        "edit_trip": "Edit trip",
        "edit_budget": "Edit budget",
        "tomorrow": "Tomorrow",
        "in_days": "In {n} days",
        "ongoing": "Day {n} of {of}",
        "past": "Past",
        "undated": "No dates",
        "nights_one": "1 night",
        "nights_other": "{n} nights",
        "map": "Map",
        "map_all": "Whole trip",
        "map_bigger": "Bigger or smaller map",
        "show_on_map": "Show on the map",
        "on_arrival": "On arrival: {difference}",
        "same_time": "Same time as {place}",
        "ahead": "{time} ahead of {place}",
        "behind": "{time} behind {place}",
        "home": "home",
        "now_there": "Now {time}",
        "night_on_board": "On board",
        "no_place": "No place yet",
        "no_nights": "No nights yet",
        "no_hotel": "No hotel yet",
        "nights_no_hotel": "{nights} without a hotel",
        "map_looking": "Finding the places…",
        "map_missing": "Not found on the map: {names}. Add an address to place it.",
        "map_offline": "Some places couldn't be looked up now; they'll be tried again next time.",
        "map_empty": "Add a destination, a flight or a hotel to see it on the map.",
        "day_n": "Day {n}",
        "today": "Today",
        "checkin_opens": "Check-in opens {when}",
        "checkin_open": "Check-in open now",
        "checkin_open_hint": "until {when}",
        "checkin_done": "Checked in",
        "checkin_unknown": "Add the departure time to know when check-in opens.",
        "checkin_reminder": "lo9i tells you on your chat when it opens.",
        "mark_checked": "I've checked in",
        "unmark_checked": "Undo",
        "checkin_field": "Web check-in opens",
        "checkin_field_hint": "At the departure airport. 48 h before if empty.",
        "checkin_all": "Open it this long before for all this airline's flights",
        "time_at": "{code} time",
        "copy": "Copy",
        "copied": "Copied.",
        "airline": "Airline",
        "hotel": "Hotel",
        "company": "Company",
        "flight_number": "Flight number",
        "from": "From",
        "to": "To",
        "airport_hint": "City or code",
        "departure": "Departure",
        "arrival": "Arrival",
        "check_in": "Check-in",
        "check_out": "Check-out",
        "pick_up": "Pick-up",
        "return": "Return",
        "address": "Address",
        "destination_hint": "Several: separate them with ;",
        "documents": "Travelers",
        "document": "Document",
        "document_hint": "Passport, ID…",
        "document_of": "{name}'s document",
        "add_document": "Add document",
        "expires": "Expires",
        "expires_on": "expires {when}",
        "doc_expired": "Expires before the trip ends",
        "doc_soon": "Expires within 6 months of the trip",
        "no_travelers": "Add who's going in Edit trip.",
        "no_budget": "No budget set.",
        "notice_checkin": "✈️ Check-in is open: {flight}\nDeparts {when}",
        "notice_code": "Code: {code}",
        "notice_stay_hotel": "🏨 Today: check-in at {name}",
        "notice_stay_rental": "🚗 Today: pick-up at {name}",
        "notice_from": "from {time}",
        "list_none": "No flights or check-ins today.",
        "needs_checkin": "Check in for {flight}, departing {when}",
        "opens_today": "check-in opens at {time}",
        "badge_one": "1 flight to check in for",
        "badge_other": "{n} flights to check in for",
        "error_bad_airport": "Pick the airport from the list, or write its 3-letter code.",
        "error_checkin_after": "Check-in has to open before the flight departs.",
    },
    "es": {
        "title": "Viajes",
        "new_trip": "Nuevo viaje",
        "your_trips": "Tus viajes",
        "empty": "Todavía no hay viajes. Agrega uno aquí, o envíale al asistente la confirmación de una reserva.",
        "trip": "Viaje",
        "name": "Nombre",
        "destination": "Destino",
        "start": "Inicio",
        "end": "Fin",
        "travelers": "Viajeros",
        "travelers_hint": "separados por comas",
        "status": "Estado",
        "status_idea": "Idea",
        "status_planned": "Planeado",
        "status_booked": "Reservado",
        "status_done": "Hecho",
        "notes": "Notas",
        "save": "Guardar",
        "add": "Agregar",
        "cancel": "Cancelar",
        "remove": "Quitar",
        "remove_trip": "Quitar viaje",
        "remove_trip_ask": "¿Quitar este viaje, con sus reservas, itinerario y gastos?",
        "remove_ask": "¿Quitarlo?",
        "bookings": "Reservas",
        "add_booking": "Agregar reserva",
        "no_bookings": "Todavía no hay reservas.",
        "type": "Tipo",
        "type_flight": "Vuelo",
        "type_hotel": "Hotel",
        "type_rental": "Alquiler",
        "type_other": "Otra",
        "provider": "Proveedor",
        "code": "Código de confirmación",
        "start_time": "Hora de inicio",
        "end_time": "Hora de fin",
        "cost": "Costo",
        "currency": "Moneda",
        "itinerary": "Itinerario",
        "add_item": "Agregar actividad",
        "no_items": "Todavía no hay nada planeado.",
        "item_title": "Qué",
        "date": "Fecha",
        "time": "Hora",
        "place": "Lugar o dirección",
        "budget": "Presupuesto",
        "budget_in": "Presupuesto en {currency}",
        "spent": "Gastado",
        "spent_of": "{spent} de {budget}",
        "left": "Quedan {amount}",
        "over": "{amount} por encima del presupuesto",
        "nothing_spent": "Todavía no se gastó nada.",
        "expenses": "Otros gastos",
        "expenses_hint": "Las reservas ya cuentan como gasto.",
        "add_expense": "Agregar gasto",
        "description": "Descripción",
        "amount": "Monto",
        "added": "Agregado.",
        "saved": "Guardado.",
        "removed": "Quitado.",
        "gone": "Ya no está. Vuelve a cargar la página.",
        "error": "Algo salió mal",
        "error_required": "Completa los campos obligatorios.",
        "error_bad_amount": "Escribe el monto como un número, por ejemplo 1.234,50.",
        "error_bad_date": "Esa fecha no es válida.",
        "error_bad_time": "Esa hora no es válida.",
        "error_end_before_start": "La fecha de fin es anterior a la de inicio.",
        "error_time_alone": "Una hora necesita su fecha.",
        "edit": "Editar",
        "edit_trip": "Editar viaje",
        "edit_budget": "Editar presupuesto",
        "tomorrow": "Mañana",
        "in_days": "En {n} días",
        "ongoing": "Día {n} de {of}",
        "past": "Pasado",
        "undated": "Sin fechas",
        "nights_one": "1 noche",
        "nights_other": "{n} noches",
        "map": "Mapa",
        "map_all": "Todo el viaje",
        "map_bigger": "Agrandar o achicar el mapa",
        "show_on_map": "Ver en el mapa",
        "on_arrival": "Al llegar: {difference}",
        "same_time": "Misma hora que en {place}",
        "ahead": "{time} más que en {place}",
        "behind": "{time} menos que en {place}",
        "home": "casa",
        "now_there": "Ahora {time}",
        "night_on_board": "A bordo",
        "no_place": "Sin lugar todavía",
        "no_nights": "Sin noches todavía",
        "no_hotel": "Sin hotel todavía",
        "nights_no_hotel": "{nights} sin hotel",
        "map_looking": "Buscando los lugares…",
        "map_missing": "No están en el mapa: {names}. Agrega una dirección para ubicarlos.",
        "map_offline": "Algunos lugares no se pudieron buscar ahora; se intenta de nuevo la próxima vez.",
        "map_empty": "Agrega un destino, un vuelo o un hotel para verlo en el mapa.",
        "day_n": "Día {n}",
        "today": "Hoy",
        "checkin_opens": "El check-in abre el {when}",
        "checkin_open": "Check-in abierto",
        "checkin_open_hint": "hasta el {when}",
        "checkin_done": "Check-in hecho",
        "checkin_unknown": "Agrega la hora de salida para saber cuándo abre el check-in.",
        "checkin_reminder": "lo9i te avisa por chat cuando abre.",
        "mark_checked": "Ya hice el check-in",
        "unmark_checked": "Deshacer",
        "checkin_field": "Abre el check-in web",
        "checkin_field_hint": "En el aeropuerto de salida. 48 h antes si está vacío.",
        "checkin_all": "Usar esta anticipación en todos los vuelos de esta aerolínea",
        "time_at": "hora de {code}",
        "copy": "Copiar",
        "copied": "Copiado.",
        "airline": "Aerolínea",
        "hotel": "Hotel",
        "company": "Empresa",
        "flight_number": "Número de vuelo",
        "from": "Desde",
        "to": "Hasta",
        "airport_hint": "Ciudad o código",
        "departure": "Salida",
        "arrival": "Llegada",
        "check_in": "Entrada",
        "check_out": "Salida del hotel",
        "pick_up": "Retiro",
        "return": "Devolución",
        "address": "Dirección",
        "destination_hint": "Varios: sepáralos con ;",
        "documents": "Viajeros",
        "document": "Documento",
        "document_hint": "Pasaporte, DNI…",
        "document_of": "Documento de {name}",
        "add_document": "Agregar documento",
        "expires": "Vence",
        "expires_on": "vence el {when}",
        "doc_expired": "Vence antes de que termine el viaje",
        "doc_soon": "Vence dentro de los 6 meses del viaje",
        "no_travelers": "Agrega quiénes van en Editar viaje.",
        "no_budget": "Sin presupuesto.",
        "notice_checkin": "✈️ Abrió el check-in: {flight}\nSale el {when}",
        "notice_code": "Código: {code}",
        "notice_stay_hotel": "🏨 Hoy: entrada en {name}",
        "notice_stay_rental": "🚗 Hoy: retiro en {name}",
        "notice_from": "desde las {time}",
        "list_none": "Hoy no hay vuelos ni entradas.",
        "needs_checkin": "Hacer el check-in de {flight}, que sale el {when}",
        "opens_today": "el check-in abre a las {time}",
        "badge_one": "1 vuelo con check-in pendiente",
        "badge_other": "{n} vuelos con check-in pendiente",
        "error_bad_airport": "Elige el aeropuerto de la lista, o escribe su código de 3 letras.",
        "error_checkin_after": "El check-in tiene que abrir antes de que salga el vuelo.",
    },
}
MONTHS = {
    "en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(),
    "es": "ene feb mar abr may jun jul ago sep oct nov dic".split(),
}
WEEKDAYS = {"en": "Mon Tue Wed Thu Fri Sat Sun".split(), "es": "lun mar mié jue vie sáb dom".split()}


def language(asked: str | None) -> str:
    return asked if asked in LANGUAGES else "en"


class Words:
    """The page's words in one language, for the templates: t("key", n=2)."""

    def __init__(self, lang: str) -> None:
        self.lang = language(lang)
        self._texts = TEXTS[self.lang]

    def __call__(self, key: str, **values: str) -> str:
        return self._texts[key].format(**values)

    def day(self, iso: str | None, weekday: bool = False) -> str:
        """2027-03-05 -> "5 Mar 2027", or "Fri 5 Mar 2027"."""
        if not iso:
            return ""
        d = date.fromisoformat(iso)
        text = f"{d.day} {MONTHS[self.lang][d.month - 1]} {d.year}"
        return f"{WEEKDAYS[self.lang][d.weekday()]} {text}" if weekday else text

    def days(self, start: str | None, end: str | None) -> str:
        """A range, without saying twice what both ends share: "5 – 12 Mar 2027"."""
        if not start or not end or start == end:
            return self.day(start or end)
        first = self.day(start).split()
        shared = 2 if start[:7] == end[:7] else 1 if start[:4] == end[:4] else 0
        return f"{' '.join(first[: 3 - shared])} – {self.day(end)}"

    def when(self, booking: dict) -> str:
        """A booking's start and end with their times, the day once when both are on it."""
        start = f"{self.day(booking['start_date'])} {booking['start_time'] or ''}".strip()
        same_day = booking["end_date"] == booking["start_date"]
        end = f"{'' if same_day else self.day(booking['end_date'])} {booking['end_time'] or ''}".strip()
        return " → ".join(p for p in (start, end) if p)

    def number(self, amount: float) -> str:
        """1234.5 -> "1,234.50", "1.234,50" in Spanish; a whole one without decimals."""
        text = f"{amount:,.0f}" if amount == int(amount) else f"{amount:,.2f}"
        return text.translate(str.maketrans(",.", ".,")) if self.lang == "es" else text

    def money(self, amount: float, currency: str) -> str:
        return f"{currency} {self.number(amount)}"

    def plain(self, value: float | str | None) -> str:
        """An amount as an input's value, 1234.5 -> "1234.50" ("1234,50"); what was typed as it is."""
        if not isinstance(value, int | float):  # Nothing, or a template's missing field.
            return value or ""
        text = f"{value:.0f}" if value == int(value) else f"{value:.2f}"
        return text.replace(".", ",") if self.lang == "es" else text

    def count(self, key: str, n: int) -> str:
        """`key`_one or `key`_other, by n."""
        return self(f"{key}_{'one' if n == 1 else 'other'}", n=str(n))

    def moment(self, local: str | None, year: bool = False) -> str:
        """2027-01-04T20:00 -> "Mon 4 Jan 20:00"."""
        if not local:
            return ""
        day, _, time = local.partition("T")
        text = self.day(day, weekday=True)
        return f"{text if year else text.rsplit(' ', 1)[0]} {time}".strip()

    def countdown(self, trip: dict) -> str:
        if trip["phase"] == "upcoming":
            return self("tomorrow") if trip["days"] == 1 else self("in_days", n=str(trip["days"]))
        if trip["phase"] == "ongoing":
            nights = self.nights(trip)
            return self("ongoing", n=str(trip["days"]), of=str(nights + 1)) if nights else self("today")
        return self(trip["phase"])

    @staticmethod
    def nights(trip: dict) -> int:
        if not (trip["start_date"] and trip["end_date"]):
            return 0
        return (date.fromisoformat(trip["end_date"]) - date.fromisoformat(trip["start_date"])).days

    @staticmethod
    def duration(minutes: int) -> str:
        return f"{minutes // 60} h {minutes % 60:02d} min" if minutes >= 60 else f"{minutes} min"

    def difference(self, minutes: int | None, place: str | None) -> str:
        """240 -> "4 h ahead of Buenos Aires"; of home, without a place."""
        if minutes is None:
            return ""
        hours, rest = divmod(abs(minutes), 60)
        time = " ".join(p for p in (f"{hours} h" if hours else "", f"{rest} min" if rest else "") if p)
        return self(
            "ahead" if minutes > 0 else "behind" if minutes else "same_time", time=time, place=place or self("home")
        )

    def stay_name(self, stay: dict) -> str:
        key = {"flight": "night_on_board", "unknown": "no_place"}.get(stay["kind"])
        return self(key) if key else stay["place"]

    def stay_hotels(self, stay: dict) -> str:
        """Its hotels, and the nights that lack one."""
        lacking = stay["nights_without_hotel"]
        if stay["kind"] == "flight" or not stay["nights"]:
            return ""
        if lacking == stay["nights"]:
            return self("no_hotel")
        missing = [self("nights_no_hotel", nights=self.count("nights", lacking))] if lacking else []
        return " · ".join([", ".join(stay["hotels"]), *missing])

    @staticmethod
    def flight(booking: dict) -> str:
        """JetSMART JA 123 AEP → SCL."""
        route = " → ".join(c for c in (booking["from_airport"], booking["to_airport"]) if c)
        return " ".join(p for p in (booking["provider"], booking["flight_number"], route) if p)

    def leaves(self, flight: dict) -> str:
        return self.moment(f"{flight['start_date']}T{flight['start_time'] or ''}")

    def checkin_notice(self, flight: dict) -> str:
        lines = [self("notice_checkin", flight=self.flight(flight), when=self.leaves(flight))]
        if flight["confirmation_code"]:
            lines.append(self("notice_code", code=flight["confirmation_code"]))
        return "\n".join([*lines, flight["trip_name"]])

    def stay_notice(self, stay: dict) -> str:
        first = self(f"notice_stay_{stay['type']}", name=stay["provider"])
        if stay["start_time"]:
            first += f", {self('notice_from', time=stay['start_time'])}"
        code = self("notice_code", code=stay["confirmation_code"]) if stay["confirmation_code"] else ""
        return "\n".join(line for line in (first, stay["address"], code, stay["trip_name"]) if line)

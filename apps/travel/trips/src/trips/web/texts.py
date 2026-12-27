"""The page's words in English and Spanish, the languages of lo9i's apps. lo9i gives the app's language in the
page's first address (?lang=es); app.py keeps it in a cookie for the next requests, which come without it. Dates and
amounts are written in the language's way too."""

from datetime import date

LANGUAGES = ("en", "es")

TEXTS = {
    "en": {
        "title": "Trips",
        "new_trip": "New trip",
        "your_trips": "Your trips",
        "pick_hint": "Click one to see it on the right.",
        "empty": "No trips yet. Add one here, or send the assistant a booking confirmation.",
        "none_picked": "The trip you pick shows here.",
        "trip": "Trip",
        "name": "Name",
        "destination": "Destination",
        "dates": "Dates",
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
        "no_expenses": "No other expenses.",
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
    },
    "es": {
        "title": "Viajes",
        "new_trip": "Nuevo viaje",
        "your_trips": "Tus viajes",
        "pick_hint": "Haz clic en uno para verlo a la derecha.",
        "empty": "Todavía no hay viajes. Agrega uno aquí, o envíale al asistente la confirmación de una reserva.",
        "none_picked": "El viaje que elijas se muestra aquí.",
        "trip": "Viaje",
        "name": "Nombre",
        "destination": "Destino",
        "dates": "Fechas",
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
        "no_expenses": "No hay otros gastos.",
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

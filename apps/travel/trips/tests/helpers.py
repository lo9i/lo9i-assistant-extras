"""A booking's fields, all of them, as the service takes them."""

EMPTY = ("confirmation_code", "start_date", "start_time", "end_date", "end_time", "cost", "currency", "notes")
FLIGHT = dict.fromkeys(EMPTY) | {
    "type": "flight",
    "provider": "JetSMART",
    "from_airport": "AEP",
    "to_airport": "SCL",
    "start_date": "2027-01-06",
    "start_time": "20:00",
    "end_date": "2027-01-06",
    "end_time": "22:22",
}
CALENDARS = [
    {"id": "mac:WORK", "name": "Calendar", "account": "Work", "writable": True, "default": True},
    {"id": "mac:OWN", "name": "Calendar", "account": "Own", "writable": True, "default": False},
    {"id": "mac:HOLIDAYS", "name": "Holidays", "account": "Own", "writable": False, "default": False},
]
HOTEL = dict.fromkeys(EMPTY) | {
    "type": "hotel",
    "provider": "Plaza",
    "start_date": "2027-01-06",
    "end_date": "2027-01-10",
}

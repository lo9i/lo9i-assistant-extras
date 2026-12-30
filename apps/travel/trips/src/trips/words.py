"""The words of the page, the reminders and the day's list in English and Spanish, the languages of lo9i's apps, with
dates and amounts written each language's way. lo9i gives the app's language in the page's first address (?lang=es) and
to the tools it calls itself; the last one is kept for the reminders, which nobody asks for (db.setting)."""

import re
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
        "no_bookings": "No hotels, museums, tours, restaurants or shows yet.",
        "type": "Type",
        "type_flight": "Flight",
        "type_hotel": "Hotel",
        "type_rental": "Rental",
        "type_bus": "Bus",
        "type_train": "Train",
        "type_transfer": "Transfer",
        "type_museum": "Museum",
        "type_tour": "Tour",
        "type_restaurant": "Restaurant",
        "type_show": "Show",
        "rides": "Transport",
        "no_rides": "No flights, buses, trains, transfers or rentals yet.",
        "lodging": "Lodging",
        "activities": "Activities",
        "add_lodging": "Lodging",
        "add_activity": "Activity",
        "activity_name": "Name",
        "type_other": "Other",
        "code": "Confirmation code",
        "start_time": "Start time",
        "end_time": "End time",
        "cost": "Cost",
        "currency": "Currency",
        "itinerary": "Itinerary",
        "calendar": "Calendar",
        "calendar_night": "Night there",
        "calendar_nothing": "Nothing planned.",
        "mark_flight": "Flight",
        "mark_ride": "Transport",
        "mark_checkin": "Check-in opens",
        "mark_hotel": "Night in a hotel",
        "mark_plan": "Plans",
        "add_item": "Add item",
        "no_items": "Nothing planned yet.",
        "item_title": "What",
        "date": "Date",
        "time": "Time",
        "place": "Place or address",
        "budget": "Budget",
        "budget_in": "Budget in {currency}",
        "spent": "Spent",
        "left": "Left",
        "over": "Over budget",
        "remove_expense_ask": "Remove “{name}”?",
        "total": "Total",
        "no_cost": "no cost added",
        "no_rate": "no exchange rate yet",
        "booked_flight_one": "{n} flight",
        "booked_flight_other": "{n} flights",
        "booked_hotel_one": "{n} hotel",
        "booked_hotel_other": "{n} hotels",
        "booked_rental_one": "{n} rental",
        "booked_rental_other": "{n} rentals",
        "booked_bus_one": "{n} bus",
        "booked_bus_other": "{n} buses",
        "booked_train_one": "{n} train",
        "booked_train_other": "{n} trains",
        "booked_transfer_one": "{n} transfer",
        "booked_transfer_other": "{n} transfers",
        "booked_museum_one": "{n} museum",
        "booked_museum_other": "{n} museums",
        "booked_tour_one": "{n} tour",
        "booked_tour_other": "{n} tours",
        "booked_restaurant_one": "{n} restaurant",
        "booked_restaurant_other": "{n} restaurants",
        "booked_show_one": "{n} show",
        "booked_show_other": "{n} shows",
        "booked_other_one": "{n} other",
        "booked_other_other": "{n} others",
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
        "error_check_place": "Is this the place? If the pin is right, save it. If not, pick another as you type.",
        "error_unknown_place": "Not found on the map. Pick one as you type, or save it anyway without a pin.",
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
        "map_days": "Days",
        "map_every_day": "All",
        "map_no_day": "No day",
        "map_bigger": "Bigger or smaller map",
        "show_on_map": "Show on the map",
        "on_arrival": "On arrival: {difference}",
        "same_time": "No time difference with {place}",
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
        "arrival_time": "Arrival",
        "flight_time": "Flight time",
        "local_times": "Local times",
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
        "no_budget": "No budget",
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
        "pack_passport": "Passport",
        "pack_id_card": "ID card",
        "pack_cards": "Cards and some cash",
        "pack_insurance": "Travel insurance",
        "pack_adapter": "Plug adapter",
        "pack_license": "Driving license",
        "pack_underwear": "Underwear",
        "pack_socks": "Socks",
        "pack_tshirts": "T-shirts",
        "pack_trousers": "Trousers",
        "pack_shoes": "Comfortable shoes",
        "pack_sleepwear": "Sleepwear",
        "pack_toiletries": "Toiletries",
        "pack_medicine": "Medicines",
        "pack_charger": "Phone charger",
        "pack_power_bank": "Power bank",
        "pack_headphones": "Headphones",
        "pack_sunscreen": "Sunscreen",
        "pack_sunglasses": "Sunglasses",
        "pack_cap": "Cap",
        "pack_shorts": "Shorts",
        "pack_swimsuit": "Swimsuit",
        "pack_sandals": "Sandals",
        "pack_sweater": "Sweater",
        "pack_jacket": "Jacket",
        "pack_thermals": "Thermal clothing",
        "pack_gloves": "Gloves",
        "pack_beanie": "Warm hat",
        "pack_scarf": "Scarf",
        "pack_raincoat": "Raincoat",
        "pack_umbrella": "Umbrella",
        "pack_neck_pillow": "Neck pillow",
        "pack_liquids_bag": "Clear bag for liquids",
        "packing": "Packing list",
        "packing_suggest": "Suggest",
        "packing_suggest_hint": "From how long the trip is, its weather and whether it's abroad",
        "packing_empty": "Suggest one from the weather and the days, or write your own.",
        "packing_add": "Add to the list…",
        "templates": "Templates",
        "template_name": "Save this list as",
        "template_use": "Add to this trip",
        "no_templates": "No templates yet. Save this list to use it on another trip.",
        "close": "Close",
        "spots": "Saved places",
        "no_spots": "Restaurants and sights you may go to, on the map.",
        "add_spot": "Add place",
        "spot_name": "Name",
        "spots_suggested": "Places it may be",
        "sights": "What to visit",
        "sights_in": "What to visit in",
        "sights_title": "What to visit in {town}",
        "sights_reading": "Finding what to visit…",
        "sights_none": "Nothing found to visit here.",
        "sights_unread": "It couldn't be looked up now; try again in a while.",
        "sights_all": "All",
        "sights_top": "Not to miss",
        "sights_must": "Must see",
        "sights_filter": "Categories",
        "sights_from_hotel": "{far} from the hotel",
        "sights_from_centre": "{far} from the centre",
        "sights_free": "Free",
        "sights_photo": "Photo",
        "cat_museum": "Museum",
        "cat_viewpoint": "Viewpoint",
        "cat_church": "Church",
        "cat_market": "Market",
        "cat_culture": "Culture",
        "cat_park": "Park",
        "cat_beach": "Beach",
        "cat_square": "Square",
        "cat_building": "Building",
        "cat_area": "Area",
        "cat_monument": "Monument",
        "cat_fun": "Family fun",
        "cat_tour": "Tours",
        "tour": "Tour",
        "day_trip": "Day trip",
        "tours_tips": "Tip-based",
        "tours_meeting": "Starts at",
        "tours_book": "See or book",
        "cat_other": "Attraction",
        "sights_add": "Save",
        "sights_added": "Saved",
        "details": "Details",
        "close": "Close",
        "about_reading": "Reading about it…",
        "about_unread": "It couldn't be read now; try again in a while.",
        "about_nothing": "Nothing else is known about it.",
        "about_hours": "Hours",
        "about_website": "Website",
        "about_from": "From {source}",
        "spot_food": "Food",
        "spot_sight": "Sight",
        "spot_tour": "Tour",
        "spot_shop": "Shop",
        "spot_other": "Other",
        "spot_day": "Put on a day…",
        "weather_usual": "usual",
        "weather_usual_hint": "What these days are usually like; the forecast comes 15 days before",
        "weather_rain": "{n}% chance of rain",
        "rain_one": "rain on 1 day",
        "rain_other": "rain on {n} days",
        "w_sun": "Sunny",
        "w_partly": "Partly cloudy",
        "w_cloud": "Cloudy",
        "w_fog": "Fog",
        "w_rain": "Rain",
        "w_snow": "Snow",
        "w_storm": "Storm",
        "leave_at": "Leave from {origin} at {time}",
        "leave_why": "{drive} by car with traffic + {there} at the airport",
        "leave_home": "home",
        "airport_field": "Hours at the airport before departure",
        "notice_leave": "🚗 Leave from {origin} at {time} for {flight}",
        "notice_leave_why": "Departs {when}: {why}",
        "fs_canceled": "Canceled",
        "fs_diverted": "Diverted to another airport",
        "fs_late": "Delayed {time}: departs {at}",
        "fs_early": "Moved {time} earlier: departs {at}",
        "fs_on_time": "On time",
        "fs_on_time_again": "Back on time: departs {at}",
        "fs_air": "In the air, lands {at}",
        "fs_landed": "Landed",
        "fs_gate": "Gate {gate}",
        "fs_terminal": "Terminal {terminal}",
        "fs_terminal_changed": "Now from terminal {terminal}",
        "watch_number": "Add its number with the airline's code (like {example}) to be told of delays.",
        "watch_no_key": "To be told of delays, cancellations and gates, add the free AeroDataBox key in Plugins › Trips.",
        "watch_bad_key": "AeroDataBox doesn't take the key in Plugins › Trips: flights aren't being watched.",
        "watch_used_up": "This month's free flight lookups are used up: flights aren't being watched.",
        "nationality": "Nationality",
        "nationality_hint": "For what they need to get in",
        "entry_free": "no visa, up to {days} days",
        "entry_free_open": "no visa",
        "entry_on_arrival": "visa on arrival",
        "entry_eta": "online travel permit before the trip",
        "entry_e_visa": "online visa before the trip",
        "entry_visa": "visa needed before the trip",
        "entry_refused": "entry may be refused",
        "entry_source": "A guide from",
        "entry_confirm": "confirm it with IATA",
        "entry_missing": "Add each traveler's nationality to see what they may need to enter.",
        "calendar_on": "In your calendar",
        "calendar_off": "Add to calendar",
        "calendar_remove": "Remove from your calendar",
        "calendar_flights_one": "{n} flight",
        "calendar_flights_other": "{n} flights",
        "calendar_hotels_one": "{n} hotel",
        "calendar_hotels_other": "{n} hotels",
        "calendar_activities_one": "{n} activity",
        "calendar_activities_other": "{n} activities",
        "calendar_rides_one": "{n} transfer",
        "calendar_rides_other": "{n} transfers",
        "calendar_added_one": "{n} event was added to {calendar}.",
        "calendar_added_other": "{n} events were added to {calendar}.",
        "calendar_added_none": "Nothing to add yet: what you add to the trip with a date goes into your calendar.",
        "calendar_removed_one": "{n} event was removed from your calendar.",
        "calendar_removed_other": "{n} events were removed from your calendar.",
        "calendar_removed_none": "There was nothing of this trip in your calendar.",
        "calendar_which": "Which calendar?",
        "calendar_which_hint": "For all your trips. Those already in another calendar move to the one you pick.",
        "calendar_change": "Change the calendar",
        "calendar_picked": "Your trips go to {calendar}.",
        "calendar_moved": "Your trips' events are now in {calendar}.",
        "calendar_unread": "Your calendars couldn't be read. {why}",
        "error_pick_calendar": "Pick which calendar your trips go to.",
        "calendar_later": "The calendar couldn't be updated now; it's tried again by itself.",
        "calendar_problem": "The calendar couldn't be updated; it's tried again by itself. {why}",
        "share": "Share",
        "shared": "Shared by link",
        "share_on": "It's shared: whoever has the link sees it.",
        "share_stopped": "It's no longer shared: the link stopped working.",
        "share_title": "Share this trip",
        "error_bad_address": "One of the addresses isn't an email address.",
        "error_nobody": "Pick who to send it to, or write their email.",
        "error_too_many": "Send it to 10 people at most.",
        "share_to": "Send the PDF by email to",
        "share_to_hint": "A contact's name, or emails separated by commas",
        "share_note": "Note (optional)",
        "share_preview": "See PDF",
        "share_download": "Download",
        "share_send": "Send",
        "share_looking": "Looking in your contacts…",
        "share_nobody_found": "Nobody with an email in your contacts. Write the address.",
        "share_no_contacts": "Your contacts couldn't be read; write the address. {why}",
        "share_sent": "The PDF was sent to {to}.",
        "share_making": "Making the PDF…",
        "share_sending": "Sending…",
        "share_done": "Sent",
        "share_no_pdf": "The PDF couldn't be made, so nothing was sent. Try again.",
        "share_unsure": "There was no answer in time: it may have been sent. Look in your Sent mail before trying again.",
        "share_not_sent": "It wasn't sent. {why}",
        "mail_body": "Here's the trip {trip}: the flights, hotels and itinerary are in the attached PDF.",
        "pdf_places_one": "1 plan",
        "pdf_places_other": "{n} plans",
        "pdf_usual": "usual temperature",
        "pdf_forecast": "forecast",
        "pdf_free_day": "Nothing planned yet",
        "pdf_useful": "Good to know",
        "pdf_emergency": "Emergencies",
        "pdf_currency": "Currency",
        "pdf_plugs": "Plugs",
        "pdf_plug": "Type {letter}",
        "pdf_rate": "Rate of {day}, from {source}",
        "pdf_languages": "Language",
        "pdf_time": "Local time",
        "pdf_entry": "Entry",
        "pdf_entry_source": "Entry is a guide from the Passport Index: confirm it with the airline or IATA.",
        "pdf_no_bags": "Check the baggage allowance with the airline.",
        "pdf_pending": "Pending",
        "pdf_checkin": "Check-in opens",
        "pdf_fare": "Fare",
        "pdf_rain": "{n}% rain",
        "pdf_page": "Page {n} of {of}",
        "pdf_photos": "Photos, from Wikimedia Commons: {who}.",
        "pdf_mapped": "Map: © OpenStreetMap contributors.",
        "pdf_told": "Descriptions and facts: Wikipedia (CC BY-SA), Wikidata and OpenStreetMap.",
        "pdf_weathered": "Weather: Open-Meteo.",
        "share_what": "The PDF and the page to download have the itinerary, what's booked with its confirmation codes and the packing list. No costs, documents or notes. The link is the same without the codes.",
        "share_file": "Download as a page",
        "share_file_hint": "A file to send by chat. It doesn't change after you send it.",
        "share_start": "Create link",
        "share_stop": "Stop sharing",
        "share_link": "Link, always up to date",
        "share_no_url": "A link needs a public address, set once in Plugins › Trips.",
        "share_updated": "Always up to date",
        "flights": "Flights",
        "hotels": "Hotels",
        "rate_of": "1 {to} = {rate} {currency}, {day}",
        "summary_spent": "Spent",
        "summary_nights": "Nights",
        "summary_cities": "Cities",
        "summary_km": "Flown",
        "summary_flights_one": "1 flight",
        "summary_flights_other": "{n} flights",
        "summary_of": "of {budget}",
        "fare": "Fare",
        "fare_hint": "As the airline calls it: says which bags it includes",
        "bag_personal_item": "Personal item",
        "bag_carry_on": "Carry-on",
        "bag_checked_bag": "Checked bag",
        "bag_included": "included",
        "bag_extra": "paid apart",
        "bag_depends": "depends on the fare",
        "bag_linear": "{n} cm in all",
        "bag_source": "Airline's rules",
        "bag_checked": "checked {when}",
        "bag_missing": "Ask the assistant to look up {airline}'s baggage rules.",
        "todos": "To do",
        "todos_none": "Nothing left to do.",
        "todo_dismiss": "Not needed",
        "todo_restore": "Show hidden ({n})",
        "todo_hotel": "Book a hotel in {place}",
        "todo_hotel_unknown": "Book a hotel",
        "todo_flight": "Complete {flight}",
        "todo_lacks": "Add its {names}",
        "todo_flight_number": "flight number",
        "todo_confirmation_code": "confirmation code",
        "todo_fare": "fare",
        "todo_checkin": "Check in for {flight}",
        "todo_opens": "opens {when}",
        "todo_open": "open now",
        "todo_document": "{name}'s document",
        "todo_document_missing": "not added yet",
        "todo_entry": "Paperwork for {name}",
        "todo_packing": "Pack",
        "todo_left_one": "1 item left",
        "todo_left_other": "{n} items left",
        "todo_no_list": "no list yet",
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
        "no_bookings": "Todavía no hay hoteles, museos, tours, restaurantes ni espectáculos.",
        "type": "Tipo",
        "type_flight": "Vuelo",
        "type_hotel": "Hotel",
        "type_rental": "Alquiler",
        "type_bus": "Bus",
        "type_train": "Tren",
        "type_transfer": "Traslado",
        "type_museum": "Museo",
        "type_tour": "Tour",
        "type_restaurant": "Restaurante",
        "type_show": "Espectáculo",
        "rides": "Traslados",
        "no_rides": "Todavía no hay vuelos, buses, trenes, traslados ni alquileres.",
        "lodging": "Alojamiento",
        "activities": "Actividades",
        "add_lodging": "Alojamiento",
        "add_activity": "Actividad",
        "activity_name": "Nombre",
        "type_other": "Otra",
        "code": "Código de confirmación",
        "start_time": "Hora de inicio",
        "end_time": "Hora de fin",
        "cost": "Costo",
        "currency": "Moneda",
        "itinerary": "Itinerario",
        "calendar": "Calendario",
        "calendar_night": "Noche ahí",
        "calendar_nothing": "Nada planeado.",
        "mark_flight": "Vuelo",
        "mark_ride": "Traslado",
        "mark_checkin": "Abre el check-in",
        "mark_hotel": "Noche de hotel",
        "mark_plan": "Planes",
        "add_item": "Agregar actividad",
        "no_items": "Todavía no hay nada planeado.",
        "item_title": "Qué",
        "date": "Fecha",
        "time": "Hora",
        "place": "Lugar o dirección",
        "budget": "Presupuesto",
        "budget_in": "Presupuesto en {currency}",
        "spent": "Gastado",
        "left": "Queda",
        "over": "Excedido",
        "remove_expense_ask": "¿Quitar “{name}”?",
        "total": "Total",
        "no_cost": "sin costo cargado",
        "no_rate": "todavía sin cotización",
        "booked_flight_one": "{n} vuelo",
        "booked_flight_other": "{n} vuelos",
        "booked_hotel_one": "{n} hotel",
        "booked_hotel_other": "{n} hoteles",
        "booked_rental_one": "{n} alquiler",
        "booked_rental_other": "{n} alquileres",
        "booked_bus_one": "{n} bus",
        "booked_bus_other": "{n} buses",
        "booked_train_one": "{n} tren",
        "booked_train_other": "{n} trenes",
        "booked_transfer_one": "{n} traslado",
        "booked_transfer_other": "{n} traslados",
        "booked_museum_one": "{n} museo",
        "booked_museum_other": "{n} museos",
        "booked_tour_one": "{n} tour",
        "booked_tour_other": "{n} tours",
        "booked_restaurant_one": "{n} restaurante",
        "booked_restaurant_other": "{n} restaurantes",
        "booked_show_one": "{n} espectáculo",
        "booked_show_other": "{n} espectáculos",
        "booked_other_one": "{n} otra",
        "booked_other_other": "{n} otras",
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
        "error_check_place": "¿Es este el lugar? Si el pin está bien, guárdalo. Si no, elige otro mientras escribes.",
        "error_unknown_place": "No está en el mapa. Elige uno mientras escribes, o guárdalo igual sin pin.",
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
        "map_days": "Días",
        "map_every_day": "Todos",
        "map_no_day": "Sin día",
        "map_bigger": "Agrandar o achicar el mapa",
        "show_on_map": "Ver en el mapa",
        "on_arrival": "Al llegar: {difference}",
        "same_time": "Sin diferencia horaria con {place}",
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
        "arrival_time": "Hora de llegada",
        "flight_time": "Tiempo de vuelo",
        "local_times": "Horarios locales",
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
        "no_budget": "Sin presupuesto",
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
        "pack_passport": "Pasaporte",
        "pack_id_card": "DNI",
        "pack_cards": "Tarjetas y algo de efectivo",
        "pack_insurance": "Seguro de viaje",
        "pack_adapter": "Adaptador de enchufe",
        "pack_license": "Licencia de conducir",
        "pack_underwear": "Ropa interior",
        "pack_socks": "Medias",
        "pack_tshirts": "Remeras",
        "pack_trousers": "Pantalones",
        "pack_shoes": "Zapatillas cómodas",
        "pack_sleepwear": "Pijama",
        "pack_toiletries": "Artículos de higiene",
        "pack_medicine": "Medicamentos",
        "pack_charger": "Cargador del celular",
        "pack_power_bank": "Batería externa",
        "pack_headphones": "Auriculares",
        "pack_sunscreen": "Protector solar",
        "pack_sunglasses": "Anteojos de sol",
        "pack_cap": "Gorra",
        "pack_shorts": "Shorts",
        "pack_swimsuit": "Traje de baño",
        "pack_sandals": "Ojotas",
        "pack_sweater": "Buzo",
        "pack_jacket": "Campera",
        "pack_thermals": "Ropa térmica",
        "pack_gloves": "Guantes",
        "pack_beanie": "Gorro de lana",
        "pack_scarf": "Bufanda",
        "pack_raincoat": "Piloto",
        "pack_umbrella": "Paraguas",
        "pack_neck_pillow": "Almohada de cuello",
        "pack_liquids_bag": "Bolsa transparente para líquidos",
        "packing": "Para la valija",
        "packing_suggest": "Sugerir",
        "packing_suggest_hint": "Según la duración, el clima y si es al exterior",
        "packing_empty": "Pide una sugerida según el clima y los días, o escribe la tuya.",
        "packing_add": "Agregar a la lista…",
        "templates": "Plantillas",
        "template_name": "Guardar esta lista como",
        "template_use": "Agregar a este viaje",
        "no_templates": "Todavía no hay plantillas. Guarda esta lista para usarla en otro viaje.",
        "close": "Cerrar",
        "spots": "Lugares guardados",
        "no_spots": "Restaurantes y lugares a los que quizás vayan, en el mapa.",
        "add_spot": "Agregar lugar",
        "spot_name": "Nombre",
        "spots_suggested": "Lugares que puede ser",
        "sights": "Qué visitar",
        "sights_in": "Qué visitar en",
        "sights_title": "Qué visitar en {town}",
        "sights_reading": "Buscando qué visitar…",
        "sights_none": "No se encontró nada para visitar acá.",
        "sights_unread": "No se pudo buscar ahora; prueba de nuevo en un rato.",
        "sights_all": "Todo",
        "sights_top": "Imperdibles",
        "sights_must": "Imperdible",
        "sights_filter": "Categorías",
        "sights_from_hotel": "a {far} del hotel",
        "sights_from_centre": "a {far} del centro",
        "sights_free": "Gratis",
        "sights_photo": "Foto",
        "cat_museum": "Museo",
        "cat_viewpoint": "Mirador",
        "cat_church": "Iglesia",
        "cat_market": "Mercado",
        "cat_culture": "Cultura",
        "cat_park": "Parque",
        "cat_beach": "Playa",
        "cat_square": "Plaza",
        "cat_building": "Edificio",
        "cat_area": "Paseo o barrio",
        "cat_monument": "Monumento",
        "cat_fun": "Diversión",
        "cat_tour": "Tours",
        "tour": "Tour",
        "day_trip": "Excursión por el día",
        "tours_tips": "Con propina",
        "tours_meeting": "Parte en",
        "tours_book": "Ver o reservar",
        "cat_other": "Atracción",
        "sights_add": "Guardar",
        "sights_added": "Guardado",
        "details": "Detalles",
        "close": "Cerrar",
        "about_reading": "Leyendo sobre el lugar…",
        "about_unread": "No se pudo leer ahora; prueba de nuevo en un rato.",
        "about_nothing": "No se sabe nada más del lugar.",
        "about_hours": "Horario",
        "about_website": "Sitio web",
        "about_from": "De {source}",
        "spot_food": "Comida",
        "spot_sight": "Para visitar",
        "spot_tour": "Tour",
        "spot_shop": "Compras",
        "spot_other": "Otro",
        "spot_day": "Poner en un día…",
        "weather_usual": "habitual",
        "weather_usual_hint": "Lo habitual en estos días; el pronóstico llega 15 días antes",
        "weather_rain": "{n}% de probabilidad de lluvia",
        "rain_one": "lluvia 1 día",
        "rain_other": "lluvia {n} días",
        "w_sun": "Soleado",
        "w_partly": "Algo nublado",
        "w_cloud": "Nublado",
        "w_fog": "Niebla",
        "w_rain": "Lluvia",
        "w_snow": "Nieve",
        "w_storm": "Tormenta",
        "leave_at": "Salir de {origin} a las {time}",
        "leave_why": "{drive} en auto con tráfico + {there} en el aeropuerto",
        "leave_home": "casa",
        "airport_field": "Horas en el aeropuerto antes de salir",
        "notice_leave": "🚗 Hay que salir de {origin} a las {time} para {flight}",
        "notice_leave_why": "Sale el {when}: {why}",
        "fs_canceled": "Cancelado",
        "fs_diverted": "Desviado a otro aeropuerto",
        "fs_late": "Demorado {time}: sale {at}",
        "fs_early": "Adelantado {time}: sale {at}",
        "fs_on_time": "En horario",
        "fs_on_time_again": "De nuevo en horario: sale {at}",
        "fs_air": "En vuelo, llega {at}",
        "fs_landed": "Aterrizó",
        "fs_gate": "Puerta {gate}",
        "fs_terminal": "Terminal {terminal}",
        "fs_terminal_changed": "Ahora sale de la terminal {terminal}",
        "watch_number": "Agrega su número con el código de la aerolínea (como {example}) para que te avise de demoras.",
        "watch_no_key": "Para que te avise de demoras, cancelaciones y puertas, agrega la clave gratuita de AeroDataBox en Plugins › Trips.",
        "watch_bad_key": "AeroDataBox no acepta la clave de Plugins › Trips: no se están siguiendo los vuelos.",
        "watch_used_up": "Se acabaron las consultas gratuitas de vuelos de este mes: no se están siguiendo los vuelos.",
        "nationality": "Nacionalidad",
        "nationality_hint": "Para saber qué necesita para entrar",
        "entry_free": "sin visa, hasta {days} días",
        "entry_free_open": "sin visa",
        "entry_on_arrival": "visa al llegar",
        "entry_eta": "permiso electrónico antes de viajar",
        "entry_e_visa": "visa electrónica antes de viajar",
        "entry_visa": "necesita visa antes de viajar",
        "entry_refused": "podrían no dejarle entrar",
        "entry_source": "Orientativo, según",
        "entry_confirm": "confírmalo en IATA",
        "entry_missing": "Agrega la nacionalidad de cada viajero para ver qué podría necesitar para entrar.",
        "calendar_on": "En tu calendario",
        "calendar_off": "Agregar al calendario",
        "calendar_remove": "Quitar de tu calendario",
        "calendar_flights_one": "{n} vuelo",
        "calendar_flights_other": "{n} vuelos",
        "calendar_hotels_one": "{n} hotel",
        "calendar_hotels_other": "{n} hoteles",
        "calendar_activities_one": "{n} actividad",
        "calendar_activities_other": "{n} actividades",
        "calendar_rides_one": "{n} traslado",
        "calendar_rides_other": "{n} traslados",
        "calendar_added_one": "Se agregó {n} evento a {calendar}.",
        "calendar_added_other": "Se agregaron {n} eventos a {calendar}.",
        "calendar_added_none": "Todavía no hay nada para agregar: lo que sumes al viaje con fecha va a tu calendario.",
        "calendar_removed_one": "Se quitó {n} evento de tu calendario.",
        "calendar_removed_other": "Se quitaron {n} eventos de tu calendario.",
        "calendar_removed_none": "No había nada de este viaje en tu calendario.",
        "calendar_which": "¿Qué calendario?",
        "calendar_which_hint": "Para todos tus viajes. Los que ya están en otro calendario pasan al que elijas.",
        "calendar_change": "Cambiar el calendario",
        "calendar_picked": "Tus viajes van a {calendar}.",
        "calendar_moved": "Los eventos de tus viajes ahora están en {calendar}.",
        "calendar_unread": "No se pudieron leer tus calendarios. {why}",
        "error_pick_calendar": "Elige a qué calendario van tus viajes.",
        "calendar_later": "No se pudo actualizar el calendario ahora; se intenta de nuevo solo.",
        "calendar_problem": "No se pudo actualizar el calendario; se intenta de nuevo solo. {why}",
        "share": "Compartir",
        "shared": "Compartido por enlace",
        "share_on": "Está compartido: quien tenga el enlace lo ve.",
        "share_stopped": "Ya no está compartido: el enlace dejó de funcionar.",
        "share_title": "Compartir este viaje",
        "error_bad_address": "Una de las direcciones no es un email.",
        "error_nobody": "Elige a quién mandárselo, o escribe su email.",
        "error_too_many": "Mándalo a 10 personas como máximo.",
        "share_to": "Mandar el PDF por email a",
        "share_to_hint": "El nombre de un contacto, o emails separados por comas",
        "share_note": "Nota (opcional)",
        "share_preview": "Ver PDF",
        "share_download": "Descargar",
        "share_send": "Enviar",
        "share_looking": "Buscando en tus contactos…",
        "share_nobody_found": "Nadie con email en tus contactos. Escribe la dirección.",
        "share_no_contacts": "No se pudieron leer tus contactos; escribe la dirección. {why}",
        "share_sent": "El PDF se envió a {to}.",
        "share_making": "Generando PDF…",
        "share_sending": "Enviando…",
        "share_done": "Enviado",
        "share_no_pdf": "No se pudo generar el PDF, así que no se envió nada. Prueba de nuevo.",
        "share_unsure": "No hubo respuesta a tiempo: puede que se haya enviado. Mira en Enviados de tu correo antes de probar de nuevo.",
        "share_not_sent": "No se envió. {why}",
        "mail_body": "Te comparto el viaje {trip}: los vuelos, hoteles e itinerario están en el PDF adjunto.",
        "pdf_places_one": "1 plan",
        "pdf_places_other": "{n} planes",
        "pdf_usual": "temperatura habitual",
        "pdf_forecast": "pronóstico",
        "pdf_free_day": "Sin planes todavía",
        "pdf_useful": "Información útil",
        "pdf_emergency": "Emergencias",
        "pdf_currency": "Moneda",
        "pdf_plugs": "Enchufes",
        "pdf_plug": "Tipo {letter}",
        "pdf_rate": "Cotización del {day}, de {source}",
        "pdf_languages": "Idioma",
        "pdf_time": "Hora local",
        "pdf_entry": "Ingreso",
        "pdf_entry_source": "El ingreso es orientativo, según el Passport Index: confírmalo con la aerolínea o IATA.",
        "pdf_no_bags": "Consulta el equipaje permitido con la aerolínea.",
        "pdf_pending": "Pendiente",
        "pdf_checkin": "Abre el check-in",
        "pdf_fare": "Tarifa",
        "pdf_rain": "{n}% lluvia",
        "pdf_page": "Página {n} de {of}",
        "pdf_photos": "Fotos, de Wikimedia Commons: {who}.",
        "pdf_mapped": "Mapa: © colaboradores de OpenStreetMap.",
        "pdf_told": "Descripciones y datos: Wikipedia (CC BY-SA), Wikidata y OpenStreetMap.",
        "pdf_weathered": "Clima: Open-Meteo.",
        "share_what": "El PDF y la página para descargar llevan el itinerario, las reservas con sus códigos y la lista para la valija. Sin costos, documentos ni notas. El enlace es igual, pero sin los códigos.",
        "share_file": "Descargar como página",
        "share_file_hint": "Un archivo para mandar por chat. No cambia después de enviarlo.",
        "share_start": "Crear enlace",
        "share_stop": "Dejar de compartir",
        "share_link": "Enlace, siempre al día",
        "share_no_url": "Un enlace necesita una dirección pública, que se configura una vez en Plugins › Trips.",
        "share_updated": "Siempre al día",
        "flights": "Vuelos",
        "hotels": "Hoteles",
        "rate_of": "1 {to} = {rate} {currency}, {day}",
        "summary_spent": "Gastado",
        "summary_nights": "Noches",
        "summary_cities": "Ciudades",
        "summary_km": "Volados",
        "summary_flights_one": "1 vuelo",
        "summary_flights_other": "{n} vuelos",
        "summary_of": "de {budget}",
        "fare": "Tarifa",
        "fare_hint": "Como la llama la aerolínea: dice qué equipaje incluye",
        "bag_personal_item": "Artículo personal",
        "bag_carry_on": "De mano",
        "bag_checked_bag": "En bodega",
        "bag_included": "incluido",
        "bag_extra": "se paga aparte",
        "bag_depends": "según la tarifa",
        "bag_linear": "{n} cm sumando lados",
        "bag_source": "Reglas de la aerolínea",
        "bag_checked": "revisadas el {when}",
        "bag_missing": "Pídele al asistente que busque las reglas de equipaje de {airline}.",
        "todos": "Pendientes",
        "todos_none": "No queda nada pendiente.",
        "todo_dismiss": "No hace falta",
        "todo_restore": "Mostrar ocultos ({n})",
        "todo_hotel": "Reservar hotel en {place}",
        "todo_hotel_unknown": "Reservar hotel",
        "todo_flight": "Completar {flight}",
        "todo_lacks": "Falta: {names}",
        "todo_flight_number": "número de vuelo",
        "todo_confirmation_code": "código de reserva",
        "todo_fare": "tarifa",
        "todo_checkin": "Check-in de {flight}",
        "todo_opens": "abre el {when}",
        "todo_open": "ya está abierto",
        "todo_document": "Documento de {name}",
        "todo_document_missing": "todavía no está cargado",
        "todo_entry": "Trámite de {name}",
        "todo_packing": "Armar la valija",
        "todo_left_one": "falta 1 cosa",
        "todo_left_other": "faltan {n} cosas",
        "todo_no_list": "todavía sin lista",
    },
}
MONTHS = {
    "en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(),
    "es": "ene feb mar abr may jun jul ago sep oct nov dic".split(),
}
MONTH_NAMES = {
    "en": "January February March April May June July August September October November December".split(),
    "es": "Enero Febrero Marzo Abril Mayo Junio Julio Agosto Septiembre Octubre Noviembre Diciembre".split(),
}
WEEKDAYS = {"en": "Mon Tue Wed Thu Fri Sat Sun".split(), "es": "lun mar mié jue vie sáb dom".split()}


# OpenStreetMap's types of place that are worth saying (about.py).
OSM_TYPES = {
    "en": {"theme_park": "Theme park", "fast_food": "Fast food", "place_of_worship": "Place of worship",
           "marketplace": "Market", "mall": "Shopping mall", "arts_centre": "Arts centre"}
    | {k: k.capitalize() for k in ("museum", "attraction", "viewpoint", "gallery", "zoo", "aquarium", "park", "garden",
       "restaurant", "cafe", "bar", "pub", "supermarket", "theatre", "cinema", "beach", "peak", "city", "town",
       "village", "suburb", "neighbourhood", "monument", "memorial", "castle", "ruins", "stadium", "hotel")},
    "es": {"museum": "Museo", "attraction": "Atracción", "viewpoint": "Mirador", "gallery": "Galería", "zoo": "Zoológico",
           "aquarium": "Acuario", "theme_park": "Parque de diversiones", "park": "Parque", "garden": "Jardín",
           "restaurant": "Restaurante", "cafe": "Café", "bar": "Bar", "pub": "Pub", "fast_food": "Comida rápida",
           "mall": "Centro comercial", "supermarket": "Supermercado", "marketplace": "Mercado",
           "place_of_worship": "Templo", "theatre": "Teatro", "cinema": "Cine", "arts_centre": "Centro cultural",
           "beach": "Playa", "peak": "Cerro", "city": "Ciudad", "town": "Ciudad", "village": "Pueblo",
           "suburb": "Barrio", "neighbourhood": "Barrio", "monument": "Monumento", "memorial": "Memorial",
           "castle": "Castillo", "ruins": "Ruinas", "stadium": "Estadio", "hotel": "Hotel"},
}  # fmt: skip
# How OpenStreetMap writes opening hours: "Mo-Fr 09:00-18:00; PH off".
HOURS = {
    "en": dict(zip("Mo Tu We Th Fr Sa Su PH off closed sunrise sunset".split(),
                   [*WEEKDAYS["en"], "holidays", "closed", "closed", "sunrise", "sunset"], strict=True)),
    "es": dict(zip("Mo Tu We Th Fr Sa Su PH off closed sunrise sunset".split(),
                   [*WEEKDAYS["es"], "feriados", "cerrado", "cerrado", "amanecer", "atardecer"], strict=True)),
}  # fmt: skip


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

    @staticmethod
    def counts_in(trip: dict, item: dict) -> str:
        """The currency a cost or an expense counts in (service._money); "" while its rate isn't known."""
        if item["converted"]:
            return item["converted"]["currency"]
        return "" if item["currency"] in trip["unconverted"] else item["currency"]

    @staticmethod
    def booking_name(booking: dict) -> str:
        return " ".join(p for p in (booking["provider"], booking.get("flight_number")) if p)

    def paid(self, trip: dict, types: tuple[str, ...]) -> dict[str, float]:
        """What the bookings of those types add up to, in each currency they count in."""
        out: dict[str, float] = {}
        for b in trip["bookings"]:
            if b["type"] in types and b["cost"] is not None and (currency := self.counts_in(trip, b)):
                out[currency] = round(
                    out.get(currency, 0) + (b["converted"]["amount"] if b["converted"] else b["cost"]), 2
                )
        return out

    def booked(self, trip: dict, currency: str, types: tuple[str, ...], name: str) -> str:
        """What a part of what was spent is, `name` its key: "Transport (1 flight: JetSMART JA710; 1 bus: Turbus)"."""
        paid: dict[str, list[str]] = {}
        for b in trip["bookings"]:
            if b["type"] in types and b["cost"] is not None and self.counts_in(trip, b) == currency:
                paid.setdefault(b["type"], []).append(self.booking_name(b))
        kinds = [f"{self.count(f'booked_{kind}', len(names))}: {', '.join(names)}" for kind, names in paid.items()]
        return f"{self(name)} ({'; '.join(kinds)})" if kinds else self(name)

    def in_calendar(self, there: dict[str, int]) -> str:
        """What a trip has in the calendar (calendar_sync.there): "2 flights, 0 hotels, 0 activities"."""
        return ", ".join(self.count(f"calendar_{kind}", n) for kind, n in there.items())

    def count(self, key: str, n: int, **values: str) -> str:
        """`key`_one or `key`_other, by n."""
        return self(f"{key}_{'one' if n == 1 else 'other'}", n=str(n), **values)

    def moment(self, local: str | None, year: bool = False) -> str:
        """2027-01-04T20:00 -> "Mon 4 Jan 20:00"."""
        if not local:
            return ""
        day, _, time = local.partition("T")
        text = self.day(day, weekday=True)
        return f"{text if year else text.rsplit(' ', 1)[0]} {time}".strip()

    def month(self, month: str) -> str:
        """2027-01 -> "January 2027"."""
        return f"{MONTH_NAMES[self.lang][int(month[5:]) - 1]} {month[:4]}"

    def weekdays(self) -> list[str]:
        """From Monday."""
        return WEEKDAYS[self.lang]

    def on_day(self, entry: dict) -> str:
        """What an entry of the calendar (view.calendar) is, beside its title."""
        named = {"place": "", "activity": f"type_{entry['kind']}", "night": "calendar_night", "opens": "mark_checkin"}
        key = named.get(entry["event"], entry["event"])
        return " · ".join(filter(None, (self(key) if key else "", entry["detail"])))

    def lands_on(self, flight: dict) -> str:
        """The day a flight arrives, when it isn't the one it leaves."""
        left, landed = flight["start_date"], flight["end_date"]
        return self.moment(landed) if left and landed and left != landed else ""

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
        """JetSMART JA 123 AEP → SCL; one by land too: Turbus Santiago → Viña del Mar."""
        route = " → ".join(c for c in Words.ends(booking) if c)
        return " ".join(p for p in (booking["provider"], booking.get("flight_number"), route) if p)

    @staticmethod
    def ends(ride: dict) -> tuple[str, str]:
        """Where a flight, or one by land, leaves from and arrives."""
        return tuple(ride.get(f"{end}_airport") or ride.get(f"{end}_place") or "" for end in ("from", "to"))

    def legs(self, flight: dict) -> list[tuple[str, str, str]]:
        """What a flight's times are, each with its value and where: its departure, how long it's in the air when that's
        known, and its arrival, with its day when it's another. One by land may not say when it arrives."""
        left, to = self.ends(flight)
        landed = " · ".join(filter(None, (to, self.lands_on(flight))))
        air = flight.get("minutes_in_air")
        arrives = flight["end_time"] or landed or "from_airport" in flight
        return [
            (self("departure"), flight["start_time"] or "—", left),
            *([(self("flight_time"), self.duration(air), "")] if air else []),
            *([(self("arrival_time"), flight["end_time"] or "—", landed)] if arrives else []),
        ]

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

    # --- When to leave, and how a flight goes ---

    def leaving(self, planned: dict) -> dict[str, str]:
        """`says` when to leave and from where, `why` how it comes out (leave.py's plan)."""
        at = str(planned["leave_at"])
        origin = planned["origin"] or self("leave_home")
        why = self("leave_why", drive=self.duration(planned["drive"]), there=self.duration(planned["there"]))
        return {"says": self("leave_at", origin=origin, time=at[11:16]), "why": why}

    def leave_notice(self, flight: dict, planned: dict) -> str:
        origin, at = planned["origin"] or self("leave_home"), planned["leave_at"].strftime("%H:%M")
        first = self("notice_leave", origin=origin, time=at, flight=self.flight(flight))
        why = self.leaving(planned | {"leave_at": planned["leave_at"].isoformat()})["why"]
        lines = [first, self("notice_leave_why", when=self.leaves(flight), why=why)]
        return "\n".join([*lines, flight["trip_name"]])

    def flight_state(self, state: dict | None) -> dict[str, str] | None:
        """How it goes (status.py), in a few words, with the `tone` they're shown in; None when there's nothing."""
        if not state:
            return None
        status, delay = state["status"], state["delay"] or 0
        if status in ("Canceled", "Diverted"):
            return {"says": self(f"fs_{status.lower()}"), "tone": "danger"}
        if status == "Arrived":
            return {"says": self("fs_landed"), "tone": "ok"}
        if status in ("Departed", "EnRoute", "Approaching"):
            at = (state["arrives"] or "")[11:]
            return {"says": self("fs_air", at=at), "tone": "ok"} if at else None
        if state["departs"] is None:
            return None
        if abs(delay) < 10:
            return {"says": self("fs_on_time"), "tone": "ok"}
        return {"says": self._delay(state), "tone": "warn"}

    def _delay(self, state: dict) -> str:
        key = "fs_late" if state["delay"] > 0 else "fs_early"
        return self(key, time=self.duration(abs(state["delay"])), at=state["departs"][11:])

    def door(self, state: dict | None) -> str:
        """Terminal A · Gate 12."""
        names = [n for n in ("terminal", "gate") if state and state[n]]
        return " · ".join(self(f"fs_{n}", **{n: state[n]}) for n in names) if state else ""

    def flight_notice(self, flight: dict, state: dict, changes: list[str]) -> str:
        """What changed (status.py's news), one to a line."""
        said = {
            "canceled": lambda: f"❌ {self('fs_canceled')}",
            "diverted": lambda: f"⚠️ {self('fs_diverted')}",
            "delay": lambda: (
                f"🕒 {self._delay(state)}" if abs(state["delay"]) >= 10
                else f"🕒 {self('fs_on_time_again', at=state['departs'][11:])}"
            ),
            "gate": lambda: f"🚪 {self('fs_gate', gate=state['gate'])}",
            "terminal": lambda: f"🚪 {self('fs_terminal_changed', terminal=state['terminal'])}",
        }  # fmt: skip
        return "\n".join([f"✈️ {self.flight(flight)}", *(said[c]() for c in changes), flight["trip_name"]])

    # --- The weather, and what they need to get in ---

    def forecast(self, days: list[dict]) -> str:
        """Several days in one: "13° – 30° · rain on 2 days"."""
        if not days:
            return ""
        wet = sum((d["rain"] or 0) >= 50 for d in days)
        low, high = min(d["low"] for d in days), max(d["high"] for d in days)
        parts = [f"{low}° – {high}°", self.count("rain", wet) if wet else ""]
        return " · ".join(p for p in parts if p) + (f" ({self('weather_usual')})" if days[0]["usual"] else "")

    def weather(self, day: dict) -> str:
        """A day's, in words, for its icon."""
        said = [self(f"w_{day['kind']}"), self("weather_rain", n=str(day["rain"])) if day["rain"] else ""]
        return ". ".join(p for p in (*said, self("weather_usual_hint") if day["usual"] else "") if p)

    def todo(self, item: dict, trip: dict) -> dict[str, str]:
        """What's to be done (todos.py) and, under it, what about it."""
        kind = item["kind"]
        if "booking" in item:
            flight = self.flight(next(b for b in trip["bookings"] if b["id"] == item["booking"]))
            if kind == "flight":
                detail = self("todo_lacks", names=", ".join(self(f"todo_{k}") for k in item["lacks"]))
            else:
                opens = item["opens_at"]
                detail = self("todo_opens", when=self.moment(opens)) if opens else self("todo_open")
            return {"title": self(f"todo_{kind}", flight=flight), "detail": detail}
        if kind == "hotel":
            title = self("todo_hotel", place=item["place"]) if item["place"] else self("todo_hotel_unknown")
            return {"title": title, "detail": self.count("nights", item["nights"])}
        if kind == "packing":
            detail = self.count("todo_left", item["left"]) if item["left"] else self("todo_no_list")
            return {"title": self("todo_packing"), "detail": detail}
        if kind == "entry":
            return {"title": self("todo_entry", name=item["traveler"]), "detail": self.entry(item | {"days": None})}
        problem = {"missing": "todo_document_missing", "expired": "doc_expired", "soon": "doc_soon"}[item["problem"]]
        return {"title": self("todo_document", name=item["traveler"]), "detail": self(problem)}

    def bag(self, bag: dict) -> str:
        """55×35×25 cm · 10 kg."""
        size = "×".join(self.number(n) for n in bag["size_cm"]) + " cm" if bag["size_cm"] else ""
        if not size and bag["linear_cm"]:
            size = self("bag_linear", n=self.number(bag["linear_cm"]))
        weight = f"{self.number(bag['weight_kg'])} kg" if bag["weight_kg"] else ""
        return " · ".join(p for p in (size, weight) if p)

    def entry(self, note: dict) -> str:
        if note["needs"] == "free":
            return self("entry_free", days=str(note["days"])) if note["days"] else self("entry_free_open")
        return self(f"entry_{note['needs']}")

    def distance(self, km: float) -> str:
        if km < 0.975:
            return f"{max(50, round(km * 20) * 50)} m"
        text = f"{km:.1f}" if km < 10 else str(round(km))
        return f"{text.replace('.', ',') if self.lang == 'es' else text} km"

    def osm_type(self, type: str) -> str:
        return OSM_TYPES[self.lang].get(type, "")

    def hours(self, text: str) -> str:
        """OpenStreetMap's opening hours: "Mo-Fr 09:00-18:00" -> "lun-vie 09:00-18:00"."""
        if text.strip() == "24/7":
            return "Siempre abierto" if self.lang == "es" else "Always open"
        words = HOURS[self.lang]
        return re.sub(
            r"\b(?:Mo|Tu|We|Th|Fr|Sa|Su|PH|off|closed|sunrise|sunset)\b", lambda m: words[m[0]], text
        ).replace(";", " ·")

    def rate(self, converted: dict, currency: str) -> str:
        """1 USD = 950.40 CLP, 5 Jan 2027."""
        day = self.day(converted["rate_date"])
        rate = self.number(converted["rate"]) if converted["rate"] >= 1 else f"{converted['rate']:.4g}"
        return self("rate_of", to=converted["currency"], rate=rate, currency=currency, day=day)

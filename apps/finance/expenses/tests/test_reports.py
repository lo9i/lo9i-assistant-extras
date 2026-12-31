from datetime import date

import pytest

from expenses import currency, reports, service
from expenses.currency import Currency
from expenses.web.charts import chart

TODAY = date(2026, 3, 15)


@pytest.fixture(autouse=True)
def pesos(conn):
    currency.set(conn, "ARS")


def add(conn, amount, due, **kw):
    if "obligation_id" not in kw:
        kw.setdefault("category", "tax")
    return service.add_bill(conn, amount, due, **kw)


def monthly(conn, code="ARS"):
    return {m.month: m for m in reports.monthly(service.list_bills(conn), TODAY, code)}


def groups(conn):
    return reports.by_asset(conn, service.list_bills(conn), TODAY)


def test_the_last_twelve_months_across_a_year_this_one_first():
    months = reports.last_months(TODAY)
    assert (len(months), months[0], months[2], months[3], months[-1]) == (12, "2026-03", "2026-01", "2025-12", "2025-04")


def test_each_month_is_compared_with_the_one_before(conn):
    add(conn, 200, "2025-12-10")
    add(conn, 100, "2026-01-05")
    add(conn, 150, "2026-01-20")
    add(conn, 50, "2026-02-10")
    found = monthly(conn)
    assert (found["2026-01"].total, found["2026-01"].change, found["2026-01"].ratio) == (250, 50, 0.25)
    assert (found["2026-02"].change, found["2026-02"].ratio) == (-200, -0.8)
    assert (found["2026-03"].total, found["2026-03"].ratio) == (0, -1)
    # Nothing the month before: no percentage.
    assert (found["2025-12"].change, found["2025-12"].ratio) == (200, None)


def test_the_oldest_month_is_compared_with_one_not_listed(conn):
    add(conn, 100, "2025-03-10")
    add(conn, 110, "2025-04-10")
    found = monthly(conn)
    assert "2025-03" not in found
    assert found["2025-04"].ratio == pytest.approx(0.1)


def test_an_obligations_bill_counts_in_its_period_not_its_due_month(conn):
    luz = service.add_obligation(conn, "Luz", "utilities", asset_id="h")
    add(conn, 100, "2026-02-01", obligation_id=luz.id, period="2026-01")
    assert monthly(conn)["2026-01"].total == 100 and monthly(conn)["2026-02"].total == 0
    assert groups(conn)[0].months["2026-01"] == {"ARS": 100}


def test_by_asset_with_its_obligations_and_one_off_bills(conn):
    luz = service.add_obligation(conn, "Luz", "utilities", asset_id="h")
    service.add_obligation(conn, "Gas", "utilities", asset_id="h")
    add(conn, 100, "2026-01-10", obligation_id=luz.id)
    add(conn, 120, "2026-02-10", obligation_id=luz.id)
    add(conn, 30, "2026-02-11", asset_id="h")
    add(conn, 7, "2026-02-12")
    add(conn, 999, "2025-03-12", asset_id="h")  # Before the months shown.
    add(conn, 999, "2026-04-12", asset_id="h")  # After them.

    house, general = groups(conn)
    assert (house.asset.name, house.total, len(house.months)) == ("House", {"ARS": 250}, 12)
    assert (house.months["2026-01"], house.months["2026-02"], house.months["2026-03"]) == ({"ARS": 100}, {"ARS": 150}, {})
    lines = {line.obligation.name if line.obligation else None: line for line in house.lines}
    assert lines["Luz"].months == {"2026-02": {"ARS": 120}, "2026-01": {"ARS": 100}} and lines["Luz"].total == {"ARS": 220}
    assert (lines["Gas"].months, lines["Gas"].total, lines[None].total) == ({}, {}, {"ARS": 30})
    assert (general.asset, general.total) == (None, {"ARS": 7})
    # The two reports agree.
    assert sum(m.total for m in monthly(conn).values()) == house.total["ARS"] + general.total["ARS"]


def test_changes_are_written_with_their_sign_in_the_locale():
    ars = Currency("ARS", "es_AR")
    assert ars.format_change(50) == "+" + ars.format(50)
    assert ars.format_change(-50) == ars.format(-50) and "-" in ars.format_change(-50)
    assert ars.format_change(0) == ars.format(0)
    assert [ars.percent_change(r) for r in (0.125, -0.8, 0)] == ["+12,5%", "-80,0%", "0,0%"]


def test_amounts_are_shortened_for_the_charts():
    ars = Currency("ARS", "es_AR")
    assert [ars.format_compact(a) for a in (0, 1500, 2_000_000)] == ["$0", "$1,5\xa0K", "$2\xa0M"]


def test_a_charts_marks_and_its_round_amounts():
    c = chart([0, 1500, 750], top=10, base=110)
    assert [t for t, _ in c.ticks] == [0, 500, 1000, 1500]
    assert [m.y for m in c.marks] == [110, 10, 60]
    assert [round(m.center) for m in c.marks] == [17, 50, 83]


def test_a_months_bars_share_its_slot():
    c = chart([1, 2, 3, 4], top=0, base=100, per_month=2)
    assert [(m.left, m.center) for m in c.marks] == [(4, 14.5), (25, 35.5), (54, 64.5), (75, 85.5)] and c.slot == 21


@pytest.mark.parametrize("highest", [0.01, 0.3, 1, 7, 99.99, 100, 1234.5, 8_000_000])
def test_the_axis_reaches_the_highest_amount(highest):
    c = chart([highest], top=0, base=100)
    assert 2 <= len(c.ticks) <= 6 and c.ticks[-1][0] >= highest and c.marks[0].y >= 0


def test_a_chart_of_nothing_spent_is_flat():
    c = chart([0.0] * 12, top=10, base=110)
    assert {m.y for m in c.marks} == {110} and c.ticks == [(0, 110)]


def test_each_currency_is_reported_apart(conn):
    add(conn, 1000, "2026-02-10", asset_id="h")
    add(conn, 20, "2026-02-10", asset_id="h", currency="USD")
    add(conn, 30, "2026-03-10", asset_id="h", currency="USD")
    add(conn, 9, "2025-01-10", currency="EUR")  # Before the months shown.
    assert reports.currencies(service.list_bills(conn), TODAY, "ARS") == ["ARS", "USD"]
    assert (monthly(conn)["2026-02"].total, monthly(conn)["2026-03"].total) == (1000, 0)
    assert (monthly(conn, "USD")["2026-03"].total, monthly(conn, "USD")["2026-03"].change) == (30, 10)
    house = groups(conn)[0]
    assert house.total == {"ARS": 1000, "USD": 50} and house.months["2026-02"] == {"ARS": 1000, "USD": 20}

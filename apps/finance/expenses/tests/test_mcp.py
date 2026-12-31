import asyncio
import json

import pytest
from mcp import Client

from expenses.mcp_server import mcp


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPENSES_DB", str(tmp_path / "test.db"))


def call(*calls: tuple[str, dict]) -> list:
    """Run tool calls in order over one in-process session."""

    async def run():
        async with Client(mcp) as client:
            return [await client.call_tool(name, args) for name, args in calls]

    return asyncio.run(run())


def payload(result):
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


def test_full_cycle():
    asset, ob, bill, paid, summary = call(
        ("add_asset", {"name": "Casa Boni", "kind": "house"}),
        ("add_obligation", {"name": "Luz", "category": "utilities", "asset_id": "casa-boni"}),
        ("add_bill", {"amount": 61000, "due_date": "2099-01-10", "obligation_id": 1}),
        ("update_bill", {"id": 1, "status": "paid"}),
        ("list_bills", {"status": "paid"}),
    )
    assert payload(asset)["id"] == "casa-boni"
    assert payload(ob)["asset_id"] == "casa-boni"
    assert payload(bill)["period"] == "2099-01"
    assert payload(paid)["paid_at"] is not None
    assert summary.structured_content["result"][0]["amount"] == 61000


def test_service_errors_reach_the_model():
    (result,) = call(("add_bill", {"amount": 10, "due_date": "2026-10-01", "asset_id": "x"}))
    assert result.is_error
    assert "category is required" in result.content[0].text


def test_clear_unsets_a_field():
    _, cleared, bad = call(
        ("add_obligation", {"name": "Gas", "category": "utilities", "expected_amount": 5}),
        ("update_obligation", {"id": 1, "clear": ["expected_amount"]}),
        ("update_obligation", {"id": 1, "clear": ["name"]}),
    )
    assert payload(cleared)["expected_amount"] is None
    assert bad.is_error and "clearable fields" in bad.content[0].text


def test_month_summary_totals(monkeypatch):
    monkeypatch.setenv("TZ", "America/Argentina/Buenos_Aires")
    (_, _, _, summary) = call(
        ("add_bill", {"amount": 100, "due_date": "2026-01-05", "category": "tax"}),
        ("add_bill", {"amount": 50.5, "due_date": "2026-01-06", "category": "other"}),
        ("update_bill", {"id": 2, "status": "paid"}),
        ("month_summary", {}),
    )
    s = payload(summary)
    # Both are earlier months; only the unpaid one is still listed.
    assert [b["id"] for b in s["bills"]] == [1]
    # Where it is on the page, for lo9i's Home to link to.
    assert s["bills"][0]["page_path"] == "bills/1"
    assert (s["total"], s["paid"], s["pending"]) == ({"ARS": 100}, {"ARS": 0}, {"ARS": 100})
    assert s["by_category"] == {"tax": {"ARS": 100}}


def test_only_read_tools_are_read_only():
    async def run():
        async with Client(mcp) as client:
            return (await client.list_tools()).tools

    read_only = {t.name for t in asyncio.run(run()) if t.annotations and t.annotations.read_only_hint}
    assert read_only == {
        "month_summary",
        "list_assets",
        "list_asset_kinds",
        "list_categories",
        "list_obligations",
        "list_bills",
        "get_bill",
        "today",
        "badge",
    }


def test_asset_kinds():
    added, asset, refused, renamed, assets, bad = call(
        ("add_asset_kind", {"name": "Bank", "icon": "piggy-bank"}),
        ("add_asset", {"name": "ICBC", "kind": "bank"}),
        ("remove_asset_kind", {"name": "bank"}),
        ("rename_asset_kind", {"name": "bank", "new_name": "banks"}),
        ("list_assets", {}),
        ("add_asset", {"name": "Boat", "kind": "boat"}),
    )
    assert payload(added) == {"name": "bank", "icon": "piggy-bank"} and payload(asset)["kind"] == "bank"
    assert refused.is_error and "used by 1 asset" in refused.content[0].text
    assert payload(renamed) == {"name": "banks", "icon": "piggy-bank"} and payload(assets)["kind"] == "banks"
    assert bad.is_error and "'banks', 'car', 'house', 'other'" in bad.content[0].text


def test_the_currency_is_the_one_of_the_users_country(monkeypatch):
    monkeypatch.setenv("TZ", "America/Argentina/Buenos_Aires")
    (summary,) = call(("month_summary", {}))
    assert {k: payload(summary)[k] for k in ("currency", "locale")} == {"currency": "ARS", "locale": "es_AR"}


def test_the_currency_is_chosen_once_and_reported():
    before, chosen, bad, after = call(
        ("month_summary", {}),
        ("set_currency", {"currency_code": "eur", "locale": "de_DE"}),
        ("set_currency", {"currency_code": "pesos"}),
        ("month_summary", {}),
    )
    assert payload(before)["currency"] is None and "set_currency" in payload(before)["note"]
    assert payload(chosen) == {"currency": "EUR", "locale": "de_DE", "example": "45.230,50\xa0€"}
    assert bad.is_error and "ISO 4217" in bad.content[0].text
    assert payload(after)["currency"] == "EUR"


def test_bills_in_two_currencies_are_added_apart(monkeypatch):
    monkeypatch.setenv("TZ", "America/Argentina/Buenos_Aires")
    pesos, dollars, ob, wrong, summary, listed, moved, after = call(
        ("add_bill", {"amount": 1200000, "due_date": "2026-01-05", "category": "card"}),
        ("add_bill", {"amount": 350, "due_date": "2026-01-05", "category": "card", "currency": "usd"}),
        ("add_obligation", {"name": "Visa USD", "category": "card", "currency": "USD"}),
        ("add_bill", {"amount": 10, "due_date": "2026-01-05", "obligation_id": 1, "currency": "ARS"}),
        ("month_summary", {}),
        ("list_bills", {}),
        ("update_bill", {"id": 1, "currency": "EUR"}),
        ("update_obligation", {"id": 1, "currency": "EUR"}),
    )
    assert (payload(pesos)["currency"], payload(dollars)["currency"], payload(ob)["currency"]) == ("ARS", "USD", "USD")
    assert wrong.is_error and "is in USD, not ARS" in wrong.content[0].text
    s = payload(summary)
    both = {"ARS": 1200000, "USD": 350}
    assert s["total"] == s["pending"] == s["by_category"]["card"] == s["by_asset"]["(none)"] == both
    assert s["currency"] == "ARS" and [b["currency"] for b in s["bills"]] == ["ARS", "USD"]
    assert [b["currency"] for b in listed.structured_content["result"]] == ["ARS", "USD"]
    assert payload(moved)["currency"] == payload(after)["currency"] == "EUR"

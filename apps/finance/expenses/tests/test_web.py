import re
import tempfile
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from expenses import currency, db, icons, service
from expenses.web.app import create_app, listen

HX = {"HX-Request": "true"}


@pytest.fixture
def path(tmp_path, monkeypatch):
    p = str(tmp_path / "web.db")
    monkeypatch.setenv("EXPENSES_DB", p)
    conn = db.connect(p)
    service.add_asset(conn, "Boni", "house")
    service.add_obligation(conn, "Luz", "utilities", asset_id="boni")
    currency.set(conn, "ARS", "es_AR")
    conn.close()
    return p


@pytest.fixture
def client(path):
    return TestClient(create_app())


def bills(path):
    conn = db.connect(path)
    try:
        return service.list_bills(conn)
    finally:
        conn.close()


def test_amounts_show_in_the_currency_and_its_locale(client):
    client.post("/bills", headers=HX, data={"amount": "1.160.000", "due_date": "2026-10-10", "category": "tax"})
    assert "$1.160.000,00" in client.get("/").text


def test_the_first_visit_uses_the_currency_of_the_users_country(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPENSES_DB", str(tmp_path / "new.db"))
    monkeypatch.setenv("TZ", "America/Argentina/Buenos_Aires")
    c = TestClient(create_app())
    c.post("/bills", headers=HX | {"Accept-Language": "en-US"}, data={"amount": "45.230,50", "due_date": "2026-10-10", "category": "tax"})
    assert "$45.230,50" in c.get("/").text
    assert '<option value="ARS" selected>' in c.get("/settings").text


def test_without_a_country_the_first_visit_uses_the_browsers_region(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPENSES_DB", str(tmp_path / "new.db"))
    c = TestClient(create_app())
    page = c.get("/settings", headers={"Accept-Language": "en-GB,en;q=0.8"}).text
    assert '<option value="GBP" selected>' in page and 'value="en_GB"' in page
    c.post("/bills", headers=HX, data={"amount": "45,230.50", "due_date": "2026-10-10", "category": "tax"})
    assert "£45,230.50" in c.get("/").text


def test_with_nothing_to_guess_from_the_first_visit_asks_for_the_currency(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPENSES_DB", str(tmp_path / "new.db"))
    c = TestClient(create_app())
    first = c.get("/", headers={"X-Forwarded-Prefix": "/expenses"}, follow_redirects=False)
    assert (first.status_code, first.headers["location"]) == (303, "/expenses/settings")
    assert c.post("/bills", headers=HX).headers["HX-Redirect"] == "/settings"
    # Picking a currency on the settings page lists its number formats, not a reload of the page.
    formats = c.get("/settings/formats", headers=HX, params={"currency": "gbp"})
    assert "HX-Redirect" not in formats.headers and 'value="en_GB"' in formats.text
    assert "Saved" in c.post("/settings", headers=HX, data={"currency": "gbp", "locale": "en_GB"}).text
    assert c.get("/", follow_redirects=False).status_code == 200


def test_amounts_are_read_the_way_the_locale_writes_them(client):
    r = client.post("/bills", headers=HX, data={"amount": "45230.50", "due_date": "2026-10-10", "category": "tax"})
    assert "write it like 45230,5" in r.text


def test_the_number_format_is_picked_from_the_currencys_formats(client):
    page = client.get("/settings").text
    assert '<select name="locale">' in page and 'hx-get="settings/formats"' in page
    swiss = client.get("/settings/formats", params={"currency": "chf"}).text
    assert 'value="de_CH"' in swiss and "German (Switzerland)" in swiss and "CHF" in swiss
    assert client.get("/settings/formats", params={"currency": "XYZ"}).status_code == 400
    assert "Saved" in client.post("/settings", headers=HX, data={"currency": "CHF", "locale": "fr_CH"}).text
    assert '<option value="fr_CH" selected>' in client.get("/settings").text


def test_a_wrong_currency_or_locale_is_refused(client):
    assert "an ISO 4217 currency code" in client.post("/settings", headers=HX, data={"currency": "XYZ", "locale": "es_AR"}).text
    assert "a locale, like es_AR" in client.post("/settings", headers=HX, data={"currency": "ARS", "locale": "nope_ZZ"}).text


def test_pages_link_under_the_prefix_the_daemon_gives(client):
    page = client.get("/assets", headers={"X-Forwarded-Prefix": "/expenses"}).text
    assert '<base href="/expenses/">' in page and 'href="static/app.css?v=' in page
    assert '<base href="/">' in client.get("/").text
    styles = client.get("/static/app.css", headers={"X-Forwarded-Prefix": "/expenses"})
    assert styles.status_code == 200 and "text/css" in styles.headers["content-type"]
    # Anything that isn't plain path segments is ignored.
    assert '<base href="/">' in client.get("/", headers={"X-Forwarded-Prefix": '/x"><script>'}).text


def test_every_page_renders(client):
    for url in ("/", "/?f_scope=all&f_status=paid", "/assets", "/reports", "/settings"):
        r = client.get(url)
        assert r.status_code == 200, url
        assert "<nav" in r.text
    # htmx gets only the section.
    assert "<nav>" not in client.get("/assets", headers=HX).text


def test_add_and_pay_a_bill(client, path):
    r = client.post(
        "/bills", headers=HX, data={"obligation_id": "1", "amount": "45.230,50", "due_date": "2026-10-10"}
    )
    assert r.status_code == 200 and 'id="month"' in r.text
    (b,) = bills(path)
    assert (b.amount, b.asset_id, b.category) == (45230.5, "boni", "utilities")

    client.post(f"/bills/{b.id}/status", headers=HX, data={"status": "paid", "f_scope": "all"})
    assert bills(path)[0].status == "paid"


def test_failed_form_keeps_its_values(client):
    r = client.post("/bills", headers=HX, data={"amount": "12", "due_date": "2026-10-10", "notes": "kept"})
    assert r.headers["HX-Retarget"] == "#add-bill"
    assert "category is required" in r.text
    assert 'value="kept"' in r.text


def test_edit_a_bill(client, path):
    client.post("/bills", headers=HX, data={"amount": "10", "due_date": "2026-10-10", "category": "tax"})
    (b,) = bills(path)
    assert 'id="bill-1"' in client.get(f"/bills/{b.id}/edit", headers=HX).text
    client.post(
        f"/bills/{b.id}",
        headers=HX,
        data={"amount": "20", "due_date": "2026-10-11", "category": "other", "status": "paid"},
    )
    (b,) = bills(path)
    assert (b.amount, b.due_date, b.category, b.status) == (20, "2026-10-11", "other", "paid")


def test_assets_and_obligations(client, path):
    client.post("/assets", headers=HX, data={"name": "HR-V", "kind": "car", "metadata": "plate: AB123CD"})
    r = client.post(
        "/obligations",
        headers=HX,
        data={"asset_id": "hr-v", "name": "Patente", "category": "tax", "due_day": "15",
              "every_months": "2", "anchor_month": "1"},
    )
    assert "Patente" in r.text and "every 2 months from Jan" in r.text

    r = client.post(
        "/obligations", headers=HX, data={"asset_id": "none", "name": "IVA", "category": "tax", "every_months": "1"}
    )
    assert "IVA" in r.text
    conn = db.connect(path)
    assert service.get_asset(conn, "hr-v").metadata == {"plate": "AB123CD"}
    iva = next(o for o in service.list_obligations(conn) if o.name == "IVA")
    assert iva.asset_id is None


def test_obligation_error_stays_in_its_form(client):
    r = client.post(
        "/obligations", headers=HX, data={"asset_id": "boni", "name": "Gas", "category": "x", "every_months": "2"}
    )
    assert r.headers["HX-Retarget"] == "#add-ob-boni"
    assert "anchor_month" in r.text


def test_delete_conflicts_show_a_banner(client):
    client.post("/bills", headers=HX, data={"obligation_id": "1", "amount": "1", "due_date": "2026-10-10"})
    r = client.post("/assets/boni/delete", headers=HX)
    assert 'class="banner"' in r.text and "bill(s)" in r.text


def only_card(html):
    """The id of the one card an action on the settings page draws again, which it swaps by that id."""
    ids = re.findall(r'<lo9i-card [^>]*\bid="([\w-]+)"', html)
    assert len(ids) == html.count("<lo9i-card ") == 1 and "<lo9i-cards" not in html
    assert set(re.findall(r'hx-target="(#[\w-]+)"', html)) == {f"#{ids[0]}"}
    return ids[0]


def test_the_lists_are_cards_of_the_settings_page(client, tmp_path, monkeypatch):
    page = client.get("/settings").text
    assert re.findall(r'<lo9i-card [^>]*name="([\w-]+)"', page) == ["currency", "categories", "asset-types"]
    assert 'href="categories"' not in page and client.get("/categories").status_code == 405
    assert "asset-kinds" not in client.get("/assets").text
    # Saving the currency keeps them.
    assert 'id="categories"' in client.post("/settings", headers=HX, data={"currency": "ARS", "locale": "es_AR"}).text
    # Only the currency until there's one.
    monkeypatch.setenv("EXPENSES_DB", str(tmp_path / "new.db"))
    assert 'id="categories"' not in client.get("/settings").text


def test_asset_types(client):
    html = client.post("/asset-kinds", headers=HX, data={"name": "Bank"}).text
    assert only_card(html) == "asset-types" and '<div class="title">bank</div>' in html
    assert client.get("/assets").text.count('<option value="bank" >') == 1  # The add form's.
    assert '<option value="bank" >' in client.get("/assets/boni/edit", headers=HX).text
    assert 'value="house"' in client.get("/asset-kinds/edit?name=house", headers=HX).text

    r = client.post("/asset-kinds/rename", headers=HX, data={"name": "house", "new_name": "bank"})
    assert r.headers["HX-Retarget"] == "this" and "already exists" in r.text and 'value="bank"' in r.text
    html = client.post("/asset-kinds/rename", headers=HX, data={"name": "house", "new_name": "home"}).text
    assert only_card(html) == "asset-types" and '<div class="title">home</div>' in html
    assert 'title="home" aria-label="home"' in client.get("/assets").text

    assert "used by 1 asset" in client.post("/asset-kinds/delete", headers=HX, data={"name": "home"}).text
    html = client.post("/asset-kinds/delete", headers=HX, data={"name": "bank"}).text
    assert 'class="error"' not in html and '<div class="title">bank</div>' not in html
    assert only_card(client.get("/asset-kinds", headers=HX).text) == "asset-types"


def test_an_assets_type_shows_as_its_icon_on_every_page(client):
    client.post("/asset-kinds/rename", headers=HX, data={"name": "house", "new_name": "house", "icon": "building"})
    client.post("/bills", headers=HX, data={"amount": "5", "due_date": "2026-10-12", "category": "tax", "asset_id": "boni"})
    for url in ("/?f_scope=all&f_status=", "/assets", "/reports"):
        html = client.get(url).text
        shown = re.search(r'<span slot="icon"[^>]*title="house" aria-label="house">(.*?)</span>', html)
        assert shown and icons.ICONS["building"] in shown[1]
        assert '<span class="tag">house</span>' not in html
    assert 'value="building" aria-label="building" checked' in client.get("/asset-kinds/edit?name=house", headers=HX).text
    r = client.post("/asset-kinds", headers=HX, data={"name": "x", "icon": "nope"})
    assert "icon must be one of" in r.text
    assert client.get("/asset-kinds/edit?name=gone", headers=HX).status_code == 404


def test_categories(client):
    html = client.post("/categories", headers=HX, data={"name": "Gifts"}).text
    assert only_card(html) == "categories" and "gifts" in html
    client.post("/bills", headers=HX, data={"amount": "5", "due_date": "2026-10-10", "category": "gym"})
    refused = client.post("/categories/delete", headers=HX, data={"name": "gym"}).text
    assert only_card(refused) == "categories" and 'class="error"' in refused
    assert "gifts" not in client.post("/categories/delete", headers=HX, data={"name": "gifts"}).text


def test_a_bill_has_a_page_of_its_own_where_its_picked_out(client):
    client.post("/bills", headers=HX, data={"amount": "50", "due_date": "2026-01-10", "category": "tax"})
    client.post("/bills", headers=HX, data={"amount": "7", "due_date": "2026-01-11", "category": "tax"})
    client.post("/bills/2/status", headers=HX, data={"status": "paid"})
    # Unpaid: on the default month page.
    html = client.get("/bills/1").text
    assert 'class="row bill pending due-' in html and "focused\" id=\"bill-1\"" in html
    assert 'id="bill-2"' not in html
    # Paid in an earlier month, which the defaults leave out: every bill, so it's there.
    html = client.get("/bills/2").text
    assert 'focused" id="bill-2"' in html and 'id="bill-1"' in html
    assert client.get("/bills/99").status_code == 404


def test_missing_bill_is_a_plain_error(client):
    r = client.post("/bills/99/delete", headers=HX)
    assert (r.status_code, r.text) == (404, "bill 99 not found")


def test_landing_page_shows_unpaid_by_default(client):
    month = date.today().strftime("%Y-%m")
    client.post("/bills", headers=HX, data={"amount": "50", "due_date": f"{month}-10", "category": "tax"})
    client.post("/bills", headers=HX, data={"amount": "7", "due_date": f"{month}-11", "category": "tax"})
    client.post("/bills/2/status", headers=HX, data={"status": "paid"})

    html = client.get("/").text
    assert '<option value="pending" selected>' in html
    assert 'id="bill-1"' in html and 'id="bill-2"' not in html
    # "Any status" is an explicit empty value and shows both.
    html = client.get("/?f_status=").text
    assert 'id="bill-1"' in html and 'id="bill-2"' in html

def test_static_links_change_with_content(client):
    html = client.get("/").text
    assert '"static/app.css?v=' in html and '"static/htmx.min.js?v=' in html


def test_bills_are_listed_in_their_assets_cards(client):
    client.post("/assets", headers=HX, data={"name": "HR-V", "kind": "car"})
    client.post("/bills", headers=HX, data={"obligation_id": "1", "amount": "100", "due_date": "2026-10-10"})
    client.post("/bills", headers=HX, data={"amount": "30", "due_date": "2026-10-11", "category": "tax"})
    client.post("/bills", headers=HX, data={"amount": "5", "due_date": "2026-10-12", "category": "tax", "asset_id": "boni"})

    html = client.get("/?f_scope=all&f_status=").text
    boni, general = html.split('id="card-2026-10-boni"')[1].split('id="card-2026-10-none"')
    assert 'id="bill-1"' in boni and 'id="bill-3"' in boni and "$105,00" in boni
    assert 'id="bill-2"' in general and "General" in general and "$30,00" in general
    assert "card-2026-10-hr-v" not in html  # No bills that month: no card.

    # One asset picked: only its card.
    html = client.get("/?f_scope=all&f_status=&f_asset=boni").text
    assert 'id="card-2026-10-boni"' in html and 'id="card-2026-10-none"' not in html


def test_months_this_one_first_then_ahead_then_earlier(client):
    today = date.today().replace(day=15)
    prev = (today - timedelta(days=31)).isoformat()
    nxt = (today + timedelta(days=31)).isoformat()
    for due in (prev, nxt, today.isoformat()):
        client.post("/bills", headers=HX, data={"amount": "5", "due_date": due, "category": "tax"})
    html = client.get("/?f_scope=all&f_status=").text
    now, ahead, earlier = (html.index(f'id="month-{d[:7]}"') for d in (today.isoformat(), nxt, prev))
    assert now < ahead < earlier


def test_no_asset_card_shows_only_when_needed(client):
    assert '-none"' not in client.get("/").text


def test_pressing_bills_and_this_month_stand_out(client):
    today = date.today()
    for offset in (-3, 0, 1, 5, 30):
        due = (today + timedelta(days=offset)).isoformat()
        client.post("/bills", headers=HX, data={"amount": "5", "due_date": due, "category": "tax"})
    client.post("/bills", headers=HX, data={"amount": "5", "due_date": today.isoformat(), "category": "tax"})
    client.post("/bills/6/status", headers=HX, data={"status": "paid"})

    html = client.get("/?f_scope=all&f_status=").text
    assert "3 days overdue" in html and "Due today" in html and "Due tomorrow" in html and "Due in 5 days" in html
    assert 'class="row bill pending due-overdue" id="bill-1"' in html
    assert 'class="row bill pending" id="bill-5"' in html  # A month away.
    assert 'class="row bill paid" id="bill-6"' in html  # Paid: nothing pressing.
    assert html.count('month-section now') == 1 and "· this month" in html



def test_marking_paid_keeps_the_pending_filter(client):
    for day in ("10", "11"):
        client.post("/bills", headers=HX, data={"amount": "5", "due_date": f"2026-10-{day}", "category": "tax"})
    # What the Mark paid button sends: the new status plus the filter form.
    html = client.post(
        "/bills/1/status", headers=HX, data={"status": "paid", "f_status": "pending", "f_scope": "month"}
    ).text
    assert '<option value="pending" selected>' in html
    assert 'id="bill-1"' not in html and 'id="bill-2"' in html


def test_editing_keeps_the_category_filter(client):
    client.post("/bills", headers=HX, data={"amount": "5", "due_date": "2026-10-10", "category": "tax"})
    html = client.post(
        "/bills/1",
        headers=HX,
        data={"amount": "6", "due_date": "2026-10-10", "category": "tax", "status": "pending",
              "f_category": "", "f_status": ""},
    ).text
    assert '<option value="">All categories</option>' in html
    assert '<option value="tax" selected>' not in html


def test_the_socket_is_only_for_this_user():
    # Under /tmp: macOS limits socket paths to 104 characters, and pytest's tmp_path is longer.
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        path = Path(folder) / "web.sock"
        path.write_text("left over")
        sock = listen(str(path))
        try:
            assert path.is_socket() and path.stat().st_mode & 0o777 == 0o600
        finally:
            sock.close()


def test_reports_page(client):
    today = date.today().replace(day=15)
    before = today.replace(day=1) - timedelta(days=1)
    client.post("/bills", headers=HX, data={"obligation_id": "1", "amount": "1000", "due_date": before.isoformat()})
    client.post("/bills", headers=HX, data={"obligation_id": "1", "amount": "1250", "due_date": today.isoformat()})
    client.post("/bills", headers=HX, data={"amount": "250", "due_date": today.isoformat(), "category": "tax"})

    html = client.get("/reports").text
    assert '<a href="reports" class="active">Reports</a>' in html
    assert '<a href="reports" class="">Reports</a>' in client.get("/assets").text
    ids = re.findall(r'<div class="zone" id="spent-([\d-]+)"', html)
    assert len(ids) == 12 and ids == sorted(ids) and ids[-1] == f"{today:%Y-%m}"

    def spent(day):
        return html.split(f'id="spent-{day:%Y-%m}"')[1].split('class="zone"')[0]

    for text in (f"{today:%b %Y}", "$1.500,00", "+$500,00 (+50,0%) vs previous"):
        assert text in spent(today)
    # Nothing spent the month before that one: no percentage.
    assert "+$1.000,00 (—) vs previous" in spent(before)
    # The tips are the page's own, not the browser's, which come late.
    assert "<title>" not in html.split("<main")[1]
    assert html.count('class="dot"') == 12 and html.count('class="line"') == 11 and 'id="monthly"' not in html
    boni, general = html.split('id="report-boni"')[1].split('id="report-none"')
    assert "$2.250,00" in boni and "<details" in boni and "Luz" in boni
    assert 'class="plot"' not in boni + general
    assert "General" in general and "$250,00" in general and "One-off bills" in general


def test_reports_compare_the_assets_in_one_chart(client, path):
    conn = db.connect(path)
    service.add_asset(conn, "Auto", "car")
    conn.close()
    today = date.today().replace(day=15)
    for asset, amount in (("boni", "1250"), ("auto", "500"), ("", "250")):
        client.post("/bills", headers=HX, data={"asset_id": asset, "amount": amount, "due_date": today.isoformat(), "category": "tax"})

    html = client.get("/reports").text
    chart = html.split('id="by-asset"')[1].split("</lo9i-card>")[0]
    # A color each, General's its own, the same in the legend and the bars.
    colors = re.findall(r'<li><span class="swatch ([\w-]+)"></span>([^<]+)</li>', chart)
    assert colors == [("series-1", "Auto"), ("series-2", "Boni"), ("series-none", "General")]
    assert re.findall(r'<rect class="column ([\w-]+)"', chart) == [color for color, _ in colors]
    # A tip per asset and month, the latest month's last.
    tips = [re.sub(r"<[^>]+>|\s+", " ", t).split() for t in chart.split('class="tip"')[1:]]
    assert len(tips) == 3 * 12
    month = f"{today:%b %Y}"
    for tip, text in zip(tips[-3:], (f"Auto · {month} $500,00", f"Boni · {month} $1.250,00", f"General · {month} $250,00"), strict=True):
        assert text in " ".join(tip)
    assert "<title>" not in chart and "<script" not in chart


def test_reports_tell_more_assets_than_colors_apart(client, path):
    conn = db.connect(path)
    for i in range(9):
        service.add_asset(conn, f"Car {i}", "car")
    conn.close()
    legend = client.get("/reports").text.split('class="legend"')[1].split("</ul>")[0]
    colors = re.findall(r'class="swatch ([^"]+)"', legend)
    assert len(colors) == len(set(colors)) == 11


def test_reports_page_without_bills(client):
    html = client.get("/reports").text
    assert html.count('id="spent-') == 12 and html.count("$0,00 (—) vs") == 12
    assert 'class="column' not in html and "nan" not in html


def test_every_card_is_its_grids_own_with_a_title(client):
    client.post("/bills", headers=HX, data={"amount": "5", "due_date": "2026-10-10", "category": "tax"})
    client.post("/bills", headers=HX, data={"obligation_id": "1", "amount": "9", "due_date": "2026-10-11"})

    def cards(path: str) -> tuple[list[str], list[str]]:
        html = client.get(path).text
        assert '<script src="/_lo9i/card.js" defer>' in html and "static/focused.js?v=" in html
        grids = re.findall(r'<lo9i-cards [^>]*key="(\w+)">\s*<lo9i-card ', html)
        found = re.findall(r'<lo9i-card [^>]*name="([\w-]+)"[^>]*heading="[^"]+"', html)
        assert len(found) == html.count("<lo9i-card ") == html.count("</lo9i-card>")
        return grids, found

    grids, found = cards("/?f_scope=all&f_status=")
    # The months share a layout, an asset's card with the same id in each.
    assert grids and set(grids) == {"bills"}
    assert {"boni", "none"} <= set(found)
    grids, found = cards("/assets")
    assert grids == ["assets"] and "boni" in found
    grids, found = cards("/reports")
    assert grids == ["reports"] and found[:2] == ["monthly", "by-asset"]


def test_a_bill_in_dollars_is_added_apart_from_the_pesos(client, path):
    page = client.get("/").text
    form = page.split('id="add-bill"')[1].split("</form>")[0]
    # The two usual ones first, pesos picked.
    options = re.findall(r'<option value="([A-Z]{3})" (selected)?', form.split('name="currency"')[1])
    assert options[:2] == [("ARS", "selected"), ("USD", "")] and sum(1 for _, s in options if s) == 1

    client.post("/bills", headers=HX, data={"amount": "1.200.000", "due_date": "2026-10-10", "category": "card", "currency": "ARS"})
    html = client.post("/bills", headers=HX, data={"amount": "350", "due_date": "2026-10-10", "category": "card", "currency": "USD"}).text
    assert [b.currency for b in bills(path)] == ["ARS", "USD"]
    both = "$1.200.000,00 · US$350,00"
    # In the totals (all and pending), the month's and the card's.
    assert html.count(both) == 4
    assert "US$350,00" in html.split('id="bill-2"')[1]

    edit = client.get("/bills/2/edit", headers=HX).text
    assert '<option value="USD" selected>' in edit and '<option value="ARS" selected>' not in edit.split('name="currency"')[1]
    client.post("/bills/1/status", headers=HX, data={"status": "paid"})
    html = client.get("/?f_scope=all&f_status=").text
    assert '<dd class="ok">$1.200.000,00</dd>' in html and '<dd class="warn">US$350,00</dd>' in html


def test_an_obligation_in_dollars(client, path):
    html = client.post(
        "/obligations",
        headers=HX,
        data={"asset_id": "none", "name": "Visa USD", "category": "card", "expected_amount": "350", "currency": "USD"},
    ).text
    assert "fixed US$350,00" in html
    assert 'data-currency="USD"' in client.get("/").text  # Picking it on a bill picks its currency.
    assert '<option value="USD" selected>' in client.get("/obligations/2/edit", headers=HX).text
    r = client.post("/bills", headers=HX, data={"obligation_id": "2", "amount": "9", "due_date": "2026-10-10", "currency": "ARS"})
    assert r.headers["HX-Retarget"] == "#add-bill" and "is in USD, not ARS" in r.text
    client.post("/obligations/2", headers=HX, data={"name": "Visa USD", "category": "card", "currency": "EUR"})
    conn = db.connect(path)
    assert service.get_obligation(conn, 2).currency == "EUR"
    conn.close()


def test_reports_have_charts_per_currency(client):
    assert "Monthly spending (" not in client.get("/reports").text  # One currency: nothing to tell apart.
    today = date.today().replace(day=15).isoformat()
    for code, amount in (("ARS", "1000"), ("USD", "350")):
        client.post("/bills", headers=HX, data={"amount": amount, "due_date": today, "category": "card", "currency": code})
    html = client.get("/reports").text
    names = re.findall(r'<lo9i-card class="chart-card"[^>]*name="([\w-]+)"', html)
    assert names == ["monthly", "by-asset", "monthly-USD", "by-asset-USD"]
    ids = re.findall(r' id="([^"]+)"', html)
    assert len(ids) == len(set(ids))
    pesos, dollars = html.split('name="monthly"')[1].split('id="report-')[0].split('name="monthly-USD"')
    assert "$1.000,00" in pesos and "US$" not in pesos
    assert "US$350,00" in dollars and "1.000,00" not in dollars
    general = html.split('id="report-none"')[1]
    assert general.count("$1.000,00 · US$350,00") == 3  # The card's, its one-off bills', and their month's.


def test_a_card_of_unpaid_bills_with_no_amount_yet_isnt_paid(client):
    client.post("/bills", headers=HX, data={"amount": "0", "due_date": "2026-10-10", "category": "tax"})
    card = client.get("/").text.split('class="card-total"')[1].split("</div>")[0]
    assert "paid" not in card and "pending" not in card

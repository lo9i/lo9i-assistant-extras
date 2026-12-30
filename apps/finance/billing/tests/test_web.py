import json
import os
import stat
import tempfile
from pathlib import Path

import pytest
from conftest import CUSTOMER_CUIT, make_certificate, set_up
from fastapi.testclient import TestClient

from billing import db, service
from billing.web import app as web
from billing.web.app import create_app, last_month, listen

HX = {"HX-Request": "true"}


@pytest.fixture
def path(tmp_path, monkeypatch, fake, certificate):
    p = str(tmp_path / "billing.db")
    monkeypatch.setenv("BILLING_DB", p)
    monkeypatch.setenv("BILLING_INVOICES", str(tmp_path / "invoices"))
    monkeypatch.setattr(web, "SEND", fake)
    conn = db.connect(p)
    set_up(conn, certificate)
    conn.close()
    return p


@pytest.fixture
def client(path):
    return TestClient(create_app())


def invoices(path):
    conn = db.connect(path)
    try:
        return service.list_invoices(conn)
    finally:
        conn.close()


HALF = {"customer": "acme", "period_from": "2026-10-01", "period_to": "2026-10-15", "month": "2026-10"}


def test_the_month_shows_each_half_to_issue(client, fake):
    page = client.get("/?month=2026-10").text
    assert "Acme S.A." in page and page.count("$ 4.537.500,00") >= 2
    assert "01/10/2026 to 15/10/2026" in page and "16/10/2026 to 31/10/2026" in page
    # The first half to issue is picked, its amounts in the panel to the right.
    assert "<dt>Net</dt><dd>$ 3.750.000,00</dd>" in page and "<dt>IVA 21%</dt><dd>$ 787.500,00</dd>" in page
    assert "$ 9.075.000,00" in page  # to issue
    assert "Homologación" in page and "no fiscal value" in page
    assert 'hx-confirm="Issue a Factura A to Acme S.A. for 01/10/2026 to 15/10/2026, $ 4.537.500,00' in page
    assert fake.calls == []


def test_last_month_by_default(client):
    assert service.today().replace(day=1).strftime("%Y-%m") > last_month(service.today())
    assert f'value="{last_month(service.today())}"' in client.get("/").text


def test_issuing_a_half_from_the_page(client, path, fake):
    page = client.post("/invoices", headers=HX, data=HALF).text
    assert "Issued Factura A 00002-00000001 to Acme S.A., CAE 76000000000001." in page
    assert 'href="invoices/1/pdf"' in page
    again = client.post("/invoices", headers=HX, data=HALF).text
    assert "Already issued as Factura A 00002-00000001" in again
    assert fake.calls.count("FECAESolicitar") == 1
    pdf = client.get("/invoices/1/pdf")
    assert pdf.headers["content-type"] == "application/pdf" and pdf.content.startswith(b"%PDF-")
    assert pdf.headers["content-disposition"].startswith("inline;")
    assert "HOMOLOGACION-FA-00002-00000001.pdf" in pdf.headers["content-disposition"]
    saved = client.get("/invoices/1/pdf", params={"download": 1})
    assert saved.headers["content-disposition"].startswith("attachment;") and saved.content == pdf.content
    assert 'href="invoices/1/pdf?download=1" download' in client.get("/invoices/1").text


def test_a_rejection_shows_why_and_offers_to_try_again(client, fake):
    fake.reject = (10013, "Para comprobantes clase A el receptor debe ser CUIT")
    page = client.post("/invoices", headers=HX, data=HALF).text
    assert "ARCA rejected invoice 1, nothing was issued" in page
    assert "10013: Para comprobantes clase A" in page and "Issue again" in page
    assert "Other invoices" not in page  # it's in its customer's card, once


def test_an_invoice_opens_at_its_month(client):
    client.post("/invoices", headers=HX, data=HALF)
    page = client.get("/invoices/1").text
    assert 'class="selected" id="invoice-1"' in page and 'value="2026-10"' in page
    assert "<dt>Factura A</dt><dd>00002-00000001</dd>" in page
    assert client.get("/invoices/9").status_code == 404
    assert client.get("/invoices/9/pdf").status_code == 404


def test_without_setup_nothing_can_be_issued(tmp_path, monkeypatch):
    monkeypatch.setenv("BILLING_DB", str(tmp_path / "new.db"))
    conn = db.connect()
    service.add_customer(conn, "Acme", CUSTOMER_CUIT, monthly_net=100)
    conn.close()
    page = TestClient(create_app()).get("/?month=2026-10").text
    assert "Set up billing" in page and 'href="settings">Open Settings' in page
    assert '<li class="done">' in page  # the customer step: Acme has a monthly amount
    assert "disabled" in page and "IVA condition" not in page.split("<script>")[0]


def test_a_new_install_shows_the_steps_and_no_zeros(tmp_path, monkeypatch):
    monkeypatch.setenv("BILLING_DB", str(tmp_path / "new.db"))
    page = TestClient(create_app()).get("/").text
    assert page.count('<span class="step-mark">') == 3 and "done" not in page
    assert "$ 0,00" not in page and "isn't set up" not in page


# --- Customers ---


def test_adding_a_customer_with_an_argentine_amount(client, path):
    client.post(
        "/customers",
        headers=HX,
        data={
            "name": "Globex SRL",
            "cuit": "30-70000000-8",
            "iva_condition": "monotributo",
            "monthly_net": "1.234.567,89",
        },
    )
    page = client.get("/customers", params={"c": "globex-srl"}).text
    assert "Globex SRL" in page and "Responsable Monotributo" in page and "$ 1.234.567,89" in page


def test_a_wrong_customer_keeps_what_was_typed(client):
    resp = client.post("/customers", headers=HX, data={"name": "Bad", "cuit": "20-12345678-7"})
    form = resp.text.split('id="customer-form"')[1]  # the new customer's form, still to the right
    assert "verification digit" in form and 'value="Bad"' in form


def test_a_raise_from_a_later_month(client):
    client.post("/customers/acme/prices", headers=HX, data={"monthly_net": "8.000.000", "effective_from": "2099-01"})
    page = client.get("/customers").text
    assert "$ 8.000.000,00" in page and "From January 2099" in page and "From the start" in page
    # Today's amount is the one marked now.
    assert page.index('$ 7.500.000,00</strong> <span class="pill pill--ok">now</span>') > 0
    client.post("/customers/acme/prices/delete", headers=HX, data={"effective_from": "2099-01-01"})
    assert "$ 8.000.000,00" not in client.get("/customers").text


def test_editing_a_customer(client):
    assert 'value="Acme S.A."' in client.get("/customers/acme/edit").text
    client.post(
        "/customers/acme",
        headers=HX,
        data={"name": "Acme SA", "cuit": CUSTOMER_CUIT, "iva_condition": "responsable_inscripto", "description": "Dev"},
    )
    assert "Acme SA" in client.get("/customers").text


# --- Settings ---


def test_settings_show_the_certificate(client):
    page = client.get("/settings").text
    # Each environment's certificate is marked, for the page to show only the one picked.
    assert 'data-env="homologacion"' in page and 'data-env="produccion"' in page
    assert 'value="20123456786"' in page and "For CUIT 20123456786." in page and "Valid until 31/12/2027" in page


def test_a_key_of_another_certificate_saves_nothing(client, tmp_path):
    _, other = make_certificate(tmp_path, "other")
    page = client.post(
        "/settings/arca", headers=HX, data={"environment": "produccion", "key_homologacion": str(other)}
    ).text
    assert "isn&#39;t the certificate&#39;s" in page
    assert service.issuer(db.connect())["environment"] == "homologacion"


def test_produccion_gets_its_certificate_without_switching(client, tmp_path):
    cert, key = make_certificate(tmp_path, "prod")
    page = client.post(
        "/settings/arca", headers=HX, data={"certificate_produccion": str(cert), "key_produccion": str(key)}
    ).text
    assert "Saved." in page
    shown = service.issuer(db.connect())
    assert shown["environment"] == "homologacion" and shown["certificates"]["produccion"]["certificate_path"] == str(
        cert
    )


def test_a_certificate_and_key_picked_with_browse_are_kept_only_for_the_user(client, tmp_path, path):
    cert, key = make_certificate(tmp_path, "picked")
    assert "Browse…" in client.get("/settings").text
    files = {
        "certificate_file_produccion": ("arca.crt", cert.read_bytes()),
        "key_file_produccion": ("arca.key", key.read_bytes()),
    }
    # The fields hold the files' names, as the page fills them; the files win.
    data = {"certificate_produccion": "arca.crt", "key_produccion": "arca.key"}
    page = client.post("/settings/arca", headers=HX, data=data, files=files).text
    assert "Saved." in page
    kept = service.issuer(db.connect())["certificates"]["produccion"]
    folder = Path(path).parent / "certificates"
    assert Path(kept["certificate_path"]).parent == folder and kept["subject"]
    assert Path(kept["key_path"]).read_bytes() == key.read_bytes()
    assert stat.S_IMODE(os.stat(folder).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(kept["key_path"]).st_mode) == 0o600
    assert f'value="{kept["key_path"]}"' in page


def test_a_picked_key_of_another_certificate_saves_nothing_and_isnt_kept(client, tmp_path, path):
    _, other = make_certificate(tmp_path, "other")
    files = {"key_file_homologacion": ("other.key", other.read_bytes())}
    page = client.post("/settings/arca", headers=HX, data={"key_homologacion": "other.key"}, files=files).text
    assert "isn&#39;t the certificate&#39;s" in page and 'value="other.key"' not in page
    assert list((Path(path).parent / "certificates").iterdir()) == []
    # Replacing a kept one removes it.
    cert, key = make_certificate(tmp_path, "first")
    first = {
        "certificate_file_produccion": ("a.crt", cert.read_bytes()),
        "key_file_produccion": ("a.key", key.read_bytes()),
    }
    client.post("/settings/arca", headers=HX, files=first)
    cert, key = make_certificate(tmp_path, "second")
    second = {
        "certificate_file_produccion": ("b.crt", cert.read_bytes()),
        "key_file_produccion": ("b.key", key.read_bytes()),
    }
    client.post("/settings/arca", headers=HX, files=second)
    kept = sorted(p.read_bytes() for p in (Path(path).parent / "certificates").iterdir())
    assert kept == sorted([cert.read_bytes(), key.read_bytes()])


def test_the_certificate_request_is_shown_to_copy_and_downloaded(client):
    assert "Create certificate request (CSR)" in client.get("/settings").text
    shown = client.get("/settings/request/homologacion", headers=HX).text
    assert "BEGIN CERTIFICATE REQUEST" in shown and "In WSASS" in shown
    assert 'href="settings/request/homologacion/file"' in shown
    file = client.get("/settings/request/homologacion/file")
    assert file.headers["content-disposition"] == 'attachment; filename="arca-homologacion.csr"'
    assert file.text.startswith("-----BEGIN CERTIFICATE REQUEST-----")
    assert "needs key_path" in client.get("/settings/request/produccion", headers=HX).text


def test_check_with_arca(client, fake):
    fake.last[(2, 1)] = 7
    page = client.post("/settings/check", headers=HX).text
    assert "last Factura A is 7; the next is 8" in page
    assert "Enabled for web services: 2 (CAE - Ri Iva), 9 (CAE - Monotributo)." in page


# --- Serving ---


def test_links_follow_the_prefix_lo9i_serves_it_under(client):
    page = client.get("/", headers={"X-Forwarded-Prefix": "/billing"}).text
    assert '<base href="/billing/">' in page


def test_the_socket_is_only_the_users():
    with tempfile.TemporaryDirectory() as d:
        sock = listen(str(Path(d) / "web.sock"))
        try:
            assert stat.S_IMODE(os.stat(Path(d) / "web.sock").st_mode) == 0o600
        finally:
            sock.close()


def test_a_cuit_is_looked_up_for_the_form(client, fake):
    assert "data-lookup" in client.get("/customers").text
    found = client.get("/customers/lookup", params={"cuit": "20-11111111-2"}).json()
    assert found["name"] == "PEREZ JUAN" and found["iva_condition"] == "monotributo"
    assert found["message"] == "From ARCA: PEREZ JUAN, Responsable Monotributo."
    nobody = client.get("/customers/lookup", params={"cuit": "20333333334"}).json()
    assert nobody == {"found": False, "message": "ARCA's padrón has no one with this CUIT."}
    wrong = client.get("/customers/lookup", params={"cuit": "20-12345678-7"}).json()
    assert not wrong["found"] and "verification digit" in wrong["message"]
    unsure = client.get("/customers/lookup", params={"cuit": "30700000008"}).json()
    assert "doesn't say an IVA condition (La CUIT no registra impuestos activos): pick it." in unsure["message"]
    assert "Its CUIT isn't active." in unsure["message"]


def test_a_picked_iva_condition_isnt_replaced(client):
    # An edited customer's condition counts as picked, so a lookup leaves it.
    assert 'name="iva_condition" data-chosen' in client.get("/customers/acme/edit").text
    assert 'name="iva_condition" >' in client.get("/customers", params={"new": 1}).text.split('id="customer-form"')[1]


def test_the_cuit_comes_first_and_emails_and_text_are_saved(client):
    form = client.get("/customers", params={"new": 1}).text.split('id="customer-form"')[1]
    assert form.index('name="cuit"') < form.index('name="name"') < form.index('name="email"')
    assert "Adjunto la Factura A {numero}" in form  # the standard text, to edit
    client.post(
        "/customers",
        headers=HX,
        data={
            "cuit": "20-11111111-2",
            "name": "Juan Perez",
            "iva_condition": "monotributo",
            "email": "juan@perez.example, admin@perez.example",
            "email_text": "Hola {cliente}, va la {numero}.",
        },
    )
    page = client.get("/customers").text
    assert "juan@perez.example, admin@perez.example" in page
    edit = client.get("/customers/juan-perez/edit").text
    assert "Hola {cliente}, va la {numero}.</textarea>" in edit


def test_a_wrong_address_keeps_the_form(client):
    resp = client.post("/customers", headers=HX, data={"cuit": "20-11111111-2", "name": "Juan", "email": "juan@"})
    assert "isn&#39;t an email address" in resp.text.split('id="customer-form"')[1]


def told(resp):
    return json.loads(resp.headers["HX-Trigger"])["billing:told"]


def test_each_card_of_settings_has_its_own_save_off_until_it_changes(client):
    page = client.get("/settings").text
    assert page.count('<button class="primary" disabled>') == page.count("<form") == 2
    assert 'hx-post="settings/details"' in page and 'hx-post="settings/arca"' in page and "Not saved" not in page


def test_saving_a_card_of_settings_saves_and_draws_only_it(client):
    data = {"business_name": "Ana Pérez SRL", "environment": "produccion"}
    page = client.post("/settings/details", headers=HX, data=data).text
    assert 'id="details"' in page and 'id="arca"' not in page  # what's typed there stays
    assert 'id="check" hx-swap-oob="true"' in page
    # By the button, not above the form.
    assert page.index("Domicilio comercial") < page.index("Saved.") < page.index('<span class="idle">Save</span>')
    shown = service.issuer(db.connect())
    assert shown["business_name"] == "Ana Pérez SRL" and shown["environment"] == "homologacion"

    page = client.post("/settings/arca", headers=HX, data={"business_name": "No", "environment": "produccion"}).text
    assert 'id="arca"' in page and 'id="details"' not in page and "Saved." in page
    shown = service.issuer(db.connect())
    assert shown["business_name"] == "Ana Pérez SRL" and shown["environment"] == "produccion"


def test_a_card_of_settings_that_isnt_saved_says_why_and_can_be_sent_again(client):
    failed = client.post("/settings/details", headers=HX, data={"cuit": "20-12345678-7"}).text
    assert failed.index("Not saved: CUIT") > failed.index("Domicilio comercial")
    assert 'value="20-12345678-7"' in failed and "data-failed" in failed and "disabled>" not in failed


def test_customer_changes_say_what_they_did(client):
    added = client.post("/customers", headers=HX, data={"cuit": "20-11111111-2", "name": "Juan Perez"})
    assert told(added) == {"message": "Added Juan Perez.", "ok": True}
    saved = client.post("/customers/acme", headers=HX, data={"cuit": CUSTOMER_CUIT, "name": "Acme S.A."})
    assert told(saved)["message"] == "Saved Acme S.A."
    raised = client.post(
        "/customers/acme/prices", headers=HX, data={"monthly_net": "8.000.000", "effective_from": "2099-01"}
    )
    assert told(raised)["message"] == "Acme S.A.'s new monthly amount is saved."
    wrong = client.post("/customers", headers=HX, data={"cuit": "20-12345678-7", "name": "Bad"})
    assert told(wrong)["ok"] is False


def test_a_picked_row_shows_to_the_right(client):
    page = client.get("/", params={"month": "2026-10", "row": "acme:2026-10-16:2026-10-31"}).text
    detail = page.split('id="invoice-detail"')[1]
    assert "16/10/2026 to 31/10/2026" in detail and "Issue a Factura A to Acme S.A. for 16/10/2026" in detail
    assert page.count('class="selected"') == 1

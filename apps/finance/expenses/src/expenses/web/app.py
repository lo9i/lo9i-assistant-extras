"""Web UI over the service layer. lo9i starts it (see server.yaml) and shows
it in its web app:

    EXPENSES_DB=/path/expenses.db expenses-web --socket /path/web.sock

It listens only on a Unix socket that only lo9i's daemon reaches, so it has
no login: the daemon lets only the user's paired devices through. The daemon
serves it under a path (/expenses/) and says which in X-Forwarded-Prefix;
pages link relative to it (<base> in base.html).

Pages are server-rendered; htmx swaps a page's main section after each
action. A form that fails is re-rendered with its error and the values typed,
in place of the form (HX-Retarget), so nothing is lost.
"""

import argparse
import contextlib
import hashlib
import os
import re
import socket
import sqlite3
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import pass_context

from .. import currency, db, icons, recurring, reports, service
from ..models import Asset, Bill, Obligation
from ..errors import ExpensesError, ValidationError
from .charts import chart

HERE = Path(__file__).parent
# What the daemon may send as X-Forwarded-Prefix: path segments, like /expenses.
PREFIX = re.compile(r"^(/[A-Za-z0-9_-]+)*$")
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def asset_url(name: str) -> str:
    """A static file's URL with a hash of its content, so a browser fetches it
    again after a deploy changes it instead of using its cached copy."""
    digest = hashlib.sha256((HERE / "static" / name).read_bytes()).hexdigest()[:10]
    return f"static/{name}?v={digest}"


templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals["asset"] = asset_url
templates.env.globals["MONTHS"] = MONTHS
templates.env.globals["EVERY_MONTHS"] = service.EVERY_MONTHS
templates.env.globals["ICONS"] = icons.ICONS
templates.env.globals["DEFAULT_ICON"] = icons.DEFAULT


class NoCurrency(Exception):
    """No currency is chosen and none could be guessed: the settings page asks for it first."""


async def get_conn(request: Request) -> AsyncIterator[sqlite3.Connection]:
    """A connection per request, with this month's recurring bills in place and the currency in
    `request.state.currency`: the country's one the first time (see currency.ensure). When none
    can be guessed, only the settings page opens until the user picks one."""
    conn = db.connect()
    try:
        browser = currency.guess(request.headers.get("accept-language", ""))
        request.state.currency = currency.ensure(conn, browser)
        path = request.url.path.removeprefix(request.scope.get("root_path", ""))
        if request.state.currency is None and path not in ("/settings", "/settings/formats"):
            raise NoCurrency
        recurring.generate(conn, months=2)
        yield conn
    finally:
        conn.close()


Conn = Annotated[sqlite3.Connection, Depends(get_conn)]


# --- Form parsing ---


def _text(form: dict, key: str) -> str:
    return str(form.get(key) or "").strip()


def _opt(form: dict, key: str) -> str | None:
    return _text(form, key) or None


def _amount(form: dict, key: str, cur: currency.Currency) -> float | None:
    """Written the way the currency's locale writes numbers: 45.230,50 or 45230,5 in es_AR."""
    v = _text(form, key)
    if not v:
        return None
    try:
        return cur.parse(v)
    except ValueError as e:
        raise ValidationError(f'{key} must be a number, got "{v}": {e}') from None


def _int(form: dict, key: str) -> int | None:
    v = _text(form, key)
    if not v:
        return None
    try:
        return int(v)
    except ValueError:
        raise ValidationError(f'{key} must be a whole number, got "{v}"') from None


def _metadata(form: dict) -> dict[str, str]:
    """`key: value` lines."""
    out = {}
    for line in _text(form, "metadata").splitlines():
        if not line.strip():
            continue
        key, sep, value = line.partition(":")
        if not sep:
            raise ValidationError(f'metadata lines must look like "key: value", got "{line}"')
        out[key] = value
    return out


def metadata_text(metadata: dict[str, str]) -> str:
    return "\n".join(f"{k}: {v}" for k, v in metadata.items())


templates.env.filters["metadata_text"] = metadata_text


@pass_context
def input_number(ctx: Any, value: Any) -> str:
    """An amount as an input value, in the currency's locale: 45230.5 -> "45230,5" in es_AR. Typed
    text (a failed form) passes through."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return ctx["request"].state.currency.plain(value)
    return "" if value is None or not isinstance(value, str) else value


@pass_context
def money(ctx: Any, amount: float, code: str | None = None) -> str:
    """An amount with its currency's symbol (the main one's without a code), in the main one's locale: "$45.230,50"."""
    return ctx["request"].state.currency.of(code).format(amount)


@pass_context
def money_sums(ctx: Any, sums: service.Sums) -> str:
    """A total per currency: "$1.200.000,00 · US$350,00"."""
    return ctx["request"].state.currency.format_sums(sums)


templates.env.filters["num"] = input_number
templates.env.filters["money"] = money
templates.env.filters["money_sums"] = money_sums


@pass_context
def money_change(ctx: Any, amount: float, code: str | None = None) -> str:
    return ctx["request"].state.currency.of(code).format_change(amount)


@pass_context
def percent_change(ctx: Any, ratio: float) -> str:
    return ctx["request"].state.currency.percent_change(ratio)



@pass_context
def money_compact(ctx: Any, amount: float, code: str | None = None) -> str:
    return ctx["request"].state.currency.of(code).format_compact(amount)


templates.env.filters["money_change"] = money_change
templates.env.filters["money_compact"] = money_compact
templates.env.filters["percent_change"] = percent_change

MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July",
               "August", "September", "October", "November", "December"]


def month_name(ym: str) -> str:
    """'2026-11' -> 'November 2026'."""
    try:
        y, m = ym[:7].split("-")
        return f"{MONTH_NAMES[int(m) - 1]} {y}"
    except (ValueError, IndexError):
        return ym


templates.env.filters["month_name"] = month_name


def month_short(ym: str) -> str:
    """'2026-11' -> 'Nov 2026'."""
    return f"{MONTHS[int(ym[5:7]) - 1]} {ym[:4]}"


templates.env.filters["month_short"] = month_short


def _render(request: Request, template: str, **ctx: Any) -> HTMLResponse:
    return templates.TemplateResponse(request, template, ctx)


def _form_error(request: Request, template: str, target: str, **ctx: Any) -> HTMLResponse:
    """Re-render a failed form, with its error, in place of the form."""
    resp = _render(request, template, **ctx)
    resp.headers["HX-Retarget"] = target
    resp.headers["HX-Reswap"] = "outerHTML"
    return resp


def _page(request: Request, page: str, partial: str, **ctx: Any) -> HTMLResponse:
    """The whole page, or only its main section for an htmx request."""
    return _render(request, partial if request.headers.get("HX-Request") else page, **ctx)


def _currency_ctx(conn: sqlite3.Connection) -> dict[str, Any]:
    """What a form's currency field shows (_currency_field.html): the main one, picked for something new, and the
    ones to pick from."""
    main = currency.get(conn)
    if main is None:  # get_conn lets no page with such a form open without one.
        raise NoCurrency
    usual, others = currency.picks(conn, main)
    return {"main_currency": main.code, "usual_currencies": usual, "other_currencies": others}


# --- Month ---


@dataclass
class Filters:
    scope: str = "month"
    asset: str = ""
    category: str = ""
    status: str = ""

    @classmethod
    def read(cls, values: Any) -> "Filters":
        """From the filter form. Its fields are prefixed with f_ because
        actions send them along with a bill's own status and category."""
        return cls(
            scope=values.get("f_scope") if values.get("f_scope") in ("all", "this") else "month",
            asset=str(values.get("f_asset") or ""),
            category=str(values.get("f_category") or ""),
            # Unpaid by default. "Any status" sends an empty value, so it sticks.
            status=str(values.get("f_status", "pending")),
        )

    def keep(self, b: Bill) -> bool:
        return (
            (not self.asset or (b.asset_id or "none") == self.asset)
            and (not self.category or b.category == self.category)
            and (not self.status or b.status == self.status)
        )


def _labels(conn: sqlite3.Connection) -> tuple[dict[int, Obligation], dict[str, str]]:
    obligations = {o.id: o for o in service.list_obligations(conn)}
    assets = {a.id: a.name for a in service.list_assets(conn)}
    return obligations, assets


def _kind_icons(conn: sqlite3.Connection) -> dict[str, str]:
    """Each asset type's icon, which its assets' cards show."""
    return {k.name: k.icon for k in service.list_asset_kinds(conn)}


def _month_sections(bills: list[Bill], assets: list[Asset], this_month: str) -> list[dict[str, Any]]:
    """The bills by month, this month first, then the months ahead, then earlier ones (newest first); in
    each month a card per asset that has bills there, in the assets' order, then one for bills of no asset."""
    order = {a.id: i for i, a in enumerate(assets)}
    names = {a.id: a for a in assets}
    months: dict[str, list[Bill]] = {}
    for b in bills:
        months.setdefault(b.period or b.due_date[:7], []).append(b)

    def month_key(m: str) -> tuple[int, str]:
        if m >= this_month:
            return (0, m)
        return (1, "".join(chr(255 - ord(ch)) for ch in m))  # Earlier months, newest first.

    sections = []
    for m in sorted(months, key=month_key):
        by_asset: dict[str | None, list[Bill]] = {}
        for b in months[m]:
            by_asset.setdefault(b.asset_id, []).append(b)
        keys = sorted((k for k in by_asset if k is not None), key=lambda k: (order.get(k, len(order)), k))
        cards = [
            {"key": k, "asset": names.get(k), "name": names[k].name if k in names else k,
             "bills": by_asset[k], "totals": service.totals(by_asset[k])}
            for k in keys
        ]
        if None in by_asset:
            cards.append({"key": NO_ASSET, "asset": None, "name": "General", "bills": by_asset[None],
                          "totals": service.totals(by_asset[None])})
        sections.append({"month": m, "totals": service.totals(months[m]), "cards": cards})
    return sections


SOON_DAYS = 7


def due(b: Bill, today: date) -> tuple[str, str] | None:
    """How pressing an unpaid bill is, as a CSS class and a label: overdue, due today, or due within a
    week. None for a paid bill or one due later."""
    if b.status != "pending":
        return None
    try:
        days = (date.fromisoformat(b.due_date) - today).days
    except ValueError:
        return None
    if days < 0:
        return "overdue", f"{-days} day{'s' if days < -1 else ''} overdue"
    if days == 0:
        return "today", "Due today"
    if days <= SOON_DAYS:
        return "soon", "Due tomorrow" if days == 1 else f"Due in {days} days"
    return None


templates.env.globals["due"] = due


def _month_ctx(conn: sqlite3.Connection, filters: Filters, **extra: Any) -> dict[str, Any]:
    bills = (
        service.month_bills(conn, months=2) if filters.scope == "month"
        else service.month_bills(conn, months=1, unpaid=False) if filters.scope == "this"
        else service.list_bills(conn)
    )
    bills = [b for b in bills if filters.keep(b)]
    obligations, assets = _labels(conn)
    today = date.today()
    return {
        "today": today,
        "this_month": today.strftime("%Y-%m"),
        "filters": filters,
        "bills": bills,
        "sections": _month_sections(bills, service.list_assets(conn), today.strftime("%Y-%m")),
        "totals": service.totals(bills),
        "obligations": obligations,
        "assets": assets,
        "kind_icons": _kind_icons(conn),
        "categories": service.list_categories(conn),
        **_currency_ctx(conn),
        "add": {},
        **extra,
    }


def _bill_args(form: dict, cur: currency.Currency) -> dict[str, Any]:
    """add_bill/update_bill arguments from a bill form. An obligation bill
    takes its asset and category from the obligation."""
    obligation_id = _int(form, "obligation_id")
    args: dict[str, Any] = {
        "obligation_id": obligation_id,
        "provider": _text(form, "provider"),
        "notes": _text(form, "notes"),
    }
    if obligation_id is None:
        args["category"] = _opt(form, "category")
        args["asset_id"] = _opt(form, "asset_id")
    amount = _amount(form, "amount", cur)
    if amount is None:
        raise ValidationError("amount is required")
    if code := _opt(form, "currency"):
        args["currency"] = code
    return {**args, "amount": amount, "due_date": _text(form, "due_date")}


def _month_routes(app: FastAPI) -> None:
    @app.get("/", response_class=HTMLResponse)
    async def month(request: Request, conn: Conn) -> HTMLResponse:
        ctx = _month_ctx(conn, Filters.read(request.query_params))
        return _page(request, "month.html", "_month.html", **ctx)

    @app.post("/bills", response_class=HTMLResponse)
    async def add_bill(request: Request, conn: Conn) -> HTMLResponse:
        form = dict(await request.form())
        filters = Filters.read(form)
        try:
            args = _bill_args(form, request.state.currency)
            service.add_bill(conn, args.pop("amount"), args.pop("due_date"), **args)
        except ExpensesError as e:
            ctx = _month_ctx(conn, filters, add=form, add_error=str(e))
            return _form_error(request, "_add_bill.html", "#add-bill", **ctx)
        return _render(request, "_month.html", **_month_ctx(conn, filters))

    @app.get("/bills/{id}", response_class=HTMLResponse)
    async def bill_page(request: Request, id: int, conn: Conn) -> HTMLResponse:
        """The month page with the bill picked out, where lo9i's Home links one: unpaid this month's by default,
        or every bill when the defaults leave it out."""
        service.get_bill(conn, id)  # 404 for one that isn't there
        filters = Filters.read({})
        if not any(b.id == id for b in _month_ctx(conn, filters)["bills"]):
            filters = Filters(scope="all", status="")
        return _render(request, "month.html", focus=id, **_month_ctx(conn, filters))

    @app.get("/bills/{id}/edit", response_class=HTMLResponse)
    async def edit_bill(request: Request, id: int, conn: Conn) -> HTMLResponse:
        bill = service.get_bill(conn, id)
        ctx = _month_ctx(conn, Filters.read(request.query_params))
        return _render(request, "_edit_bill.html", bill=bill, form=None, **ctx)

    @app.post("/bills/{id}", response_class=HTMLResponse)
    async def save_bill(request: Request, id: int, conn: Conn) -> HTMLResponse:
        form = dict(await request.form())
        filters = Filters.read(form)
        try:
            args = _bill_args(form, request.state.currency)
            if status := _text(form, "status"):
                args["status"] = status
            service.update_bill(conn, id, **args)
        except ExpensesError as e:
            bill = service.get_bill(conn, id)
            ctx = _month_ctx(conn, filters, bill=bill, form=form, error=str(e))
            return _form_error(request, "_edit_bill.html", f"#bill-{id}", **ctx)
        return _render(request, "_month.html", **_month_ctx(conn, filters))

    @app.post("/bills/{id}/status", response_class=HTMLResponse)
    async def set_status(request: Request, id: int, conn: Conn) -> HTMLResponse:
        form = dict(await request.form())
        service.update_bill(conn, id, status=_text(form, "status"))
        return _render(request, "_month.html", **_month_ctx(conn, Filters.read(form)))

    @app.post("/bills/{id}/delete", response_class=HTMLResponse)
    async def delete_bill(request: Request, id: int, conn: Conn) -> HTMLResponse:
        form = dict(await request.form())
        service.remove_bill(conn, id)
        return _render(request, "_month.html", **_month_ctx(conn, Filters.read(form)))


# --- Assets and obligations ---


NO_ASSET = "none"


def _assets_ctx(conn: sqlite3.Connection, **extra: Any) -> dict[str, Any]:
    """Assets with their obligations, plus a group for obligations of no asset."""
    obligations = service.list_obligations(conn)
    groups = [
        {"key": a.id, "asset": a, "obligations": [o for o in obligations if o.asset_id == a.id]}
        for a in service.list_assets(conn)
    ]
    groups.append(
        {"key": NO_ASSET, "asset": None, "obligations": [o for o in obligations if o.asset_id is None]}
    )
    return {"groups": groups, "categories": service.list_categories(conn), "kind_icons": _kind_icons(conn),
            **_currency_ctx(conn), **extra}


def _asset_args(form: dict) -> dict[str, Any]:
    return {
        "name": _text(form, "name"),
        "kind": _text(form, "kind") or "other",
        "notes": _text(form, "notes"),
        "metadata": _metadata(form),
    }


def _obligation_args(form: dict, cur: currency.Currency) -> dict[str, Any]:
    code = _opt(form, "currency")
    return {
        **({"currency": code} if code else {}),
        "name": _text(form, "name"),
        "category": _text(form, "category"),
        "notes": _text(form, "notes"),
        "metadata": _metadata(form),
        "due_day": _int(form, "due_day"),
        "every_months": _int(form, "every_months") or 1,
        "anchor_month": _int(form, "anchor_month"),
        "expected_amount": _amount(form, "expected_amount", cur),
    }


def _asset_routes(app: FastAPI) -> None:
    @app.get("/assets", response_class=HTMLResponse)
    async def assets(request: Request, conn: Conn) -> HTMLResponse:
        return _page(request, "assets.html", "_assets.html", **_assets_ctx(conn))

    @app.post("/assets", response_class=HTMLResponse)
    async def add_asset(request: Request, conn: Conn) -> HTMLResponse:
        form = dict(await request.form())
        try:
            args = _asset_args(form)
            service.add_asset(conn, args.pop("name"), args.pop("kind"), id=_opt(form, "id"), **args)
        except ExpensesError as e:
            ctx = _assets_ctx(conn, form=form, error=str(e), open=True)
            return _form_error(request, "_add_asset.html", "#add-asset", **ctx)
        return _render(request, "_assets.html", **_assets_ctx(conn))

    @app.get("/assets/{id}/edit", response_class=HTMLResponse)
    async def edit_asset(request: Request, id: str, conn: Conn) -> HTMLResponse:
        asset = service.get_asset(conn, id)
        return _render(request, "_edit_asset.html", asset=asset, form=None, kind_icons=_kind_icons(conn))

    @app.post("/assets/{id}", response_class=HTMLResponse)
    async def save_asset(request: Request, id: str, conn: Conn) -> HTMLResponse:
        form = dict(await request.form())
        try:
            service.update_asset(conn, id, **_asset_args(form))
        except ExpensesError as e:
            asset = service.get_asset(conn, id)
            return _form_error(
                request, "_edit_asset.html", f"#asset-edit-{id}", asset=asset, form=form, error=str(e),
                kind_icons=_kind_icons(conn),
            )
        return _render(request, "_assets.html", **_assets_ctx(conn))

    @app.post("/assets/{id}/delete", response_class=HTMLResponse)
    async def delete_asset(request: Request, id: str, conn: Conn) -> HTMLResponse:
        try:
            service.remove_asset(conn, id)
        except ExpensesError as e:
            return _render(request, "_assets.html", **_assets_ctx(conn, banner=str(e)))
        return _render(request, "_assets.html", **_assets_ctx(conn))

    @app.post("/obligations", response_class=HTMLResponse)
    async def add_obligation(request: Request, conn: Conn) -> HTMLResponse:
        form = dict(await request.form())
        group = _text(form, "asset_id") or NO_ASSET
        try:
            args = _obligation_args(form, request.state.currency)
            asset_id = None if group == NO_ASSET else group
            service.add_obligation(conn, args.pop("name"), args.pop("category"), asset_id=asset_id, **args)
        except ExpensesError as e:
            ctx = _assets_ctx(conn, group=group, form=form, error=str(e), open=True)
            return _form_error(request, "_add_obligation.html", f"#add-ob-{group}", **ctx)
        return _render(request, "_assets.html", **_assets_ctx(conn))

    @app.get("/obligations/{id}/edit", response_class=HTMLResponse)
    async def edit_obligation(request: Request, id: int, conn: Conn) -> HTMLResponse:
        ob = service.get_obligation(conn, id)
        return _render(
            request,
            "_edit_obligation.html",
            ob=ob,
            form=None,
            categories=service.list_categories(conn),
            assets=service.list_assets(conn),
            **_currency_ctx(conn),
        )

    @app.post("/obligations/{id}", response_class=HTMLResponse)
    async def save_obligation(request: Request, id: int, conn: Conn) -> HTMLResponse:
        form = dict(await request.form())
        try:
            asset = _text(form, "asset_id")
            service.update_obligation(
                conn,
                id,
                asset_id=None if asset in ("", NO_ASSET) else asset,
                **_obligation_args(form, request.state.currency),
            )
        except ExpensesError as e:
            ob = service.get_obligation(conn, id)
            ctx = {
                "ob": ob,
                "form": form,
                "error": str(e),
                "categories": service.list_categories(conn),
                "assets": service.list_assets(conn),
                **_currency_ctx(conn),
            }
            return _form_error(request, "_edit_obligation.html", f"#ob-{id}", **ctx)
        return _render(request, "_assets.html", **_assets_ctx(conn))

    @app.post("/obligations/{id}/delete", response_class=HTMLResponse)
    async def delete_obligation(request: Request, id: int, conn: Conn) -> HTMLResponse:
        try:
            service.remove_obligation(conn, id)
        except ExpensesError as e:
            return _render(request, "_assets.html", **_assets_ctx(conn, banner=str(e)))
        return _render(request, "_assets.html", **_assets_ctx(conn))


# --- Reports ---


def _charts(code: str, main: str, monthly: list[reports.Month], groups: list[reports.Group]) -> dict[str, Any]:
    """The two charts of what was spent in a currency: amounts in another can't share their axis. `monthly` goes
    left to right, the oldest month first. The main currency's cards have no code in their names."""
    # Month by month, a bar per group.
    spent = [group.months[m.month].get(code, 0.0) for m in monthly for group in groups]
    return {
        "code": code,
        "suffix": "" if code == main else f"-{code}",
        "monthly": monthly,
        "total": round(sum(m.total for m in monthly), 2),
        "line": chart([m.total for m in monthly], top=12, base=200),
        "bars": chart(spent, top=12, base=200, per_month=len(groups)),
    }


def _report_routes(app: FastAPI) -> None:
    @app.get("/reports", response_class=HTMLResponse)
    async def reports_page(request: Request, conn: Conn) -> HTMLResponse:
        today = date.today()
        bills = service.list_bills(conn)
        groups = reports.by_asset(conn, bills, today)
        main = request.state.currency.code
        ctx = {
            "charts": [
                _charts(code, main, reports.monthly(bills, today, code)[::-1], groups)
                for code in reports.currencies(bills, today, main)
            ],
            "groups": groups,
            "kind_icons": _kind_icons(conn),
        }
        return _page(request, "reports.html", "_reports.html", **ctx)


# --- Settings ---


def _settings_ctx(request: Request, conn: sqlite3.Connection, **extra: Any) -> dict[str, Any]:
    """The current currency, or US dollars to start from when none could be guessed."""
    chosen = request.state.currency or currency.Currency("USD", "en_US")
    has_bills = conn.execute("SELECT 1 FROM bills LIMIT 1").fetchone() is not None
    first = request.state.currency is None
    return {"nav": "settings", "chosen": chosen, "choices": currency.choices(chosen.locale), "first": first,
            "has_bills": has_bills, **_lists_ctx(conn), **_formats_ctx(chosen.code, chosen.locale), **extra}


def _formats_ctx(code: str, current: str) -> dict[str, Any]:
    """The ways amounts in `code` are written, with the current one picked when it's among them, else the
    currency's usual one (listed first)."""
    found = currency.formats(code, keep=current)
    selected = current if any(f.locale == current for f in found) else found[0].locale
    return {"formats": found, "selected": selected}


def _settings_routes(app: FastAPI) -> None:
    @app.get("/settings", response_class=HTMLResponse)
    async def settings_page(request: Request, conn: Conn) -> HTMLResponse:
        return _page(request, "settings.html", "_settings.html", **_settings_ctx(request, conn))

    @app.get("/settings/formats", response_class=HTMLResponse)
    async def number_formats(
        request: Request, conn: Conn, currency_code: Annotated[str, Query(alias="currency")]
    ) -> HTMLResponse:
        """The number formats for the currency picked in the form, before it's saved. `conn` sets the
        current currency on the request."""
        code = currency_code.strip().upper()
        if not currency.known(code):
            raise HTTPException(400, f"{code} isn't an ISO 4217 currency code")
        current = request.state.currency.locale if request.state.currency else None
        return _render(request, "_locale_field.html", **_formats_ctx(code, current or currency.locale_for(code)))

    @app.post("/settings", response_class=HTMLResponse)
    async def save_settings(request: Request, conn: Conn) -> HTMLResponse:
        form = dict(await request.form())
        try:
            request.state.currency = currency.set(conn, _text(form, "currency"), _text(form, "locale"))
        except ValidationError as e:
            return _render(request, "_settings.html", **_settings_ctx(request, conn, banner=str(e)))
        return _render(request, "_settings.html", **_settings_ctx(request, conn, saved=True))


def _lists_ctx(conn: sqlite3.Connection, **extra: Any) -> dict[str, Any]:
    """The lists the user manages, a card each."""
    return {"categories": service.list_categories(conn), "kind_icons": _kind_icons(conn), **extra}


def _list_routes(app: FastAPI) -> None:
    """What the settings page's Categories and Asset types cards do. Each answers with its own card, so what's
    being typed in the others stays."""

    @app.post("/categories", response_class=HTMLResponse)
    async def add_category(request: Request, conn: Conn) -> HTMLResponse:
        form = dict(await request.form())
        try:
            service.add_category(conn, _text(form, "name"))
        except ExpensesError as e:
            return _render(request, "_categories.html", **_lists_ctx(conn, category_error=str(e), category_name=_text(form, "name")))
        return _render(request, "_categories.html", **_lists_ctx(conn))

    @app.post("/categories/delete", response_class=HTMLResponse)
    async def delete_category(request: Request, conn: Conn) -> HTMLResponse:
        form = dict(await request.form())
        try:
            service.remove_category(conn, _text(form, "name"))
        except ExpensesError as e:
            return _render(request, "_categories.html", **_lists_ctx(conn, category_error=str(e)))
        return _render(request, "_categories.html", **_lists_ctx(conn))

    @app.get("/asset-kinds", response_class=HTMLResponse)
    async def asset_kinds(request: Request, conn: Conn) -> HTMLResponse:
        """The card as it was, when a type's edit is cancelled."""
        return _render(request, "_asset_types.html", **_lists_ctx(conn))

    @app.post("/asset-kinds", response_class=HTMLResponse)
    async def add_asset_kind(request: Request, conn: Conn) -> HTMLResponse:
        form = dict(await request.form())
        name, icon = _text(form, "name"), _opt(form, "icon")
        try:
            service.add_asset_kind(conn, name, icon)
        except ExpensesError as e:
            return _render(request, "_asset_types.html", **_lists_ctx(conn, kind_error=str(e), kind_name=name, kind_icon_picked=icon))
        return _render(request, "_asset_types.html", **_lists_ctx(conn))

    @app.get("/asset-kinds/edit", response_class=HTMLResponse)
    async def edit_asset_kind(request: Request, name: str, conn: Conn) -> HTMLResponse:
        kind = service.get_asset_kind(conn, name)
        return _render(request, "_edit_asset_kind.html", kind=kind.name, new_name=kind.name, icon=kind.icon)

    @app.post("/asset-kinds/rename", response_class=HTMLResponse)
    async def rename_asset_kind(request: Request, conn: Conn) -> HTMLResponse:
        form = dict(await request.form())
        name, new_name, icon = _text(form, "name"), _text(form, "new_name"), _opt(form, "icon")
        try:
            service.rename_asset_kind(conn, name, new_name, icon)
        except ExpensesError as e:
            # "this": the form that asked.
            ctx = {"kind": name, "new_name": new_name, "icon": icon, "error": str(e)}
            return _form_error(request, "_edit_asset_kind.html", "this", **ctx)
        return _render(request, "_asset_types.html", **_lists_ctx(conn))

    @app.post("/asset-kinds/delete", response_class=HTMLResponse)
    async def delete_asset_kind(request: Request, conn: Conn) -> HTMLResponse:
        form = dict(await request.form())
        try:
            service.remove_asset_kind(conn, _text(form, "name"))
        except ExpensesError as e:
            return _render(request, "_asset_types.html", **_lists_ctx(conn, kind_error=str(e)))
        return _render(request, "_asset_types.html", **_lists_ctx(conn))


# --- Serving under lo9i ---


class ForwardedPrefix:
    """Takes the path the daemon serves this under from X-Forwarded-Prefix
    (the daemon strips it from the request path), so pages can link to it."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            prefix = dict(scope["headers"]).get(b"x-forwarded-prefix", b"").decode("latin-1")
            if prefix and PREFIX.match(prefix):
                # ASGI's path includes root_path; static files (and url_for) count on it.
                scope = {
                    **scope,
                    "root_path": prefix,
                    "path": prefix + scope["path"],
                    "raw_path": prefix.encode() + scope.get("raw_path", scope["path"].encode()),
                }
        await self.app(scope, receive, send)


def create_app() -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    # Errors outside a form (a bill deleted in another tab): the page shows
    # the message (see base.html).
    @app.exception_handler(ExpensesError)
    async def expenses_error(request: Request, exc: ExpensesError) -> Response:
        status = 404 if isinstance(exc, service.NotFound) else 400
        return Response(str(exc), status_code=status, media_type="text/plain")

    # Until a currency is chosen or guessed, every page sends the user to the settings page.
    @app.exception_handler(NoCurrency)
    async def no_currency(request: Request, exc: NoCurrency) -> Response:
        target = f"{request.scope.get('root_path', '')}/settings"
        if request.headers.get("HX-Request"):
            return Response(status_code=200, headers={"HX-Redirect": target})
        return RedirectResponse(target, status_code=303)

    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    app.add_middleware(ForwardedPrefix)
    _month_routes(app)
    _asset_routes(app)
    _report_routes(app)
    _settings_routes(app)
    _list_routes(app)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(prog="expenses-web")
    parser.add_argument("--socket", required=True, help="Unix socket to listen on")
    args = parser.parse_args()
    db.connect().close()

    import uvicorn

    sock = listen(args.socket)  # Kept referenced: closing it would close the fd uvicorn serves.
    uvicorn.run(create_app(), fd=sock.fileno())


def listen(path: str) -> socket.socket:
    """A Unix socket only this user can connect to. The page has no login,
    so other users on the computer must not reach it (uvicorn's own `uds`
    makes the socket world-writable)."""
    with contextlib.suppress(FileNotFoundError):
        os.unlink(path)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old = os.umask(0o177)
    try:
        sock.bind(path)
    finally:
        os.umask(old)
    sock.listen(128)
    return sock

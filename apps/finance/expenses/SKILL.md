---
name: expenses
description: Tracking the user's expenses (houses, cars, taxes, bills, what's due or paid this month) with the expenses MCP server. Use it for anything about bills, payments, obligations or monthly spending.
---

The data lives in the `expenses` MCP server; its tools are named `mcp__expenses__<tool>`. Each bill and obligation is in one currency: the main one unless it says otherwise. The main one is that of the user's country unless they chose another; `month_summary` says which, with its locale and an example amount. If those tools aren't there, the server is turned off: the user turns it on in MCP servers.

## The model

- **Assets** are things owned that generate expenses: houses, cars, banks. Ids are slugs, like `boni`. Their `kind` is one of a list the user manages (`list_asset_kinds`): if none fits, `add_asset_kind`; `rename_asset_kind` changes it in its assets too, or only its icon. Each has an `icon`, shown on its assets' cards: pick the one that fits best from those the tools list. One in use can't be removed.
- **Obligations** are things paid repeatedly (Luz, ABL, Patente, Monotributo). They belong to an asset or stand alone (taxes). With a `due_day`, a pending bill is created ahead of time for each scheduled month, its amount fixed (`expected_amount`) or estimated from the last real bill. Its bills are in its `currency`.
- **Bills** are single payments. Adding a bill for an obligation and month that already has one updates that bill: that's how a real bill replaces the estimate. A one-off bill needs a `category` instead of an obligation. Each has its `currency`.
- **Totals** are a sum per currency, like `{"ARS": 1200000, "USD": 350}`. Never convert them or add them together: give one per currency, as "$1.200.000 · US$350".
- **Categories** are created on first use. Prefer an existing one (`list_categories`).

## How to work

1. Start with `month_summary`: this month's bills, unpaid ones from earlier months, and totals.
2. A bill the user sends (a photo, a PDF, an email, or just "paid the luz, 61.000"): find its obligation with `list_obligations`, then `add_bill` with that `obligation_id`, the amount and the due date (a one-off in another currency than the main one also needs `currency`, like `USD`). Mark it paid with `update_bill` (`status: paid`) when the user says it's paid.
3. A credit card statement with pesos and dollars is two bills, one per currency, with the same due date. An obligation has one currency, so a card paid every month is two obligations with different names (`Visa`, and `Visa USD` with `currency: USD`); otherwise, two one-offs.
4. A new recurring expense: `add_obligation` with its `due_day`, how often (`every_months`), its `currency` if it isn't the main one and, if the amount is fixed, `expected_amount`.
5. Tool errors list the valid choices; correct the call instead of asking the user.
6. Write each amount with its own currency's symbol, the way the main currency's locale writes numbers, like the `example` in `month_summary` (es_AR: $45.230,50 and US$45.230,50; en_US: $45,230.50). Tools take and return plain numbers.
7. If `month_summary` says no currency is known (the time zone names no country), ask the user which one and call `set_currency`. Changing it later is only for new bills and obligations: the existing ones keep their currency, and nothing is converted.

Changes ask the user for approval unless they trust the server. For browsing and editing many bills at once, the user has the **Expenses** page in the web app's sidebar; the categories and asset types are in its Settings tab.

## Monthly review

When the user wants a regular review, offer a scheduled job (for example on the 1st at 9:00) whose prompt is: "Use the expenses skill: send me what's due this month, what's still unpaid from earlier months, and the totals by category, each currency on its own."

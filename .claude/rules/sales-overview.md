# Sales overview (`/sales`)

Read-only page for Sales and Finance, and in totals for the owners. The figures come from
`crm_app/services/sales_overview.py`, are served by `crm_app/sales_overview_views.py`
(`/api/v1/sales-overview/`, `/api/v1/sales-overview/deals/`) and shown by
`pages/SalesOverview.tsx`, `pages/SalesDeals.tsx` and `components/sales/`.

## What counts

- **Open**: active, not Won, not Lost, not a duplicate. The dashboard uses the same rule.
- **Won / lost in a year**: by `actual_close_date`. A closed deal without that date is in no
  month or year; the page says how many there are.
- **Currencies** are never added together. An amount is in the deal's `currency`, or in the
  billing entity's when that is blank.
- **Renewals** and **prospecting leads** (`deal_kind`) are shown in their own two rows and are
  in no other figure. A blank `deal_kind` counts as new business.
- **Duplicates** count nowhere. A duplicate is Lost, has `lost_reason='duplicate'` and names the
  kept deal in `duplicate_of`; the three are set together (`Opportunity.duplicate_problem`).
  Winning or reopening it clears the mark, whoever writes. A deal that has copies cannot be
  archived or deleted.
- **Prospecting leads** become new business when a quote (not a renewal quote) is attached.
- **Product**: blank means nobody recorded it ("Not set"); `undecided` means the customer is
  looking at both.
- **Market**: the deal's own `market`, else the company's country, else the billing entity.

Every figure carries the filters it was counted with (not in an owner's answer), and its link opens the list with those
filters, so a list always adds up to its number. Keep it that way when adding a figure.

A deal added as Won or Lost needs a closing date: the website fills in today, an agent has to
send it. An agent's guarded update that marks a duplicate, or sets the kind to renewal or
prospecting, needs the same authorization as Won or Lost.

## Who sees it

Admin and Finance see all deals; Sales sees the deals they own (`CanReadSales`).

The `Owner` role gets **totals only**: sums, win rate and trends, no single deals, names, notes or
activities (Norbert, 25 Dec 2026). The server enforces it; the website only leaves out what would
be refused.

- `crm_app/read_only_role.py` lists the routes the role may use (`OWNER_MAY`): signing in and out,
  own profile and password, and `/api/v1/sales-overview/`. Everything else is refused, for reading
  too, and so is every new route. API tokens, MCP and the Django admin site are closed to the role.
- A view that names its own authentication classes has to use the `Crm…Authentication` ones.
  `tests/test_owner_role.py` walks every route and fails when one outside the list answers.
- `build_owner_totals` writes the answer out by name, from the same figures the other roles get.
  A figure added to `build_overview` stays out until it is added there. It accepts a year and the
  tabs of the page; any other filter or combination is refused.
- The totals are complete, so a group with one deal shows that deal's amount.

On the website the role has two pages, Sales overview and My profile. An account that becomes Owner
loses its staff and superuser rights.

Fields: migration `0110_sales_overview_fields`. Its required columns keep a default in the
database, so the previous version of the code can still add deals.

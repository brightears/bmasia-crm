"""``change_terms``: correct a contract's value, zone rows and per-zone price together,
and with them, when needed, its term dates or its currency.

One operation of the contract-corrections/v2 format (contract_corrections_v2.py
runs it; same dry-run default, groups, expected state, audit, journal, revert).

WHY TOGETHER
  A contract PDF prints the total (value, tax_amount, total_value), the number of
  service-location rows, each row's price and service, and price_per_zone. The
  PDF is blocked when the priced rows do not add up to the value
  (service_location_pricing_mismatch). Changing one of these alone either blocks
  the PDF or makes it contradict itself, so ``new_terms`` always states all of
  them: value, price_per_zone and the complete list of rows after the change.

KEYS (besides op, class, group, evidence, contract_id, expected)
  expected_terms   what the contract holds now: {"value", "currency",
                   "price_per_zone" (or null), "service_type",
                   "service_locations": {"count", "digest"}} (row digest as in the
                   apply_contract_products docstring).
  new_terms        {"value", "price_per_zone" (or null), "service_locations",
                   optional "service_type"}. Each service_locations item is
                     - an existing row: {"id", plus only the fields that change:
                       location_name, platform, custom_service_name, price,
                       sort_order}. A row moved from custom to a named platform
                       loses its custom_service_name;
                     - or a new row, without "id": location_name, platform and
                       price (null = price_per_zone) are required,
                       custom_service_name and sort_order optional (default:
                       after the last row).
                   For a contract without rows the list may stay empty.
                   Optional: "start_date" and "end_date" (always both, see TERM
                   DATES), "currency" and "tax_rate" (always both, see CURRENCY),
                   "renewal_period_months" (the length a later renewal gets).
  remove_location_ids   (optional) rows to delete. Every existing row must be
                   listed in new_terms or here (rows_not_accounted_for).
  issued_document  (required when the customer may hold a document, see below)
                   {"customer_copy": "shows_new_terms" | "shows_old_terms",
                    "reason": "<one line>"}.
  custom_text_checked   (optional) one line saying why a custom text that states
                   an old amount, term date or currency is right as it is
                   (custom_text_states_old_amount, _date, _currency).
  overlap_allowed, twin_company_ids, running_term_reason, early_start_reason
                   (optional) only with new term dates; as described in
                   contract_corrections_v2.py.

WHAT IS WRITTEN
  value, tax_amount and total_value (from the contract's own tax_rate),
  price_per_zone, service_type when given, the rows, updated_at, and for an
  issued contract one line in the internal notes; start_date and end_date, or
  currency and tax_rate, only when the file states them. Queryset update: no
  Contract.save(), no number minted, no post_save handler. Never changed: status,
  texts, zone links, invoices, stored documents, tasks, revenue events.

TERM DATES
  Both dates are stated, also when one stays. Refused:
    placeholder_not_redated   the contract holds exactly 1 Jan - 31 Dec 2025. Such a
                   placeholder stays as the closed previous term; the current term
                   is a new contract (create_successor).
    overlaps_linked_term      the new dates share a day with the contract this one
                   renews, or with one that renews it (Cancelled ones aside).
    overlapping_contract      the new dates overlap another contract of the company
                   (or of a listed twin company) on days the old dates did not;
                   overlap_allowed names a separate subscription, as for
                   create_successor. An overlap that existed before and does not
                   grow is only named (ATTENTION); one that grows must be named in
                   the file too.
    planned_terms_overlap     as for create_successor, against a new term the same
                   group creates.
                   Contracts re-dated in the same group count with their new dates;
                   one the same group cancels still counts, cancel it in a run before.
    term_still_running        the new end lies in the past while the old one does
                   not: that ends a running term and needs running_term_reason.
    term_not_started          an Active contract that has started would start in the
                   future: not_before with that date, or early_start_reason.
    zone_link_outside_term    a zone link that covered the old term would no longer
                   fall into the new one, so the zone would vanish from it.
    custom_text_states_old_date.
  What follows from the dates: the renewal alerts, the renewals page, the
  data-quality lists and a later renewal's start are computed from start_date and
  end_date and move by themselves. Overlapping contracts of another company record
  with the same name or legal name are named (ATTENTION), not refused. lifecycle_effective_date moves with the start
  when it was the old start (finance counts new and renewed contracts by it).
  Everything stored elsewhere stays and is named in the output: zone links, a
  renewal notice already recorded, email sequences and campaigns started from the
  old dates, open tasks, revenue events, invoice service periods outside the new
  term, and a renewal_period_months that no longer matches the term. auto_renew is
  only a flag; nothing in the CRM rolls a date forward from it.

CURRENCY
  Value, price_per_zone and the price of every row are amounts in the new
  currency, so every kept row must state its price (malformed otherwise). The tax
  rate is stated too, because it follows the currency (7 for THB, otherwise 0, as
  for a new contract; another rate is taken but gives a WARNING). Refused:
  tax_rate_changed, invoices_in_other_currency (an invoice of this contract is in
  another currency than the new one), custom_text_states_old_currency,
  billing_entity_unresolved. The issuer, its tax id and its bank details on the PDF
  follow the billing entity (the contract's, else the company's), never the
  currency: a contract of BMAsia Limited changed to THB still shows the Hong Kong
  company and its HSBC account. The output names the issuer, with a WARNING when
  THB meets the Hong Kong company or another currency the Thai one. A new term
  in another currency than the previous one is a new contract, not a change of the
  old one: create_contract, then set_renewed_from and mark_renewed in a second file.

A CONTRACT THE CUSTOMER ALREADY HAS
  Counted as issued: every contract that is not Draft, and a Draft with a final
  number, a sent or signed date, a stored document or a logged email. Such a
  change is refused (issued_document_needs_reason) without ``issued_document``.
  Stored documents are left as they are and nothing is sent. But the CRM builds
  the contract PDF from the current data, so one downloaded after the change
  shows the NEW terms under the SAME number. The file therefore says which terms
  the customer's copy shows. With "shows_old_terms" the output warns that a
  person has to agree and send a revised document. The old and new terms, the
  answer and the reason go into the contract's notes, the audit row and the
  journal, so the difference is on record.

REFUSALS (besides those shared by all operations)
  value_changed, currency_differs, price_per_zone_changed, service_type_changed,
  service_locations_changed (the contract no longer holds expected_terms),
  row_not_on_contract, rows_not_accounted_for, custom_row_without_name,
  has_line_items, has_discount, totals_not_plain (the total does not come from
  value and tax alone; such a contract is changed by hand),
  zone_price_missing (some rows priced, others not),
  price_per_zone_contradicts_rows (the PDF prints price_per_zone as the price of
  every zone: use null when the rows' prices differ; free rows are ignored),
  service_location_pricing_mismatch, player_box_variant,
  zone_rows_needed (a new value with a price_per_zone, but no rows to check it
  against), frozen_review_pdf (a numbered review PDF is stored and waits for approval),
  custom_text_states_old_amount, issued_document_needs_reason.
  A change of platform or name only is allowed with line items or a discount.
"""
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Optional

from django.db.models import Q
from django.utils import timezone

from crm_app.dates import business_today
from crm_app.models import Company, Contract, ContractServiceLocation
from crm_app.services.contract_corrections_v2 import (
    PLATFORMS, SERVICE_TYPES, Refused, _check_expected, _date, _iso, _keys, _malformed, _money,
    _new_contract_tax_rate, _overlap_detail, _overlap_record, _overlapping, _tax, _text, _uuid, check_allowed_overlaps,
    contract_state, planned_dates, planned_overlapping,
)
from crm_app.services.document_context import document_region, effective_billing_entity
from crm_app.services.contract_service_locations import row_tuple, rows_digest, service_location_pricing_mismatch

CUSTOMER_COPY = ('shows_new_terms', 'shows_old_terms')
ROW_FIELDS = ('location_name', 'platform', 'custom_service_name', 'price', 'sort_order')
CUSTOM_TEXTS = ('preamble_custom', 'custom_terms', 'payment_custom', 'payment_schedule', 'activation_custom')
MONEY = ('value', 'tax_amount', 'total_value', 'price_per_zone')
AMOUNTS = (*MONEY, 'tax_rate')
DATES = ('start_date', 'end_date', 'lifecycle_effective_date')
# Contract fields this operation may change (besides notes and the rows).
OWN_FIELDS = (*AMOUNTS, *DATES, 'currency', 'renewal_period_months', 'service_type')
DATE_ONLY_KEYS = ('overlap_allowed', 'twin_company_ids', 'running_term_reason', 'early_start_reason')
_EXPECTED_TERMS = {'value', 'currency', 'price_per_zone', 'service_type', 'service_locations'}
_NEW_ROW_REQUIRED = {'location_name', 'platform', 'price'}
_REASON_MAX = 300
_MAX_ROWS = 200
_MAX_PRICE = Decimal('1e8')  # price columns hold 10 digits, 2 of them decimals
_HEX64 = re.compile(r'[0-9a-f]{64}')
_AMOUNT = re.compile(r'\d[\d,]*(?:\.\d+)?')


@dataclass
class Terms:
    exp_value: Decimal
    exp_currency: str
    exp_price: Optional[Decimal]
    exp_service_type: str
    exp_count: int
    exp_digest: str
    value: Decimal
    price: Optional[Decimal]
    rows: list                              # [(row id or None, {field: value given in the file})]
    service_type: Optional[str] = None      # None = unchanged
    remove: list = field(default_factory=list)
    customer_copy: Optional[str] = None
    issued_reason: Optional[str] = None
    text_checked: Optional[str] = None
    start: Optional[date] = None            # both or neither
    end: Optional[date] = None
    currency: Optional[str] = None          # with exp_tax_rate and tax_rate, or not at all
    exp_tax_rate: Optional[Decimal] = None
    tax_rate: Optional[Decimal] = None
    renewal_months: Optional[int] = None

    @property
    def redated(self):
        return self.start is not None


# --------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------

def _price(value, where):
    amount = _money(value, where, nullable=True)
    if amount is not None and amount >= _MAX_PRICE:
        raise _malformed(f'{where}: price is too large')
    return amount


def _row(raw, where):
    if not isinstance(raw, dict):
        raise _malformed(f'{where}: must be an object')
    if 'id' in raw:
        _keys(raw, {'id'}, set(ROW_FIELDS), where)
        row_id = _uuid(raw['id'], f'{where}.id')
    else:
        _keys(raw, _NEW_ROW_REQUIRED, set(ROW_FIELDS), where)
        row_id = None
    given = {}
    if 'location_name' in raw:
        given['location_name'] = _text(raw['location_name'], f'{where}.location_name', 200)
    if 'platform' in raw:
        if raw['platform'] not in PLATFORMS:
            raise _malformed(f'{where}.platform: want one of {sorted(PLATFORMS)}')
        given['platform'] = raw['platform']
    if 'custom_service_name' in raw:
        given['custom_service_name'] = _text(
            raw['custom_service_name'], f'{where}.custom_service_name', 200, allow_empty=True)
    if 'price' in raw:
        given['price'] = _price(raw['price'], f'{where}.price')
    if 'sort_order' in raw:
        order = raw['sort_order']
        if not isinstance(order, int) or isinstance(order, bool) or not 0 <= order <= 100_000:
            raise _malformed(f'{where}.sort_order: want a whole number from 0')
        given['sort_order'] = order
    platform, custom = given.get('platform'), given.get('custom_service_name')
    if platform not in (None, 'custom') and custom:
        raise _malformed(f'{where}: custom_service_name belongs to a custom platform row')
    if row_id is None and platform == 'custom' and not (custom or '').strip():
        raise _malformed(f'{where}: a custom platform row needs custom_service_name')
    return row_id, given


def _rate(value, where):
    rate = _money(value, where)
    if rate > 100:
        raise _malformed(f'{where}: want a percentage from 0 to 100')
    return rate


def _parse_dates(raw, new, where):
    """{'start', 'end'} when the entry changes the term dates."""
    if not {'start_date', 'end_date'} & set(new):
        given = [key for key in DATE_ONLY_KEYS if key in raw]
        if given:
            raise _malformed(f'{where}: {given[0]} belongs to a change of the term dates')
        return {}
    if not {'start_date', 'end_date'} <= set(new):
        raise _malformed(f'{where} new_terms: give start_date and end_date together')
    start = _date(new['start_date'], f'{where} new_terms.start_date')
    end = _date(new['end_date'], f'{where} new_terms.end_date')
    if end < start:
        raise _malformed(f'{where} new_terms: end_date is before start_date')
    if (new['start_date'], new['end_date']) == (raw['expected'].get('start_date'), raw['expected'].get('end_date')):
        raise _malformed(f'{where} new_terms: the dates equal the expected ones; leave them out')
    return {'start': start, 'end': end}


def _parse_currency(expected, new, rows, where):
    """{'currency', 'exp_tax_rate', 'tax_rate'} when the entry changes the currency."""
    if not ({'currency', 'tax_rate'} & set(new) or 'tax_rate' in expected):
        return {}
    if not ({'currency', 'tax_rate'} <= set(new) and 'tax_rate' in expected):
        raise _malformed(f'{where}: a change of currency needs new_terms.currency, new_terms.tax_rate and '
                         f'expected_terms.tax_rate')
    if new['currency'] not in {c for c, _ in Contract.CURRENCY_CHOICES}:
        raise _malformed(f'{where} new_terms.currency: not a contract currency')
    if new['currency'] == expected['currency']:
        raise _malformed(f'{where} new_terms.currency: equals the expected one; leave it out')
    if any(row_id and 'price' not in given for row_id, given in rows):
        raise _malformed(f'{where}: with a new currency every kept row must state its price (null = price_per_zone)')
    return {'currency': new['currency'], 'exp_tax_rate': _rate(expected['tax_rate'], f'{where} expected_terms.tax_rate'),
            'tax_rate': _rate(new['tax_rate'], f'{where} new_terms.tax_rate')}


def parse(raw, where):
    """The change_terms part of one raw entry."""
    expected, new = raw['expected_terms'], raw['new_terms']
    _keys(expected, _EXPECTED_TERMS, {'tax_rate'}, f'{where} expected_terms')
    _keys(new, {'value', 'price_per_zone', 'service_locations'},
          {'service_type', 'start_date', 'end_date', 'currency', 'tax_rate', 'renewal_period_months'},
          f'{where} new_terms')
    held = expected['service_locations']
    if (not isinstance(held, dict) or set(held) != {'count', 'digest'}
            or not isinstance(held['count'], int) or isinstance(held['count'], bool) or held['count'] < 0
            or not isinstance(held['digest'], str) or not _HEX64.fullmatch(held['digest'])):
        raise _malformed(f'{where} expected_terms.service_locations: want {{"count": int >= 0, "digest": sha256 hex}}')
    if expected['currency'] not in {c for c, _ in Contract.CURRENCY_CHOICES}:
        raise _malformed(f'{where} expected_terms.currency: not a contract currency')
    if expected['service_type'] != '' and expected['service_type'] not in SERVICE_TYPES:
        raise _malformed(f'{where} expected_terms.service_type: want "" or a service type')
    service_type = new.get('service_type')
    if service_type is not None and service_type != '' and service_type not in SERVICE_TYPES:
        raise _malformed(f'{where} new_terms.service_type: not a service type')

    listed = new['service_locations']
    if not isinstance(listed, list) or not (1 if held['count'] else 0) <= len(listed) <= _MAX_ROWS:
        raise _malformed(f'{where} new_terms.service_locations: want 1-{_MAX_ROWS} rows')
    rows = [_row(r, f'{where} new_terms.service_locations[{n}]') for n, r in enumerate(listed)]
    remove = raw.get('remove_location_ids', [])
    if not isinstance(remove, list):
        raise _malformed(f'{where} remove_location_ids: want a list of UUIDs')
    remove = [_uuid(r, f'{where} remove_location_ids') for r in remove]
    named = [i for i, _ in rows if i] + remove
    if len(set(named)) != len(named):
        raise _malformed(f'{where}: a service-location row is named twice')

    terms = Terms(
        exp_value=_money(expected['value'], f'{where} expected_terms.value'),
        exp_currency=expected['currency'],
        exp_price=_price(expected['price_per_zone'], f'{where} expected_terms.price_per_zone'),
        exp_service_type=expected['service_type'], exp_count=held['count'], exp_digest=held['digest'],
        value=_money(new['value'], f'{where} new_terms.value'),
        price=_price(new['price_per_zone'], f'{where} new_terms.price_per_zone'),
        rows=rows, service_type=service_type, remove=remove, **_parse_dates(raw, new, where),
        **_parse_currency(expected, new, rows, where),
    )
    if 'renewal_period_months' in new:
        months = new['renewal_period_months']
        if not isinstance(months, int) or isinstance(months, bool) or not 1 <= months <= 120:
            raise _malformed(f'{where} new_terms.renewal_period_months: want a whole number from 1 to 120')
        terms.renewal_months = months
    if 'issued_document' in raw:
        issued = raw['issued_document']
        _keys(issued, {'customer_copy', 'reason'}, set(), f'{where} issued_document')
        if issued['customer_copy'] not in CUSTOMER_COPY:
            raise _malformed(f'{where} issued_document.customer_copy: want one of {list(CUSTOMER_COPY)}')
        terms.customer_copy = issued['customer_copy']
        terms.issued_reason = _text(issued['reason'], f'{where} issued_document.reason', _REASON_MAX)
    if 'custom_text_checked' in raw:
        terms.text_checked = _text(raw['custom_text_checked'], f'{where} custom_text_checked', _REASON_MAX)
    return terms


# --------------------------------------------------------------------------
# state
# --------------------------------------------------------------------------

def _rows_of(contract, lock=False):
    rows = ContractServiceLocation.objects.filter(contract=contract).order_by('pk')
    return list(rows.select_for_update() if lock else rows)


def _values(row):
    return {name: getattr(row, name) for name in ROW_FIELDS}


def _digest(rows):
    return rows_digest([row_tuple(r) for r in rows])


def _row_json(row):
    return {'id': str(row.pk), 'location_name': row.location_name, 'platform': row.platform,
            'custom_service_name': row.custom_service_name, 'sort_order': row.sort_order,
            'price': _amount(row.price), 'created_at': _iso(row.created_at), 'updated_at': _iso(row.updated_at)}


def _amount(value):
    return None if value is None else str(Decimal(value).quantize(Decimal('0.01')))


def _own_state(contract, rows):
    """The fields this operation may change, JSON-safe (rows by digest)."""
    return {**{name: _amount(getattr(contract, name)) for name in AMOUNTS},
            **{name: _iso(getattr(contract, name)) for name in DATES},
            'currency': contract.currency, 'renewal_period_months': contract.renewal_period_months,
            'service_type': contract.service_type or '', 'service_locations_digest': _digest(rows)}


def _snapshot(contract, rows):
    return {**contract_state(contract), **_own_state(contract, rows), 'notes': contract.notes or '',
            'service_locations': [_row_json(r) for r in rows]}


def _money_in_file(terms):
    """True when the entry states a change of money, so tax and total must follow from the value."""
    return (terms.currency is not None or terms.value != terms.exp_value or terms.price != terms.exp_price or bool(terms.remove)
            or any(i is None or 'price' in given for i, given in terms.rows))


def _at_target(contract, rows, entry, plain=None):
    """True when the contract already holds the file's new terms (a re-run). ``plain``: tax and
    total must follow from the value too (a change of platform or name alone leaves odd totals)."""
    terms, exp = entry.terms, entry.expected
    if (contract.start_date, contract.end_date) != ((terms.start, terms.end) if terms.redated else (exp.start, exp.end)):
        return False
    if contract.currency != (terms.currency or terms.exp_currency):
        return False
    if terms.tax_rate is not None and contract.tax_rate != terms.tax_rate:
        return False
    if terms.renewal_months is not None and contract.renewal_period_months != terms.renewal_months:
        return False
    if plain is None:
        plain = _money_in_file(terms)
    if plain and (contract.tax_amount, contract.total_value) != _tax(terms.value, contract.tax_rate):
        return False
    if contract.value != terms.value or contract.price_per_zone != terms.price or len(rows) != len(terms.rows):
        return False
    wanted = terms.exp_service_type if terms.service_type is None else terms.service_type
    if (contract.service_type or '') != wanted:
        return False
    left = {str(r.pk): r for r in rows}
    if any(i in left for i in terms.remove):
        return False
    for row_id, given in terms.rows:
        if row_id:
            row = left.pop(row_id, None)
            if row is None or any(getattr(row, k) != v for k, v in given.items()):
                return False
    for row_id, given in terms.rows:
        if not row_id:
            want = {'custom_service_name': '', **given}
            hit = next((i for i, r in left.items() if all(getattr(r, k) == v for k, v in want.items())), None)
            if hit is None:
                return False
            left.pop(hit)
    return not left


def _final_rows(rows, terms):
    """[(existing row or None, {all row fields})] after the change, or Refused."""
    current = {str(r.pk): r for r in rows}
    named = {i for i, _ in terms.rows if i} | set(terms.remove)
    if named - set(current):
        raise Refused('row_not_on_contract')
    if set(current) - named:
        raise Refused('rows_not_accounted_for')
    position = max([r.sort_order for r in rows] + [g['sort_order'] for _, g in terms.rows if 'sort_order' in g] + [-1])
    final = []
    for row_id, given in terms.rows:
        if row_id:
            row = current[row_id]
            values = {**_values(row), **given}
            if values['platform'] != 'custom' and 'platform' in given:
                values['custom_service_name'] = ''
            touched = {k for k in ('platform', 'custom_service_name') if values[k] != getattr(row, k)}
            if touched and values['platform'] == 'custom' and not values['custom_service_name'].strip():
                raise Refused('custom_row_without_name')
            if touched and values['platform'] != 'custom' and values['custom_service_name']:
                raise Refused('custom_name_on_named_platform')
        else:
            row = None
            values = {'custom_service_name': '', **given}
            if 'sort_order' not in values:
                position += 1
                values['sort_order'] = position
        final.append((row, values))
    return final


# --------------------------------------------------------------------------
# checks
# --------------------------------------------------------------------------

def _effective(prices, fallback):
    return [fallback if p is None else p for p in prices]


def _planned_mismatch(contract, terms, final, show_prices):
    rows = [SimpleNamespace(price=v['price']) for _, v in final]
    return service_location_pricing_mismatch(SimpleNamespace(
        service_locations=SimpleNamespace(all=lambda: rows), line_items=contract.line_items,
        show_zone_pricing_detail=show_prices, discount_percentage=contract.discount_percentage,
        price_per_zone=terms.price, value=terms.value, currency=terms.currency or contract.currency))


def _check_money(contract, rows, terms, final):
    """Refuse unless value, zone rows and per-zone price agree after the change."""
    if contract.line_items.exists():
        raise Refused('has_line_items')
    if contract.discount_percentage:
        raise Refused('has_discount')
    if (contract.tax_amount, contract.total_value) != _tax(contract.value, contract.tax_rate):
        raise Refused('totals_not_plain')
    if not final and terms.price is not None:
        raise Refused('zone_rows_needed')
    prices = _effective([v['price'] for _, v in final], terms.price)
    if any(p is None for p in prices) and any(p is not None for p in prices):
        raise Refused('zone_price_missing')
    if terms.price and any(p and p != terms.price for p in prices):
        raise Refused('price_per_zone_contradicts_rows')
    # Also when the PDF hides prices: stored prices that do not add up would surface in templates.
    if _planned_mismatch(contract, terms, final, True):
        raise Refused('service_location_pricing_mismatch')


def _issued_evidence(contract):
    """Why the customer may already hold a document for this contract ([] = nobody can)."""
    found = []
    if contract.status != 'Draft':
        found.append(f'status {contract.status}')
    elif contract.contract_number and not contract.contract_number.startswith(('DRAFT-', 'C-')):
        found.append('Draft with a final number')
    if contract.sent_date:
        found.append(f'sent {contract.sent_date.isoformat()}')
    if contract.signed_date:
        found.append(f'signed {contract.signed_date.isoformat()}')
    stored = contract.contract_documents.count() + contract.documents.count()
    if stored:
        found.append(f'{stored} stored document(s)')
    if contract.email_logs.exists():
        found.append('logged email')
    return found


def _custom_texts(contract):
    """{field: text} of the custom texts that are not empty."""
    texts = {name: getattr(contract, name) or '' for name in CUSTOM_TEXTS}
    if contract.custom_service_items:
        texts['custom_service_items'] = json.dumps(contract.custom_service_items, ensure_ascii=False)
    return {name: text for name, text in texts.items() if text.strip()}


def _states_amount(text, old_amounts):
    return bool({Decimal(m.replace(',', '')) for m in _AMOUNT.findall(text)} & old_amounts)


def _states_date(text, days):
    """True when the text spells out one of the days: 2026-08-01, 01/08/2026, 1 August 2026, Aug 1st, 2026."""
    for day in days:
        name = f'{day:%B}'
        month = rf'{name[:3]}(?:{name[3:]}|t)?\.?'  # Aug, Aug., August, Sept
        number = rf'0?{day.day}(?:st|nd|rd|th)?'
        forms = (day.isoformat(), rf'0?{day.day}[/.-]0?{day.month}[/.-]{day.year}', rf'0?{day.month}/0?{day.day}/{day.year}',
                 rf'{number}\s+(?:of\s+)?{month},?\s+{day.year}', rf'{month}\s+{number},?\s+{day.year}')
        if re.search(rf'(?<!\d)(?:{"|".join(forms)})(?!\d)', text, re.I):
            return True
    return False


_CURRENCY_WORDS = {'USD': r'\bUSD\b|US\$|\bUS dollars?\b', 'THB': r'\bTHB\b|฿|\bbaht\b',
                   'SGD': r'\bSGD\b|\bS\$|\bSingapore dollars?\b'}


def _states_count(text, count):
    """True when the text mentions the old number of zones: "3 zones", "3 music zones", "(3) areas"."""
    return bool(re.search(rf'(?<![\d.,]){count}\)?\s+(?:[a-z-]+\s+)?(?:zone|area|outlet|location)s?\b', text, re.I))


def _platforms(rows):
    named = Counter(r['custom_service_name'] or 'custom' if r['platform'] == 'custom' else r['platform'] for r in rows)
    return ', '.join(f'{k} {v}' for k, v in sorted(named.items())) or 'none'


def _summary(contract, rows, terms, final):
    """What changes, in words: printed, and kept in the notes of an issued contract."""
    bits = []
    if terms.redated:
        bits.append(f'term {_iso(contract.start_date)}..{_iso(contract.end_date) or "open"} -> '
                    f'{terms.start.isoformat()}..{terms.end.isoformat()}')
    if terms.currency:
        bits.append(f'currency {contract.currency} -> {terms.currency}, tax rate {_amount(contract.tax_rate)}% -> '
                    f'{_amount(terms.tax_rate)}%')
    if contract.value != terms.value or terms.currency:
        bits.append(f'value {contract.currency} {_amount(contract.value)} -> '
                    f'{terms.currency + " " if terms.currency else ""}{_amount(terms.value)}')
    if contract.price_per_zone != terms.price:
        bits.append(f'price per zone {_amount(contract.price_per_zone) or "none"} -> {_amount(terms.price) or "none"}')
    old = [_values(r) for r in rows]
    new = [v for _, v in final]
    if len(old) != len(new) or _platforms(old) != _platforms(new):
        bits.append(f'zones {len(old)} ({_platforms(old)}) -> {len(new)} ({_platforms(new)})')
    if terms.service_type is not None and terms.service_type != (contract.service_type or ''):
        bits.append(f'service type {contract.service_type or "none"} -> {terms.service_type or "none"}')
    row_prices = [sorted(_amount(r['price']) or '' for r in side) for side in (old, new)]
    if row_prices[0] != row_prices[1] and len(old) == len(new):
        bits.append('zone row prices changed')
    if terms.renewal_months is not None and terms.renewal_months != contract.renewal_period_months:
        bits.append(f'renewal period {contract.renewal_period_months} -> {terms.renewal_months} months')
    return '; '.join(bits) or 'zone names or order'


def _linked_terms(contract, members=()):
    """[(contract, True when this one renews it)]: the earlier and later terms linked to this one, with the
    links and the dates they have once the group (``members``) is applied."""
    linked = Contract.objects.select_for_update().exclude(status='Cancelled').exclude(pk=contract.pk).order_by('pk')
    earlier = linked.filter(pk=contract.renewed_from_id) if contract.renewed_from_id else []
    linked_now = [m.contract_id for m in members
                  if m.op == 'set_renewed_from' and m.renewed_from_id == str(contract.pk)]
    unlinked = [m.contract_id for m in members if m.op == 'clear_renewed_from']
    later = linked.filter(Q(renewed_from_id=contract.pk) | Q(pk__in=linked_now)).exclude(pk__in=unlinked)
    rows = [(c, True) for c in earlier] + [(c, False) for c in later]
    planned = planned_dates(members)
    for c, _ in rows:
        c.start_date, c.end_date = planned.get(str(c.pk), (c.start_date, c.end_date))
    return rows


def _shared_days(contract, start, end):
    """(first, last) day the contract shares with start..end (end None = open)."""
    return max(contract.start_date, start), min(contract.end_date or date.max, end or date.max)


def _within(days, *spans):
    return any(span and span[0] <= days[0] and days[1] <= span[1] for span in spans)


def _span(days):
    return f'{days[0].isoformat()}..{"open" if days[1] == date.max else days[1].isoformat()}'


def _same_client_overlaps(contract, start, end, known_companies):
    """Overlapping contracts of other company records with this company's name or legal name."""
    company = contract.company
    same = Q()
    for name in {(company.name or '').strip(), (company.legal_entity_name or '').strip()} - {''}:
        same |= Q(name__iexact=name) | Q(legal_entity_name__iexact=name)
    if not same:
        return []
    others = Company.objects.filter(same).exclude(pk__in=known_companies).values_list('pk', flat=True)
    return list(_overlapping(list(others), start, end, [contract.pk]).order_by('contract_number'))


def _check_dates(entry, contract, locked, renewal_months, members):
    """Refuse new term dates that contradict other records.

    Returns (allowed overlaps, what a revert must know, output lines)."""
    from crm_app.models import SequenceEnrollment, TASK_OPEN_STATUSES
    from crm_app.services.renewals_page_service import is_term_2025, term_months
    terms = entry.terms
    if is_term_2025(contract):
        raise Refused('placeholder_not_redated', {
            entry.index: 'a 2025 placeholder stays as the closed previous term; create the current term with '
                         'create_successor'})
    linked = _linked_terms(contract, members)
    for other, is_earlier in linked:
        if (other.end_date is None or other.end_date >= terms.start) if is_earlier else other.start_date <= terms.end:
            raise Refused('overlaps_linked_term', {
                entry.index: f'{"renews" if is_earlier else "renewed by"} {other.contract_number} '
                             f'({other.status} {_iso(other.start_date)}..{_iso(other.end_date) or "open"})'})

    # An overlap the old dates had already may stay or shrink; one that grows must be named in the file.
    companies = [str(contract.company_id), *entry.twin_company_ids]
    if str(contract.company_id) in entry.twin_company_ids:
        raise Refused('company_is_own_twin')
    if Company.objects.filter(pk__in=companies).count() != len(companies):
        raise Refused('missing_twin_company')
    before = {str(c.pk): _shared_days(c, contract.start_date, contract.end_date) for c in _overlapping(
        companies, contract.start_date, contract.end_date or date.max, [contract.pk])}
    named = set(entry.overlap_allowed_ids)
    overlapping, overlap_lines = [], []
    for other in planned_overlapping(companies, terms.start, terms.end, [contract.pk], planned_dates(members)):
        pk, days = str(other.pk), _shared_days(other, terms.start, terms.end)
        grows = not _within(days, before.get(pk))
        if grows or pk in named:
            overlapping.append(other)
        if pk in before:
            overlap_lines.append(
                f'ATTENTION: the overlap with {other.contract_number} ({other.status}) '
                + (f'changes from {_span(before[pk])} to {_span(days)}.' if days != before[pk] else
                   f'stays: {_span(days)}.'))
    allowed = check_allowed_overlaps(entry, contract.company_id, locked, overlapping)
    twins = _same_client_overlaps(contract, terms.start, terms.end, companies)
    if twins:
        overlap_lines.append(
            'ATTENTION: another company record with the same name or legal name has overlapping contracts: '
            + ', '.join(f'{c.contract_number} ({c.status} {_iso(c.start_date)}..{_iso(c.end_date) or "open"})'
                        for c in twins[:5]) + (f' and {len(twins) - 5} more' if len(twins) > 5 else '') + '.')

    covered = set(contract.get_term_links().values_list('pk', flat=True))
    kept_dates = contract.start_date, contract.end_date
    contract.start_date, contract.end_date = terms.start, terms.end
    try:
        lost = covered - set(contract.get_term_links().values_list('pk', flat=True))
    finally:
        contract.start_date, contract.end_date = kept_dates
    if lost:
        raise Refused('zone_link_outside_term', {entry.index: f'{len(lost)} zone link(s) would fall outside the new term'})

    lines = [*overlap_lines,
             'Renewal alerts, the renewals page and a later renewal follow the new dates by themselves.']
    if contract.lifecycle_effective_date and contract.lifecycle_effective_date == contract.start_date:
        lines.append(f'The finance date of the contract (lifecycle_effective_date) moves to {terms.start.isoformat()}.')
    links = contract.contract_zones.count()
    if links:
        lines.append(f'ATTENTION: {links} zone link(s) keep their own dates.')
    if contract.renewal_notice_sent:
        lines.append(f'ATTENTION: a renewal notice is recorded ({_iso(contract.renewal_notice_date) or "no date"}); it '
                     f'was about the old end date and stays recorded.')
    mails = (SequenceEnrollment.objects.filter(trigger_entity_type='contract', trigger_entity_id=str(contract.pk),
                                               status__in=('active', 'paused')).count()
             + contract.email_campaigns.filter(is_active=True).count())
    if mails:
        lines.append(f'ATTENTION: {mails} open email sequence(s) or campaign(s) were started from the old dates and are '
                     f'not stopped.')
    for count, what in (
            (contract.tasks.filter(status__in=TASK_OPEN_STATUSES).count(), 'open task(s) keep their due date'),
            (contract.revenue_events.count(), 'revenue event(s) keep their date and amount'),
            (contract.invoices.exclude(status='Cancelled').filter(
                Q(service_period_start__lt=terms.start) | Q(service_period_end__gt=terms.end)).count(),
             'invoice(s) have a service period outside the new term'),
            (contract.participation_agreements.count(), 'participation agreement(s) of this master are not changed')):
        if count:
            lines.append(f'ATTENTION: {count} {what}.')
    months = term_months(terms.start, terms.end)
    if months != renewal_months:
        lines.append(f'ATTENTION: the new term is {months} month(s), but a renewal would get {renewal_months} month(s) '
                     f'(renewal_period_months).')
    record = {'linked_terms': sorted(str(c.pk) for c, _ in linked), 'companies': companies,
              'old_overlaps': {pk: [d.isoformat() for d in days] for pk, days in sorted(before.items())},
              'zone_links': sorted(str(pk) for pk in contract.contract_zones.values_list('pk', flat=True))}
    return allowed, record, lines


def check(entry, contract, locked, members, sent_in_group=False):
    """The plan for one entry, or Refused."""
    terms = entry.terms
    rows = _rows_of(contract, lock=True)
    if _at_target(contract, rows, entry):
        if contract.status == 'Cancelled':
            raise Refused('status_changed', {entry.index: 'holds the new terms, but is Cancelled now'})
        return {'state': 'target', 'detail': ''}
    _check_expected(contract, entry.expected, lambda c: False)
    if contract.value != terms.exp_value:
        raise Refused('value_changed')
    if contract.currency != terms.exp_currency:
        raise Refused('currency_differs')
    if terms.exp_tax_rate is not None and contract.tax_rate != terms.exp_tax_rate:
        raise Refused('tax_rate_changed')
    if contract.price_per_zone != terms.exp_price:
        raise Refused('price_per_zone_changed')
    if (contract.service_type or '') != terms.exp_service_type:
        raise Refused('service_type_changed')
    if len(rows) != terms.exp_count or _digest(rows) != terms.exp_digest:
        raise Refused('service_locations_changed')

    preparation = getattr(contract, 'rene_preparation', None)
    if preparation is not None and preparation.state == 'ready_for_review':
        raise Refused('frozen_review_pdf')

    final = _final_rows(rows, terms)
    old_prices = _effective([r.price for r in rows], contract.price_per_zone)
    new_prices = _effective([v['price'] for _, v in final], terms.price)
    money = (terms.currency is not None or contract.value != terms.value or contract.price_per_zone != terms.price
             or Counter(old_prices) != Counter(new_prices))
    if terms.currency and contract.invoices.exclude(status='Cancelled').exclude(currency=terms.currency).exists():
        raise Refused('invoices_in_other_currency')
    if money:
        _check_money(contract, rows, terms, final)
    elif _planned_mismatch(contract, terms, final, contract.show_zone_pricing_detail):
        raise Refused('service_location_pricing_mismatch')

    if terms.service_type is not None and terms.service_type != terms.exp_service_type:
        from crm_app.services.contract_player_boxes import contract_player_box_variant_error
        contract.service_type, kept = terms.service_type, contract.service_type
        try:
            if contract_player_box_variant_error(contract):
                raise Refused('player_box_variant')
        finally:
            contract.service_type = kept

    months = contract.renewal_period_months if terms.renewal_months is None else terms.renewal_months
    allowed, record, date_lines = (
        _check_dates(entry, contract, locked, months, members) if terms.redated else ([], {}, []))

    tax_rate = contract.tax_rate if terms.tax_rate is None else terms.tax_rate
    tax_amount, total = _tax(terms.value, tax_rate)
    old_amounts = {Decimal(a) for a in (contract.value, contract.total_value, *old_prices) if a}
    new_amounts = {Decimal(a) for a in (terms.value, total, *new_prices) if a}
    stale_amounts = old_amounts if terms.currency else old_amounts - new_amounts
    stale_days = {contract.start_date, contract.end_date} - {terms.start, terms.end, None} if terms.redated else set()
    texts = _custom_texts(contract)
    hits = {}
    for what, found in (
            ('amount', lambda text: money and _states_amount(text, stale_amounts)),
            ('date', lambda text: _states_date(text, stale_days)),
            ('currency', lambda text: terms.currency
             and re.search(_CURRENCY_WORDS[contract.currency], text, re.I))):
        named = [name for name, text in texts.items() if found(text)]
        if named:
            hits[what] = named
            if not terms.text_checked:
                raise Refused(f'custom_text_states_old_{what}', {entry.index: ', '.join(named)})

    issued = _issued_evidence(contract) + (['sent date recorded in this group'] if sent_in_group else [])
    if issued and not terms.customer_copy:
        raise Refused('issued_document_needs_reason')

    summary = _summary(contract, rows, terms, final)
    changed = sum(1 for row, values in final if row is not None and values != _values(row))
    added = sum(1 for row, _ in final if row is None)
    detail = f'{summary}; rows: {changed} changed, {added} added, {len(terms.remove)} removed'
    if money:
        detail += f'; tax {tax_amount}, total {total}'
        if all(p is None for p in new_prices):
            detail += '; no per-zone price is stored, so the PDF shows only the total and the zone count'
    detail += _overlap_detail(allowed)
    lines = list(date_lines)
    if terms.currency and terms.tax_rate != _new_contract_tax_rate(terms.currency):
        lines.append(f'WARNING: tax rate {_amount(terms.tax_rate)}% is not the usual one for {terms.currency} '
                     f'({_new_contract_tax_rate(terms.currency)}%).')
    if terms.currency:
        try:
            issuer = effective_billing_entity(contract)
        except ValueError:
            raise Refused('billing_entity_unresolved')
        usual = (terms.currency == 'THB') == (document_region(contract) == 'TH')
        lines.append(f'{"ATTENTION" if usual else "WARNING"}: the PDF keeps the issuer, tax id and bank details of '
                     f'{issuer}; they follow the billing entity, not the currency'
                     f'{"" if usual else f", and {terms.currency} is not usual for this issuer"}.')
        events = contract.revenue_events.count()
        if events:
            lines.append(f'ATTENTION: {events} revenue event(s) keep their amounts in {contract.currency}.')
    if issued:
        lines.append(f'ISSUED DOCUMENT ({", ".join(issued)}): stored documents stay as they are and nothing is sent; '
                     f'a contract PDF made from now on shows the new terms under the same number.')
        lines.append('The file says the customer\'s copy already shows the new terms.'
                     if terms.customer_copy == 'shows_new_terms' else
                     'WARNING: the file says the customer\'s copy shows the OLD terms; a person has to agree and '
                     'send a revised document.')
    invoices = contract.invoices.count()
    if invoices and (money or terms.redated):
        lines.append(f'{invoices} invoice(s) of this contract are not changed.')
    if len(rows) != len(final):
        links = contract.contract_zones.filter(is_active=True).count()
        if links:
            lines.append(f'{links} active zone link(s) are not changed.')
        stale = [name for name, text in texts.items() if _states_count(text, len(rows))] if rows else []
        if stale:
            lines.append(f'ATTENTION: custom text mentions the old zone count ({len(rows)}): {", ".join(stale)}')
    if texts:
        lines.append(f'Custom text is not changed: {", ".join(sorted(texts))}'
                     f'{" (states an old " + ", ".join(hits) + "; checked according to the file)" if hits else ""}.')
    return {'state': 'expected', 'detail': '\n      '.join([detail, *lines]), 'rows': rows, 'final': final,
            'issued': issued, 'summary': summary, 'tax': (tax_amount, total), 'money': money,
            'overlap_allowed': allowed, 'dates_record': record}


def date_checks(entry, contract, as_of):
    """The shared running-term and early-start checks for new dates, as contract_corrections_v2.date_notes takes them."""
    from crm_app.services.contract_corrections_v2 import early_start_note, running_term_note
    terms, checks = entry.terms, []
    if terms.redated and terms.end < as_of:
        checks.append((entry.index, running_term_note, contract, entry.running_term_reason, as_of))
    if terms.redated and contract.status == 'Active' and contract.start_date <= as_of:
        checks.append((entry.index, early_start_note, terms.start, entry.early_start_reason, as_of))
    return checks


# --------------------------------------------------------------------------
# write
# --------------------------------------------------------------------------

def write(runner, group, entry, contract, plan):
    terms, rows = entry.terms, plan['rows']
    before = _snapshot(contract, rows)
    ContractServiceLocation.objects.filter(contract=contract, pk__in=terms.remove).delete()
    for row, values in plan['final']:
        if row is not None and values != _values(row):
            ContractServiceLocation.objects.filter(pk=row.pk).update(**values, updated_at=timezone.now())
    ContractServiceLocation.objects.bulk_create(
        [ContractServiceLocation(contract=contract, **values) for row, values in plan['final'] if row is None])

    tax_amount, total = plan['tax']
    update = {'updated_at': timezone.now(), 'price_per_zone': terms.price}
    if terms.redated:
        update.update(start_date=terms.start, end_date=terms.end)
        if contract.lifecycle_effective_date and contract.lifecycle_effective_date == contract.start_date:
            update['lifecycle_effective_date'] = terms.start
    if terms.currency:
        update.update(currency=terms.currency, tax_rate=terms.tax_rate)
    if terms.renewal_months is not None:
        update['renewal_period_months'] = terms.renewal_months
    if contract.value != terms.value or terms.currency:
        update.update(value=terms.value, tax_amount=tax_amount, total_value=total)
    if terms.service_type is not None:
        update['service_type'] = terms.service_type
    if plan['issued']:
        copy = 'already shows the new terms' if terms.customer_copy == 'shows_new_terms' else 'shows the old terms'
        line = (f'[{business_today().isoformat()}] Contract terms corrected in the CRM: {plan["summary"]}. '
                f'The customer\'s copy {copy}. Reason: {terms.issued_reason}')
        update['notes'] = f'{contract.notes}\n{line}' if contract.notes else line
    Contract.objects.filter(pk=contract.pk).update(**update)
    contract.refresh_from_db()

    after_rows = _rows_of(contract)
    if not _at_target(contract, after_rows, entry, plain=plan['money']):
        raise Refused('unexpected_side_effect')
    if service_location_pricing_mismatch(contract):
        raise Refused('service_location_pricing_mismatch')
    after = _snapshot(contract, after_rows)
    changes = {name: {'old': before[name], 'new': after[name]}
               for name in (*OWN_FIELDS, 'notes', 'service_locations') if before[name] != after[name]}
    extra = {'action': 'Correction: contract terms changed', 'summary': plan['summary'], **_overlap_record(plan)}
    if plan['issued']:
        extra['issued_document'] = {'evidence': plan['issued'], 'customer_copy': terms.customer_copy,
                                    'reason': terms.issued_reason}
    if terms.text_checked:
        extra['custom_text_checked'] = terms.text_checked
    runner._audit('UPDATE', contract.pk, changes, group, entry, extra)
    return {'op': entry.op, 'class': entry.cls, 'evidence': entry.evidence, 'contract_id': entry.contract_id,
            'before': before, 'after': after, **plan['dates_record'], **_overlap_record(plan),
            'invoices': sorted(str(pk) for pk in contract.invoices.values_list('pk', flat=True)),
            **({'issued_document': extra['issued_document']} if plan['issued'] else {})}


# --------------------------------------------------------------------------
# revert
# --------------------------------------------------------------------------

def _holds(contract, rows, side):
    own = _own_state(contract, rows)
    return all(own[name] == side[name] for name in own if name in side)  # an older journal knows fewer fields


def _old_dates_taken(op, contract, group_ids):
    """True when something since the run relies on the days the old dates would claim again, or stands
    outside them: a linked term, another contract, a zone link. ``group_ids``: contracts of the journal group,
    which are reverted together."""
    if {str(c.pk) for c, _ in _linked_terms(contract)} - set(op.get('linked_terms', [])) - group_ids:
        return True
    start, end = (date.fromisoformat(d) if d else None for d in (op['before']['start_date'], op['before']['end_date']))
    known = {pk: tuple(map(date.fromisoformat, days)) for pk, days in op.get('old_overlaps', {}).items()}
    now = _overlapping(op.get('companies', [contract.company_id]), start, end or date.max, group_ids)
    new_term = contract.start_date, contract.end_date or date.max
    if any(not _within(_shared_days(c, start, end), known.get(str(c.pk)), new_term) for c in now):
        return True
    outside = Q(end_date__lt=start) | (Q(start_date__gt=end) if end else Q())
    return contract.contract_zones.filter(outside).exclude(pk__in=op.get('zone_links', [])).exists()


def op_state(op, contract, group_ids):
    """'after' | 'invoiced' | 'before' | 'changed'. ``after`` has no updated_at when a later op of the
    same group also wrote to this contract; that op then judges the version."""
    rows = _rows_of(contract)
    stamp = op['after'].get('updated_at')
    if _holds(contract, rows, op['after']) and (
            stamp is None or contract.updated_at == datetime.fromisoformat(stamp)):
        def moved(*names):
            return any(op['before'].get(name) != op['after'].get(name) for name in names)
        if moved('start_date', 'end_date') and _old_dates_taken(op, contract, group_ids):
            return 'changed'
        if moved(*AMOUNTS, 'currency', 'start_date', 'end_date') and contract.invoices.exclude(pk__in=op.get('invoices', [])).exists():
            return 'invoiced'  # the customer was billed on the new terms
        return 'after'
    return 'before' if _holds(contract, rows, op['before']) else 'changed'


def revert(op, contract):
    """Restore the terms, rows (with their ids) and notes from before the run. Returns the audit changes."""
    before, after = op['before'], op['after']
    old_ids = [r['id'] for r in before['service_locations']]
    ContractServiceLocation.objects.filter(contract=contract).exclude(pk__in=old_ids).delete()
    held = {str(r.pk) for r in _rows_of(contract)}
    for r in before['service_locations']:
        values = {name: r[name] for name in ROW_FIELDS}
        values['price'] = Decimal(r['price']) if r['price'] is not None else None
        if r['id'] not in held:
            ContractServiceLocation.objects.bulk_create(
                [ContractServiceLocation(pk=r['id'], contract=contract, **values)])
            values['created_at'] = datetime.fromisoformat(r['created_at'])
        ContractServiceLocation.objects.filter(pk=r['id']).update(**values, updated_at=timezone.now())
    def stored(name):
        value = before[name]
        if value is not None and name in AMOUNTS:
            return Decimal(value)
        return date.fromisoformat(value) if value is not None and name in DATES else value
    Contract.objects.filter(pk=contract.pk).update(
        **{name: stored(name) for name in OWN_FIELDS if name in before}, notes=before['notes'], updated_at=timezone.now())
    contract.refresh_from_db()
    if not _holds(contract, _rows_of(contract), before):
        raise RuntimeError('change_terms revert did not restore the previous terms')  # rolls the group back
    return {name: {'old': after[name], 'new': before[name]}
            for name in (*OWN_FIELDS, 'notes', 'service_locations') if after.get(name) != before.get(name)}

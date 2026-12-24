"""``change_terms``: correct a contract's value, zone rows and per-zone price together.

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
  remove_location_ids   (optional) rows to delete. Every existing row must be
                   listed in new_terms or here (rows_not_accounted_for).
  issued_document  (required when the customer may hold a document, see below)
                   {"customer_copy": "shows_new_terms" | "shows_old_terms",
                    "reason": "<one line>"}.
  custom_text_checked   (optional) one line saying why a custom text that states
                   an old amount is right as it is (custom_text_states_old_amount).

WHAT IS WRITTEN
  value, tax_amount and total_value (from the contract's own tax_rate),
  price_per_zone, service_type when given, the rows, updated_at, and for an
  issued contract one line in the internal notes. Queryset update: no
  Contract.save(), no number minted, no post_save handler. Never changed: status,
  dates, currency, tax_rate, texts, zone links, invoices, stored documents.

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
  frozen_review_pdf (a numbered review PDF is stored and waits for approval),
  custom_text_states_old_amount, issued_document_needs_reason.
  A change of platform or name only is allowed with line items or a discount.
"""
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Optional

from django.utils import timezone

from crm_app.dates import business_today
from crm_app.models import Contract, ContractServiceLocation
from crm_app.services.contract_corrections_v2 import (
    PLATFORMS, SERVICE_TYPES, Refused, _check_expected, _iso, _keys, _malformed, _money, _tax, _text, _uuid,
    contract_state,
)
from crm_app.services.contract_service_locations import row_tuple, rows_digest, service_location_pricing_mismatch

CUSTOMER_COPY = ('shows_new_terms', 'shows_old_terms')
ROW_FIELDS = ('location_name', 'platform', 'custom_service_name', 'price', 'sort_order')
CUSTOM_TEXTS = ('preamble_custom', 'custom_terms', 'payment_custom', 'payment_schedule', 'activation_custom')
MONEY = ('value', 'tax_amount', 'total_value', 'price_per_zone')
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


def parse(raw, where):
    """The change_terms part of one raw entry."""
    expected, new = raw['expected_terms'], raw['new_terms']
    _keys(expected, _EXPECTED_TERMS, set(), f'{where} expected_terms')
    _keys(new, {'value', 'price_per_zone', 'service_locations'}, {'service_type'}, f'{where} new_terms')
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
    if not isinstance(listed, list) or not 1 <= len(listed) <= _MAX_ROWS:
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
        rows=rows, service_type=service_type, remove=remove,
    )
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
    return {**{name: _amount(getattr(contract, name)) for name in MONEY},
            'service_type': contract.service_type or '', 'service_locations_digest': _digest(rows)}


def _snapshot(contract, rows):
    return {**contract_state(contract), **_own_state(contract, rows), 'notes': contract.notes or '',
            'service_locations': [_row_json(r) for r in rows]}


def _money_in_file(terms):
    """True when the entry states a change of money, so tax and total must follow from the value."""
    return (terms.value != terms.exp_value or terms.price != terms.exp_price or bool(terms.remove)
            or any(i is None or 'price' in given for i, given in terms.rows))


def _at_target(contract, rows, terms, plain=None):
    """True when the contract already holds the file's new terms (a re-run). ``plain``: tax and
    total must follow from the value too (a change of platform or name alone leaves odd totals)."""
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
        price_per_zone=terms.price, value=terms.value, currency=contract.currency))


def _check_money(contract, rows, terms, final):
    """Refuse unless value, zone rows and per-zone price agree after the change."""
    if contract.line_items.exists():
        raise Refused('has_line_items')
    if contract.discount_percentage:
        raise Refused('has_discount')
    if (contract.tax_amount, contract.total_value) != _tax(contract.value, contract.tax_rate):
        raise Refused('totals_not_plain')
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


def _texts_with_old_amount(contract, terms, old_amounts):
    texts = {name: getattr(contract, name) or '' for name in CUSTOM_TEXTS}
    if contract.custom_service_items:
        texts['custom_service_items'] = json.dumps(contract.custom_service_items)
    hits = []
    for name, text in texts.items():
        amounts = {Decimal(m.replace(',', '')) for m in _AMOUNT.findall(text)}
        if amounts & old_amounts:
            hits.append(name)
    return hits, sorted(name for name, text in texts.items() if text.strip())


def _texts_with_old_count(contract, count):
    """Custom texts that mention the old number of zones: "3 zones", "3 music zones", "(3) areas"."""
    pattern = re.compile(rf'(?<![\d.,]){count}\)?\s+(?:[a-z-]+\s+)?(?:zone|area|outlet|location)s?\b', re.I)
    texts = {name: getattr(contract, name) or '' for name in CUSTOM_TEXTS}
    texts['custom_service_items'] = json.dumps(contract.custom_service_items or [])
    return [name for name, text in texts.items() if pattern.search(text)]


def _platforms(rows):
    named = Counter(r['custom_service_name'] or 'custom' if r['platform'] == 'custom' else r['platform'] for r in rows)
    return ', '.join(f'{k} {v}' for k, v in sorted(named.items())) or 'none'


def _summary(contract, rows, terms, final):
    """What changes, in words: printed, and kept in the notes of an issued contract."""
    bits = []
    if contract.value != terms.value:
        bits.append(f'value {contract.currency} {_amount(contract.value)} -> {_amount(terms.value)}')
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
    return '; '.join(bits) or 'zone names or order'


def check(entry, contract, sent_in_group=False):
    """The plan for one entry, or Refused."""
    terms = entry.terms
    rows = _rows_of(contract, lock=True)
    state = _check_expected(contract, entry.expected, lambda c: _at_target(c, rows, terms))
    if state == 'target' or _at_target(contract, rows, terms):
        return {'state': 'target', 'detail': ''}
    if contract.value != terms.exp_value:
        raise Refused('value_changed')
    if contract.currency != terms.exp_currency:
        raise Refused('currency_differs')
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
    money = (contract.value != terms.value or contract.price_per_zone != terms.price
             or Counter(old_prices) != Counter(new_prices))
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

    tax_amount, total = _tax(terms.value, contract.tax_rate)
    old_amounts = {Decimal(a) for a in (contract.value, contract.total_value, *old_prices) if a}
    new_amounts = {Decimal(a) for a in (terms.value, total, *new_prices) if a}
    hits, texts = _texts_with_old_amount(contract, terms, old_amounts - new_amounts if money else set())
    if hits and not terms.text_checked:
        raise Refused('custom_text_states_old_amount')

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
    lines = []
    if issued:
        lines.append(f'ISSUED DOCUMENT ({", ".join(issued)}): stored documents stay as they are and nothing is sent; '
                     f'a contract PDF made from now on shows the new terms under the same number.')
        lines.append('The file says the customer\'s copy already shows the new terms.'
                     if terms.customer_copy == 'shows_new_terms' else
                     'WARNING: the file says the customer\'s copy shows the OLD terms; a person has to agree and '
                     'send a revised document.')
    invoices = contract.invoices.count()
    if invoices and money:
        lines.append(f'{invoices} invoice(s) of this contract are not changed.')
    if len(rows) != len(final):
        links = contract.contract_zones.filter(is_active=True).count()
        if links:
            lines.append(f'{links} active zone link(s) are not changed.')
        stale = _texts_with_old_count(contract, len(rows)) if rows else []
        if stale:
            lines.append(f'ATTENTION: custom text mentions the old zone count ({len(rows)}): {", ".join(stale)}')
    if texts:
        lines.append(f'Custom text is not changed: {", ".join(texts)}'
                     f'{" (states an old amount; checked according to the file)" if hits else ""}.')
    return {'state': 'expected', 'detail': '\n      '.join([detail, *lines]), 'rows': rows, 'final': final,
            'issued': issued, 'summary': summary, 'tax': (tax_amount, total), 'money': money}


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
    if contract.value != terms.value:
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
    if not _at_target(contract, after_rows, terms, plain=plan['money']):
        raise Refused('unexpected_side_effect')
    if service_location_pricing_mismatch(contract):
        raise Refused('service_location_pricing_mismatch')
    after = _snapshot(contract, after_rows)
    changes = {name: {'old': before[name], 'new': after[name]}
               for name in (*MONEY, 'service_type', 'notes', 'service_locations') if before[name] != after[name]}
    extra = {'action': 'Correction: contract terms changed', 'summary': plan['summary']}
    if plan['issued']:
        extra['issued_document'] = {'evidence': plan['issued'], 'customer_copy': terms.customer_copy,
                                    'reason': terms.issued_reason}
    if terms.text_checked:
        extra['custom_text_checked'] = terms.text_checked
    runner._audit('UPDATE', contract.pk, changes, group, entry, extra)
    return {'op': entry.op, 'class': entry.cls, 'evidence': entry.evidence, 'contract_id': entry.contract_id,
            'before': before, 'after': after,
            'invoices': sorted(str(pk) for pk in contract.invoices.values_list('pk', flat=True)),
            **({'issued_document': extra['issued_document']} if plan['issued'] else {})}


# --------------------------------------------------------------------------
# revert
# --------------------------------------------------------------------------

def _holds(contract, rows, side):
    own = _own_state(contract, rows)
    return all(own[name] == side[name] for name in own)


def op_state(op, contract):
    """'after' | 'invoiced' | 'before' | 'changed'. ``after`` has no updated_at when a later op of the
    same group also wrote to this contract; that op then judges the version."""
    rows = _rows_of(contract)
    stamp = op['after'].get('updated_at')
    if _holds(contract, rows, op['after']) and (
            stamp is None or contract.updated_at == datetime.fromisoformat(stamp)):
        money = any(op['before'][name] != op['after'][name] for name in MONEY)
        if money and contract.invoices.exclude(pk__in=op.get('invoices', [])).exists():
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
    Contract.objects.filter(pk=contract.pk).update(
        **{name: Decimal(before[name]) if before[name] is not None else None for name in MONEY},
        service_type=before['service_type'], notes=before['notes'], updated_at=timezone.now())
    contract.refresh_from_db()
    if not _holds(contract, _rows_of(contract), before):
        raise RuntimeError('change_terms revert did not restore the previous terms')  # rolls the group back
    return {name: {'old': after[name], 'new': before[name]}
            for name in (*MONEY, 'service_type', 'notes', 'service_locations') if after[name] != before[name]}

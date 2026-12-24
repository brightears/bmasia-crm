"""apply_contract_corrections v2 ``change_terms``: new term dates, and a new currency with value and zone prices.

All data is synthetic. "Today" is 25 December 2026 unless a test moves it.
"""
import json
from datetime import date
from decimal import Decimal

import pytest
from django.core import mail
from django.core.management.base import CommandError

from crm_app.management.commands import apply_contract_corrections as cmd
from crm_app.models import (
    Contact, Contract, ContractRevenueEvent, ContractServiceLocation, ContractZone, EmailSequence, Invoice,
    SequenceEnrollment, Task, User,
)
from crm_app.services import contract_change_terms, contract_corrections_v2 as v2
from crm_app.tests.test_apply_contract_corrections_v2 import (
    _audits, _contract, _execute, _expected, _file, _run, _zone_link,
)
from crm_app.tests.test_apply_contract_corrections_v2_change_terms import (
    ISSUED, _all, _entry, _pdf_text, _state, _subject,
)

OLD = dict(start=date(2026, 4, 1), end=date(2027, 3, 31))
NEW = {'start_date': '2026-07-01', 'end_date': '2027-06-30'}
REASON = 'Fixture: agreed with the customer by mail'


@pytest.fixture(autouse=True)
def bangkok(monkeypatch):
    def set_day(day):
        for module in (cmd, v2, contract_change_terms):
            monkeypatch.setattr(module, 'business_today', lambda: day)
    set_day(date(2026, 12, 25))
    return set_day


def _dates(c, new=None, value='300.00', per_zone='100.00', rows=None, **extra):
    """Terms as they are, with new dates."""
    entry = _entry(c, value, per_zone, _all(c) if rows is None else rows, **extra)
    entry['new_terms'].update(NEW if new is None else new)
    if c.status != 'Draft':
        entry.setdefault('issued_document', ISSUED)
    return entry


def _outcome(tmp_path, entry):
    return _run('--file', _file(tmp_path, [entry] if isinstance(entry, dict) else entry))


def _term(c):
    c.refresh_from_db()
    return c.start_date, c.end_date


# --- term dates --------------------------------------------------------------------------

@pytest.mark.parametrize('new_layout', [False, True])
def test_dates_and_value_change_together_and_come_back(tmp_path, settings, new_layout):
    settings.COMMERCIAL_DOCUMENT_V2_CONTRACT_LIVE = new_layout
    c = _subject(status='Active', lifecycle_type='new', lifecycle_effective_date=OLD['start'], **OLD)
    before = _state(c)
    path = _file(tmp_path, [_dates(c, value='360.00', per_zone='120.00', rows=_all(c, price='120.00'))])
    out = _run('--file', path)
    assert '[WOULD-APPLY]' in out and 'term 2026-04-01..2027-03-31 -> 2026-07-01..2027-06-30; value USD 300.00' in out
    assert '(lifecycle_effective_date) moves to 2026-07-01' in out and _state(c) == before

    out, journal = _execute(tmp_path, path)
    assert '[APPLIED]' in out
    assert _term(c) == (date(2026, 7, 1), date(2027, 6, 30)) and c.lifecycle_effective_date == date(2026, 7, 1)
    assert (c.value, c.total_value, c.status) == (Decimal('360.00'), Decimal('385.20'), 'Active')
    assert 'term 2026-04-01..2027-03-31 -> 2026-07-01..2027-06-30' in c.notes
    status, text = _pdf_text(c)
    assert status == 200 and '2027' in text and '385.20' in text
    audit = _audits(c.pk).get()
    assert audit.changes['start_date'] == {'old': '2026-04-01', 'new': '2026-07-01'}
    assert not mail.outbox

    assert '[ALREADY-APPLIED]' in _run('--file', path)
    assert '[REVERTED]' in _run('--revert', journal, '--execute')
    assert _state(c) == before


def test_dates_alone_with_line_items_or_without_rows(tmp_path):
    from crm_app.models import ContractLineItem
    a, b = _subject(**OLD), _subject(rows=0, per_zone=None, **OLD)
    ContractLineItem.objects.create(contract=a, product_service='x', unit_price=300, line_total=300)
    out, _ = _execute(tmp_path, _file(tmp_path, [_dates(a, group='V:1'), _dates(b, group='V:2', per_zone=None)]))
    assert out.count('[APPLIED]') == 2
    assert _term(a) == _term(b) == (date(2026, 7, 1), date(2027, 6, 30))


def test_a_new_value_without_rows_needs_no_per_zone_price(tmp_path):
    c = _subject(rows=0, per_zone=None, **OLD)
    assert '[SKIPPED:zone_rows_needed]' in _outcome(tmp_path, _entry(c, '360.00', '120.00', []))
    assert '[WOULD-APPLY]' in _outcome(tmp_path, _entry(c, '360.00', None, []))


@pytest.mark.parametrize('earlier, dates, refused', [
    (True, ('2025-07-01', '2026-06-30'), False),   # ends the day before
    (True, ('2025-07-01', '2026-07-01'), True),    # shares one day
    (True, ('2025-07-01', None), True),            # open end
    (False, ('2027-07-01', '2028-06-30'), False),
    (False, ('2027-06-30', '2028-06-29'), True),
])
def test_new_dates_may_not_share_a_day_with_a_linked_term(tmp_path, earlier, dates, refused):
    c = _subject(**OLD)
    start, end = (date.fromisoformat(d) if d else None for d in dates)
    other = _contract(c.company, status='Renewed' if earlier else 'Draft', start=start, end=end or date(2099, 1, 1))
    if end is None:
        Contract.objects.filter(pk=other.pk).update(end_date=None)
    child, parent = (c, other) if earlier else (other, c)
    Contract.objects.filter(pk=child.pk).update(renewed_from=parent)
    # Only the link rule is looked at here: name the overlap, so that rule is not what refuses.
    out = _outcome(tmp_path, _dates(c))
    assert ('[SKIPPED:overlaps_linked_term]' in out) is refused
    assert (other.contract_number in out) is refused
    Contract.objects.filter(pk=other.pk).update(status='Cancelled')
    assert '[SKIPPED:overlaps_linked_term]' not in _outcome(tmp_path, _dates(c))


def test_an_unlinked_contract_that_newly_overlaps_must_be_named(tmp_path):
    c = _subject(**OLD)
    other = _contract(c.company, start=date(2027, 5, 1), end=date(2028, 4, 30))
    assert '[SKIPPED:overlapping_contract]' in _outcome(tmp_path, _dates(c))
    named = _dates(c, overlap_allowed=[{'contract_id': str(other.pk), 'expected': _expected(other)}])
    out, journal = _execute(tmp_path, _file(tmp_path, [named]))
    assert '[APPLIED]' in out and f'overlap allowed with {other.contract_number}' in out
    assert json.load(open(journal))['groups'][0]['ops'][0]['overlap_allowed'][0]['contract_id'] == str(other.pk)


def test_a_contract_the_old_dates_overlapped_already_is_no_new_problem(tmp_path):
    c = _subject(**OLD)
    _contract(c.company, start=date(2026, 9, 1), end=date(2027, 3, 31))
    assert '[WOULD-APPLY]' in _outcome(tmp_path, _dates(c))


def test_a_2025_placeholder_is_not_redated(tmp_path):
    c = _subject(status='Active', start=date(2025, 1, 1), end=date(2025, 12, 31))
    out = _outcome(tmp_path, _dates(c))
    assert '[SKIPPED:placeholder_not_redated]' in out and 'create_successor' in out


def test_ending_a_running_term_needs_a_reason(tmp_path, bangkok):
    c = _subject(status='Active', **OLD)
    early = _dates(c, new={'start_date': '2026-04-01', 'end_date': '2026-11-30'})
    assert '[SKIPPED:term_still_running]' in _outcome(tmp_path, early)
    out, journal = _execute(tmp_path, _file(tmp_path, [{**early, 'running_term_reason': REASON}]))
    assert '[APPLIED]' in out and f'closed early: {REASON}' in out
    assert json.load(open(journal))['groups'][0]['ops'][0]['running_term_reason'] == REASON
    # A term that is over already may be corrected without one.
    d = _subject(**OLD)
    bangkok(date(2027, 5, 1))
    assert '[WOULD-APPLY]' in _outcome(tmp_path, _dates(d, new={'start_date': '2026-04-01', 'end_date': '2027-02-28'}))


def test_moving_the_start_of_a_live_contract_into_the_future(tmp_path):
    new = {'start_date': '2027-01-15', 'end_date': '2028-01-14'}
    live, sent = _subject(status='Active', **OLD), _subject(status='Sent', **OLD)
    assert '[WOULD-APPLY]' in _outcome(tmp_path, _dates(sent, new=new))
    assert '[SKIPPED:term_not_started]' in _outcome(tmp_path, _dates(live, new=new))
    assert '[NOT-YET]' in _outcome(tmp_path, {**_dates(live, new=new), 'not_before': '2027-01-15'})
    assert '[WOULD-APPLY]' in _outcome(tmp_path, {**_dates(live, new=new), 'early_start_reason': REASON})


def test_an_issued_contract_needs_the_statement_for_dates_too(tmp_path):
    c = _subject(status='Sent', **OLD)
    entry = _dates(c)
    del entry['issued_document']
    assert '[SKIPPED:issued_document_needs_reason]' in _outcome(tmp_path, entry)


def test_zone_links_stay_and_a_link_that_would_fall_out_refuses(tmp_path):
    c = _subject(**OLD)
    _, link = _zone_link(c)  # starts with the old term, open end
    out, _ = _execute(tmp_path, _file(tmp_path, [_dates(c)]))
    assert '[APPLIED]' in out and 'ATTENTION: 1 zone link(s) keep their own dates.' in out
    link.refresh_from_db()
    assert (link.start_date, link.end_date, link.is_active) == (OLD['start'], None, True)

    d = _subject(**OLD)
    _, ended = _zone_link(d)
    ContractZone.objects.filter(pk=ended.pk).update(end_date=date(2026, 5, 31), is_active=False)
    assert '[SKIPPED:zone_link_outside_term]' in _outcome(tmp_path, _dates(d))


def test_what_is_stored_elsewhere_is_named_and_not_changed(tmp_path):
    c = _subject(renewal_notice_sent=True, renewal_notice_date=date(2026, 12, 1), auto_renew=True,
                 lifecycle_effective_date=date(2026, 4, 20), **OLD)
    contact = Contact.objects.create(company=c.company, name='Fixture', email='a@example.com')
    SequenceEnrollment.objects.create(
        sequence=EmailSequence.objects.create(name='Fixture', created_by=User.objects.create_user('fixture-owner')),
        contact=contact, company=c.company,
        trigger_entity_type='contract', trigger_entity_id=str(c.pk))
    Task.objects.create(company=c.company, title='Call', related_contract=c)
    ContractRevenueEvent.objects.create(contract=c, event_type='new_contract', event_date=OLD['start'])
    Invoice.objects.create(company=c.company, contract=c, invoice_number='TEST-INV-1', issue_date=OLD['start'],
                           due_date=OLD['start'], amount=1, total_amount=1, service_period_start=OLD['start'],
                           service_period_end=OLD['end'])
    related = [SequenceEnrollment, Task, ContractRevenueEvent, Invoice]
    before = [list(m.objects.values()) for m in related]
    kept = c.lifecycle_effective_date
    out, _ = _execute(tmp_path, _file(tmp_path, [_dates(c)]))
    for words in ('a renewal notice is recorded (2026-12-01)', '1 open email sequence(s) or campaign(s)',
                  '1 open task(s) keep their due date', '1 revenue event(s) keep their date',
                  '1 invoice(s) have a service period outside the new term'):
        assert f'ATTENTION: {words}' in out
    assert '1 invoice(s) of this contract are not changed.' in out
    assert [list(m.objects.values()) for m in related] == before
    c.refresh_from_db()
    assert c.lifecycle_effective_date == kept and c.renewal_notice_sent and c.auto_renew and not mail.outbox


def test_renewal_length_that_no_longer_fits_is_named_or_set(tmp_path):
    c = _subject(renewal_period_months=3, start=date(2026, 11, 1), end=date(2027, 1, 31))
    year = {'start_date': '2026-11-01', 'end_date': '2027-10-31'}
    out = _outcome(tmp_path, _dates(c, new=year))
    assert 'ATTENTION: the new term is 12 month(s), but a renewal would get 3 month(s)' in out
    before = _state(c)
    out, journal = _execute(tmp_path, _file(tmp_path, [_dates(c, new={**year, 'renewal_period_months': 12})]))
    assert 'renewal period 3 -> 12 months' in out and 'a renewal would get' not in out
    c.refresh_from_db()
    assert c.renewal_period_months == 12
    _run('--revert', journal, '--execute')
    assert _state(c) == before


@pytest.mark.parametrize('text, stale', [
    ('from 1 April 2026', True), ('April 1st, 2026', True), ('01/04/2026', True), ('until 2027-03-31', True),
    ('31 Mar. 2027', True), ('since 1 April 2025', False), ('11 April 2026', False), ('until 30 June 2027', False)])
def test_custom_text_with_an_old_date(tmp_path, text, stale):
    c = _subject(custom_terms=text, **OLD)
    out = _outcome(tmp_path, _dates(c))
    assert ('[SKIPPED:custom_text_states_old_date]' in out) is stale
    assert '[WOULD-APPLY]' in _outcome(tmp_path, _dates(c, custom_text_checked='Describes the first year only'))


def test_companions_in_the_same_group_are_recognised_on_a_rerun(tmp_path):
    c = _subject(**OLD)
    common = {'class': 'V', 'group': 'V:1', 'contract_id': str(c.pk), 'expected': _expected(c), 'evidence': 'Fixture'}
    path = _file(tmp_path, [
        _dates(c, issued_document=ISSUED), {'op': 'add_note', 'text': 'Checked', **common},
        {'op': 'set_sent_date', 'expected_sent_date': None, 'sent_date': '2026-06-20', **common}])
    before = _state(c)
    out, journal = _execute(tmp_path, path)
    assert out.count('[APPLIED]') == 3
    assert _run('--file', path).count('[ALREADY-APPLIED]') == 3
    assert _run('--revert', journal, '--execute').count('[REVERTED]') == 3
    assert _state(c) == before


def test_no_revert_once_a_renewal_or_an_invoice_relies_on_the_new_dates(tmp_path):
    c = _subject(**OLD)
    _, journal = _execute(tmp_path, _file(tmp_path, [_dates(c)]))
    renewal = _contract(c.company, status='Draft', start=date(2027, 7, 1), end=date(2028, 6, 30), renewed_from=c)
    assert '[SKIPPED:changed_since_apply]' in _run('--revert', journal, '--execute')
    renewal.delete()
    invoice = Invoice.objects.create(company=c.company, contract=c, invoice_number='TEST-INV-1', issue_date=OLD['start'],
                                     due_date=OLD['start'], amount=1, total_amount=1)
    assert '[SKIPPED:invoiced_since_apply]' in _run('--revert', journal, '--execute')
    invoice.delete()
    assert '[REVERTED]' in _run('--revert', journal, '--execute')


@pytest.mark.parametrize('change, message', [
    ({'start_date': '2026-07-01'}, 'together'),
    ({'start_date': '2027-07-01', 'end_date': '2026-06-30'}, 'before start_date'),
    ({'start_date': '2026-04-01', 'end_date': '2027-03-31'}, 'equal the expected'),
    ({'start_date': '20260701', 'end_date': '2027-06-30'}, 'YYYY-MM-DD'),
    ({**NEW, 'end_date': None}, 'YYYY-MM-DD'),
    ({**NEW, 'renewal_period_months': 0}, 'from 1 to 120'),
    ({'currency': 'SGD'}, 'needs new_terms.currency, new_terms.tax_rate and expected_terms.tax_rate'),
])
def test_malformed_dates_and_currency(tmp_path, change, message):
    c = _subject(**OLD)
    with pytest.raises(CommandError, match=message):
        _outcome(tmp_path, _dates(c, new=change))


@pytest.mark.parametrize('key, value', [('running_term_reason', REASON), ('early_start_reason', REASON)])
def test_date_keys_without_new_dates_are_malformed(tmp_path, key, value):
    c = _subject(**OLD)
    with pytest.raises(CommandError, match='belongs to a change of the term dates'):
        _outcome(tmp_path, _entry(c, '300.00', '100.00', _all(c), **{key: value}))


# --- currency ------------------------------------------------------------------------------

def _to_currency(c, currency='SGD', rate='0.00', value='450.00', per_zone='150.00', rows=None, **extra):
    entry = _entry(c, value, per_zone, _all(c, price=per_zone) if rows is None else rows, **extra)
    entry['expected_terms']['tax_rate'] = str(c.tax_rate)
    entry['new_terms'].update(currency=currency, tax_rate=rate)
    return entry


@pytest.mark.parametrize('new_layout', [False, True])
def test_currency_value_tax_and_prices_change_together_and_come_back(tmp_path, settings, new_layout):
    settings.COMMERCIAL_DOCUMENT_V2_CONTRACT_LIVE = new_layout
    c = _subject(status='Active', currency='THB', **OLD)
    before = _state(c)
    path = _file(tmp_path, [_to_currency(c, issued_document=ISSUED)])
    out, journal = _execute(tmp_path, path)
    assert '[APPLIED]' in out and 'WARNING: tax rate' not in out
    assert 'currency THB -> SGD, tax rate 7.00% -> 0.00%; value THB 300.00 -> SGD 450.00' in out
    c.refresh_from_db()
    assert (c.currency, c.tax_rate, c.value, c.tax_amount, c.total_value, c.price_per_zone) == (
        'SGD', 0, 450, 0, 450, 150)
    assert (c.start_date, c.end_date) == (OLD['start'], OLD['end'])
    status, text = _pdf_text(c)
    assert status == 200 and '450.00' in text and 'THB' not in text
    assert '[ALREADY-APPLIED]' in _run('--file', path)
    assert '[REVERTED]' in _run('--revert', journal, '--execute')
    assert _state(c) == before


def test_same_numbers_in_another_currency_is_still_a_change(tmp_path):
    c = _subject(tax='0.00', **OLD)
    out, _ = _execute(tmp_path, _file(tmp_path, [_to_currency(c, value='300.00', per_zone='100.00')]))
    assert '[APPLIED]' in out
    c.refresh_from_db()
    assert (c.currency, c.value) == ('SGD', 300)


def test_an_unusual_tax_rate_is_taken_with_a_warning(tmp_path):
    c = _subject(tax='0.00', **OLD)
    assert 'WARNING: tax rate 0.00% is not the usual one for THB (7.00%)' in _outcome(tmp_path, _to_currency(c, 'THB'))
    out, _ = _execute(tmp_path, _file(tmp_path, [_to_currency(c, 'THB', '7.00')]))
    assert 'WARNING: tax rate' not in out
    c.refresh_from_db()
    assert (c.tax_amount, c.total_value) == (Decimal('31.50'), Decimal('481.50'))


def test_currency_refusals(tmp_path):
    c = _subject(**OLD)
    entry = _to_currency(c)
    wrong = json.loads(json.dumps(entry))
    wrong['expected_terms']['tax_rate'] = '0.00'
    assert '[SKIPPED:tax_rate_changed]' in _outcome(tmp_path, wrong)
    with pytest.raises(CommandError, match='every kept row must state its price'):
        _outcome(tmp_path, _to_currency(c, rows=_all(c)))
    with pytest.raises(CommandError, match='equals the expected one'):
        _outcome(tmp_path, _to_currency(c, 'USD'))
    assert '[SKIPPED:service_location_pricing_mismatch]' in _outcome(tmp_path, _to_currency(c, value='460.00'))

    invoice = Invoice.objects.create(company=c.company, contract=c, invoice_number='TEST-INV-1', issue_date=OLD['start'],
                                     due_date=OLD['start'], amount=1, total_amount=1, currency='USD')
    assert '[SKIPPED:invoices_in_other_currency]' in _outcome(tmp_path, entry)
    Invoice.objects.filter(pk=invoice.pk).update(currency='SGD')
    assert '[WOULD-APPLY]' in _outcome(tmp_path, entry)


@pytest.mark.parametrize('text, stale', [('Fees in USD', True), ('US$ 5 per day', True), ('Fees in SGD', False)])
def test_custom_text_that_names_the_old_currency(tmp_path, text, stale):
    c = _subject(custom_terms=text, **OLD)
    assert ('[SKIPPED:custom_text_states_old_currency]' in _outcome(tmp_path, _to_currency(c))) is stale


def test_a_removed_row_and_dates_and_currency_in_one_entry(tmp_path):
    c = _subject(**OLD)
    before = _state(c)
    rows = _all(c, price='150.00')
    entry = _to_currency(c, value='300.00', rows=rows[:2], remove_location_ids=[rows[2]['id']])
    entry['new_terms'].update(NEW)
    out, journal = _execute(tmp_path, _file(tmp_path, [entry]))
    assert '[APPLIED]' in out and ContractServiceLocation.objects.filter(contract=c).count() == 2
    assert _term(c)[0] == date(2026, 7, 1) and c.currency == 'SGD'
    _run('--revert', journal, '--execute')
    assert _state(c) == before

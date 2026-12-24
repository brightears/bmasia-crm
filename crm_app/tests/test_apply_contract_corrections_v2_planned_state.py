"""apply_contract_corrections v2: new term dates judged on the planned state of the whole group,
overlaps that grow, what blocks a revert, and the issuer after a change of currency.

All data is synthetic. "Today" is 25 December 2026.
"""
from datetime import date

import pytest
from django.core.management.base import CommandError

from crm_app.models import Contract, ContractRevenueEvent, ContractZone
from crm_app.tests.test_apply_contract_corrections_v2 import (
    _company, _contract, _create, _execute, _expected, _file, _link, _run, _zone_link,
)
from crm_app.tests.test_apply_contract_corrections_v2_change_terms import ISSUED, _pdf_text, _state, _subject
from crm_app.tests.test_apply_contract_corrections_v2_term_dates import (  # noqa: F401 (bangkok is a fixture)
    NEW, OLD, _dates, _outcome, _term, _to_currency, bangkok,
)

EARLIER = dict(start=date(2025, 4, 1), end=date(2026, 2, 28))


def _named(contract):
    return [{'contract_id': str(contract.pk), 'expected': _expected(contract)}]


def _placeholder(company):
    return _contract(company, status='Expired', start=date(2025, 1, 1), end=date(2025, 12, 31))


# --- the planned state of the group ----------------------------------------------------------

def test_a_new_term_and_a_redated_contract_of_one_group_may_not_overlap(tmp_path):
    c = _subject(**EARLIER)
    created = _create(_placeholder(c.company), group='V:1', cls='V')  # March 2026 to February 2027
    out, _ = _execute(tmp_path, _file(tmp_path, [_dates(c), created]))
    assert out.count('[SKIPPED:overlapping_contract]') == 2 and '2026-07-01..2027-06-30' in out
    assert _term(c) == (EARLIER['start'], EARLIER['end']) and c.company.contracts.count() == 2

    # Named as a separate subscription, the pair is applied, and judged on the new dates.
    out, _ = _execute(tmp_path, _file(tmp_path, [_dates(c), {**created, 'overlap_allowed': _named(c)}]), 'b.json')
    assert out.count('[APPLIED]') == 2
    assert f'overlap allowed with {c.contract_number} (Draft 2026-07-01..2027-06-30)' in out


def test_a_redated_contract_that_makes_room_for_the_new_term(tmp_path):
    c = _subject(start=date(2026, 3, 1), end=date(2027, 2, 28))
    created = _create(_placeholder(c.company), group='V:1', cls='V')
    move = _dates(c, new={'start_date': '2027-03-01', 'end_date': '2028-02-29'})
    before = _state(c)
    out, journal = _execute(tmp_path, _file(tmp_path, [move, created]))
    assert out.count('[APPLIED]') == 2
    assert _run('--revert', journal, '--execute').count('[REVERTED]') == 2  # the pair is undone together
    assert _state(c) == before


def test_two_redated_contracts_are_judged_on_their_new_dates(tmp_path):
    a = _subject(**EARLIER)
    b = _contract(a.company, status='Draft', start=date(2024, 4, 1), end=date(2025, 3, 31),
                  contract_number='', price_per_zone=None)
    to = lambda c, start, end, **x: _dates(c, new={'start_date': start, 'end_date': end}, **x)  # noqa: E731
    plain = dict(value='1200.00', per_zone=None, rows=[])
    clash = [_dates(a), to(b, '2027-06-30', '2028-06-29', **plain)]
    assert _outcome(tmp_path, clash).count('[SKIPPED:overlapping_contract]') == 2
    fits = [_dates(a), to(b, '2027-07-01', '2028-06-30', **plain)]
    assert _outcome(tmp_path, fits).count('[WOULD-APPLY]') == 2
    # B moves into the months A leaves in the same step.
    swap = [_dates(a), to(b, '2025-04-01', '2026-02-28', **plain)]
    out, journal = _execute(tmp_path, _file(tmp_path, swap))
    assert out.count('[APPLIED]') == 2
    assert _run('--revert', journal, '--execute').count('[REVERTED]') == 2


def test_a_redated_contract_and_a_new_term_of_its_twin_company(tmp_path):
    c, twin = _subject(**EARLIER), _company()
    entries = [_dates(c, twin_company_ids=[str(twin.pk)]), _create(_placeholder(twin), group='V:1', cls='V')]
    assert _outcome(tmp_path, entries).count('[SKIPPED:planned_terms_overlap]') == 2
    assert _outcome(tmp_path, [_dates(c), entries[1]]).count('[WOULD-APPLY]') == 2  # nothing says they are one client


def test_twin_companies_of_a_date_change(tmp_path):
    c, twin = _subject(**OLD), _company()
    _contract(twin, start=date(2027, 5, 1), end=date(2028, 4, 30))
    assert '[SKIPPED:overlapping_contract]' in _outcome(tmp_path, _dates(c, twin_company_ids=[str(twin.pk)]))
    assert '[SKIPPED:company_is_own_twin]' in _outcome(tmp_path, _dates(c, twin_company_ids=[str(c.company_id)]))
    assert '[SKIPPED:missing_twin_company]' in _outcome(tmp_path, _dates(c, twin_company_ids=[str(c.pk)]))


def test_a_link_made_in_the_group_counts(tmp_path):
    c = _subject(**EARLIER)
    later = _contract(c.company, start=date(2027, 1, 1), end=date(2027, 12, 31))
    link = _link(later, c, group='V:1', cls='V')
    out = _outcome(tmp_path, [_dates(c, overlap_allowed=_named(later)), link])
    assert out.count('[SKIPPED:overlaps_linked_term]') == 2 and f'renewed by {later.contract_number}' in out


# --- an overlap that was there before ----------------------------------------------------------

def test_an_overlap_that_grows_must_be_named(tmp_path):
    c = _subject(**OLD)
    other = _contract(c.company, start=date(2027, 3, 31), end=date(2028, 3, 30))  # one shared day
    longer = {'start_date': '2026-04-01', 'end_date': '2028-03-31'}
    out = _outcome(tmp_path, _dates(c, new=longer))
    assert '[SKIPPED:overlapping_contract]' in out and other.contract_number in out
    out = _outcome(tmp_path, _dates(c, new=longer, overlap_allowed=_named(other)))
    assert '[WOULD-APPLY]' in out
    assert (f'ATTENTION: the overlap with {other.contract_number} (Active) changes from 2027-03-31..2027-03-31 '
            f'to 2027-03-31..2028-03-30.') in out


def test_an_overlap_that_stays_or_shrinks_is_only_mentioned(tmp_path):
    c = _subject(**OLD)
    other = _contract(c.company, start=date(2026, 3, 1), end=date(2026, 9, 30))
    out = _outcome(tmp_path, _dates(c))
    assert '[WOULD-APPLY]' in out
    assert f'the overlap with {other.contract_number} (Active) changes from 2026-04-01..2026-09-30' in out
    out = _outcome(tmp_path, _dates(c, new={'start_date': '2026-04-01', 'end_date': '2027-04-30'}))
    assert '[WOULD-APPLY]' in out and 'stays: 2026-04-01..2026-09-30.' in out


def test_overlaps_at_a_second_record_of_the_client_are_mentioned(tmp_path):
    c, second, stranger = _subject(**OLD), _company(), _company()
    type(second).objects.filter(pk=second.pk).update(legal_entity_name=c.company.name.upper())
    other = _contract(second, start=date(2027, 1, 1), end=date(2027, 12, 31))
    unrelated = _contract(stranger, start=date(2027, 1, 1), end=date(2027, 12, 31))
    out = _outcome(tmp_path, _dates(c))
    assert '[WOULD-APPLY]' in out and 'another company record with the same name or legal name' in out
    assert other.contract_number in out and unrelated.contract_number not in out


# --- re-run and revert ----------------------------------------------------------------------------

def test_a_contract_cancelled_since_is_not_already_applied(tmp_path):
    c = _subject(**OLD)
    path = _file(tmp_path, [_dates(c)])
    _execute(tmp_path, path)
    Contract.objects.filter(pk=c.pk).update(status='Cancelled')
    out = _run('--file', path)
    assert '[SKIPPED:status_changed]' in out and 'is Cancelled now' in out
    Contract.objects.filter(pk=c.pk).update(status='Active')
    assert '[ALREADY-APPLIED]' in _run('--file', path)


@pytest.mark.parametrize('start, end, blocked', [
    (date(2026, 1, 1), date(2026, 5, 31), True),    # takes April and May, which the old dates would claim again
    (date(2026, 7, 1), date(2027, 6, 30), False),   # only days the new dates hold too
    (date(2025, 4, 1), date(2026, 3, 31), False),
])
def test_no_revert_into_months_taken_since(tmp_path, start, end, blocked):
    c = _subject(**OLD)
    _, journal = _execute(tmp_path, _file(tmp_path, [_dates(c)]))
    _contract(c.company, start=start, end=end)
    out = _run('--revert', journal)
    assert ('[SKIPPED:changed_since_apply]' in out) is blocked and ('[WOULD-REVERT]' in out) is not blocked


def test_an_overlap_from_before_the_run_does_not_block_the_revert_unless_it_grew(tmp_path):
    c = _subject(**OLD)
    other = _contract(c.company, start=date(2026, 1, 1), end=date(2026, 4, 30))
    _, journal = _execute(tmp_path, _file(tmp_path, [_dates(c)]))
    assert '[WOULD-REVERT]' in _run('--revert', journal)
    Contract.objects.filter(pk=other.pk).update(end_date=date(2026, 6, 30))
    assert '[SKIPPED:changed_since_apply]' in _run('--revert', journal)


@pytest.mark.parametrize('linked_on, blocked', [(date(2027, 5, 1), True), (date(2027, 1, 1), False)])
def test_no_revert_once_a_zone_was_linked_after_the_old_end(tmp_path, linked_on, blocked):
    c = _subject(**OLD)
    _, early = _zone_link(c)
    ContractZone.objects.filter(pk=early.pk).update(start_date=date(2027, 4, 15))  # known at the run: no obstacle
    _, journal = _execute(tmp_path, _file(tmp_path, [_dates(c)]))
    _, link = _zone_link(c)
    ContractZone.objects.filter(pk=link.pk).update(start_date=linked_on)
    out = _run('--revert', journal)
    assert ('[SKIPPED:changed_since_apply]' in out) is blocked and ('[WOULD-REVERT]' in out) is not blocked


# --- currency ---------------------------------------------------------------------------------------

@pytest.mark.parametrize('entity, bank, other_bank, unusual', [
    ('BMAsia Limited', 'HSBC', 'TMB', True), ('BMAsia (Thailand) Co., Ltd.', 'TMB', 'HSBC', False)])
@pytest.mark.parametrize('own_entity', [False, True])
def test_the_pdf_keeps_the_issuer_and_its_bank_after_a_change_to_thb(
        tmp_path, entity, bank, other_bank, unusual, own_entity):
    c = _subject(tax='0.00', status='Active', **OLD)
    wrong = 'BMAsia Limited' if unusual is False else 'BMAsia (Thailand) Co., Ltd.'
    type(c.company).objects.filter(pk=c.company_id).update(billing_entity=wrong if own_entity else entity)
    if own_entity:  # the contract's own issuer beats the company's
        Contract.objects.filter(pk=c.pk).update(billing_entity=entity)
    ContractRevenueEvent.objects.create(contract=c, event_type='new_contract', event_date=OLD['start'])
    out, _ = _execute(tmp_path, _file(tmp_path, [_to_currency(c, 'THB', '7.00', issued_document=ISSUED)]))
    assert '[APPLIED]' in out and '1 revenue event(s) keep their amounts in USD' in out
    assert f'issuer, tax id and bank details of {entity}' in out
    assert ('THB is not usual for this issuer' in out) is unusual
    status, text = _pdf_text(Contract.objects.get(pk=c.pk))
    assert status == 200 and entity in text and bank in text and other_bank not in text
    assert 'THB 450.00' in text and '481.50' in text and '7% VAT' in text


def test_no_currency_change_without_an_issuer(tmp_path):
    c = _subject(**OLD)
    type(c.company).objects.filter(pk=c.company_id).update(billing_entity='')
    assert '[SKIPPED:billing_entity_unresolved]' in _outcome(tmp_path, _to_currency(c))


# --- a placeholder at a second company record ----------------------------------------------------------

def _expire(c, covered_by=None):
    entry = {'op': 'mark_expired', 'class': 'T', 'group': 'T:1', 'contract_id': str(c.pk), 'expected': _expected(c),
             'evidence': 'Fixture'}
    return {**entry, 'covered_by_company_id': str(covered_by)} if covered_by else entry


def test_a_placeholder_is_closed_only_while_the_client_has_a_running_term(tmp_path):
    main = _company()
    c = _contract(_company(), start=date(2025, 1, 1), end=date(2025, 12, 31))
    term = _contract(main, status='Sent', start=date(2026, 6, 1), end=date(2027, 5, 31))
    _contract(main, start=date(2025, 6, 1), end=date(2026, 5, 31))  # Active, but over
    path = _file(tmp_path, [_expire(c, main.pk)])
    assert '[SKIPPED:no_running_term_at_other_company]' in _run('--file', path)
    assert '[WOULD-APPLY]' in _outcome(tmp_path, _expire(c))  # the key is optional
    Contract.objects.filter(pk=term.pk).update(status='Active')
    path = _file(tmp_path, [_expire(c, main.pk)])
    out, _ = _execute(tmp_path, path)
    assert '[APPLIED]' in out and f'the running term is {term.contract_number}' in out
    assert '[ALREADY-APPLIED]' in _run('--file', path)


def test_the_covering_company_is_another_one(tmp_path):
    c = _contract(_company(), start=date(2025, 1, 1), end=date(2025, 12, 31))
    assert '[SKIPPED:covered_by_own_company]' in _outcome(tmp_path, _expire(c, c.company_id))
    with pytest.raises(CommandError, match='covered_by_company_id'):
        _outcome(tmp_path, _expire(c, 'x'))

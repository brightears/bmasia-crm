"""apply_contract_corrections: not_before dates and terms that are still running (formats v1 and v2).

All data is synthetic. "Today" is set per test with the ``bangkok`` fixture.
"""
import json
from datetime import date

import pytest
from django.core.management.base import CommandError

from crm_app.management.commands import apply_contract_corrections as cmd
from crm_app.models import AuditLog, Contract, Invoice
from crm_app.services import contract_corrections_v2 as v2
from crm_app.tests import test_apply_contract_corrections as v1_helpers
from crm_app.tests.test_apply_contract_corrections_v2 import (
    _audits, _cancel, _company, _contract, _create, _execute, _expected, _file, _link, _renewed, _run, _status,
    _zone_link,
)

START, END = date(2026, 1, 1), date(2026, 12, 31)
NEXT = date(2027, 1, 1)
REASON = 'Client closed the venue; termination agreed'


@pytest.fixture
def bangkok(monkeypatch):
    def set_day(day):
        monkeypatch.setattr(cmd, 'business_today', lambda: day)
        monkeypatch.setattr(v2, 'business_today', lambda: day)
    set_day(date(2026, 12, 24))
    return set_day


def _running(**extra):
    return _contract(extra.pop('company', None) or _company(), start=START, end=END, **extra)


def _v2_file(tmp_path, entries, name='v2.json', **top):
    path = tmp_path / name
    path.write_text(json.dumps({'format': v2.FILE_FORMAT_V2, **top, 'entries': entries}))
    return str(path)


def _v1_pair():
    old = _running()
    new = _contract(old.company, status='Sent', start=NEXT, end=date(2027, 12, 31), renewed_from=old)
    return old, new


def _v1_file(tmp_path, entries, name='v1.json', **top):
    path = tmp_path / name
    path.write_text(json.dumps({'format': cmd.FILE_FORMAT, **top, 'entries': entries}))
    return str(path)


# --- not_before ------------------------------------------------------------------------

def test_v2_dry_run_says_not_yet_and_execute_skips(tmp_path, bangkok):
    c = _running()
    path = _file(tmp_path, [{**_cancel(c), 'not_before': '2027-01-01'}])
    out = _run('--file', path)
    assert f'[NOT-YET] D mark_cancelled {c.pk} {c.contract_number}: not yet, from 2027-01-01; then: Active -> Cancelled' in out
    assert 'total: not_yet=1' in out and 're-run with --execute' not in out
    assert 'run this file again on or after 2027-01-01' in out

    out, journal = _execute(tmp_path, path)
    assert '[NOT-YET]' in out and 'applied=' not in out
    assert _status(c) == 'Active' and not _audits().exists()
    assert json.load(open(journal))['groups'] == []


def test_v2_runs_on_the_day_itself_and_rerun_is_already_applied(tmp_path, bangkok):
    c = _running()
    path = _file(tmp_path, [{**_cancel(c), 'not_before': '2027-01-01'}])
    bangkok(date(2027, 1, 1))
    out, _ = _execute(tmp_path, path)
    assert '[APPLIED]' in out and _status(c) == 'Cancelled'
    bangkok(date(2026, 12, 24))  # an applied group is never "not yet"
    assert '[ALREADY-APPLIED]' in _run('--file', path)


def test_the_later_of_file_and_entry_date_counts(tmp_path, bangkok):
    a, b = _running(), _running()
    path = _v2_file(tmp_path, [{**_cancel(a, 'D:1'), 'not_before': '2027-02-01'},
                               {**_cancel(b, 'D:2'), 'not_before': '2026-12-01'}], not_before='2027-01-01')
    out = _run('--file', path)
    assert 'not yet, from 2027-02-01' in out and 'not yet, from 2027-01-01' in out
    assert 'on or after 2027-01-01, 2027-02-01' in out
    bangkok(date(2027, 1, 2))
    out, _ = _execute(tmp_path, path)
    assert (_status(a), _status(b)) == ('Active', 'Cancelled')
    assert 'applied=1 not_yet=1' in out


def test_a_group_waits_for_its_latest_entry(tmp_path, bangkok):
    old = _running()
    new = _contract(old.company, status='Active', start=NEXT, end=date(2027, 12, 31))
    path = _file(tmp_path, [_link(new, old), {**_renewed(old, new), 'not_before': '2027-01-01'}])
    out, _ = _execute(tmp_path, path)
    assert out.count('[NOT-YET]') == 2
    new.refresh_from_db()
    assert new.renewed_from_id is None and _status(old) == 'Active'
    bangkok(NEXT)
    out, _ = _execute(tmp_path, path, 'second.json')
    assert out.count('[APPLIED]') == 2 and _status(old) == 'Renewed'


def test_a_waiting_group_names_a_problem_it_already_has(tmp_path, bangkok):
    c = _running()
    path = _file(tmp_path, [{**_cancel(c), 'not_before': '2027-01-01'}])
    Contract.objects.filter(pk=c.pk).update(status='Expired')
    out = _run('--file', path)
    assert '[NOT-YET:status_changed]' in out
    assert 'not yet, from 2027-01-01; on today\'s data it would be refused (status_changed)' in out
    assert 'not_yet:status_changed=1' in out


def test_a_date_inside_the_running_term_is_named_in_advance(tmp_path, bangkok):
    c = _running()
    out = _run('--file', _file(tmp_path, [{**_cancel(c), 'not_before': '2026-12-31'}]))
    assert '[NOT-YET:term_still_running]' in out


@pytest.mark.parametrize('level', ['file', 'entry'])
def test_v1_pair_waits_and_then_runs(tmp_path, bangkok, level):
    old, new = _v1_pair()
    entries = v1_helpers._b(old, new)
    top = {}
    if level == 'file':
        top = {'not_before': '2027-01-01'}
    else:
        entries[0]['not_before'] = '2027-01-01'  # one member is enough: the pair is one group
    path = _v1_file(tmp_path, entries, **top)
    out, journal = _execute(tmp_path, path)
    assert out.count('[NOT-YET]') == 2 and 'B: not_yet=2' in out
    assert (_status(old), _status(new)) == ('Active', 'Sent')
    assert json.load(open(journal))['groups'] == [] and not AuditLog.objects.filter(model_name='Contract').exists()
    bangkok(NEXT)
    out, journal = _execute(tmp_path, path, 'second.json')
    assert out.count('[APPLIED]') == 2 and (_status(old), _status(new)) == ('Renewed', 'Active')
    _run('--revert', journal, '--execute')
    assert (_status(old), _status(new)) == ('Active', 'Sent')


@pytest.mark.parametrize('value', ['2027-1-1', '20270101', None, 20270101, '2027-02-30', ''])
def test_malformed_not_before_stops_the_command(tmp_path, bangkok, value):
    c = _running()
    old, new = _v1_pair()
    for path in (_file(tmp_path, [{**_cancel(c), 'not_before': value}]),
                 _v2_file(tmp_path, [_cancel(c)], 'top.json', not_before=value),
                 _v1_file(tmp_path, v1_helpers._b(old, new), not_before=value)):
        with pytest.raises(CommandError, match='not_before'):
            _run('--file', path)


def test_today_is_the_bangkok_date():
    from crm_app import dates
    assert cmd.business_today is dates.business_today and v2.business_today is dates.business_today


# --- a term that is still running ----------------------------------------------------------

def _closing_entries(kind, reason=None):
    old = _running()
    extra = {'running_term_reason': reason} if reason else {}
    if kind == 'mark_cancelled':
        return old, [{**_cancel(old), **extra}]
    if kind == 'mark_renewed':
        new = _contract(old.company, start=date(2026, 6, 1), end=date(2027, 5, 31), renewed_from=old)
        return old, [{**_renewed(old, new), **extra}]
    return old, [{**_create(old, start_date='2027-01-01', end_date='2027-12-31'), **extra}]


@pytest.mark.parametrize('kind', v2.CLOSING_OPS)
def test_v2_refuses_to_close_a_running_term_without_a_reason(tmp_path, bangkok, kind):
    old, entries = _closing_entries(kind)
    out, journal = _execute(tmp_path, _file(tmp_path, entries))
    assert '[SKIPPED:term_still_running]' in out and _status(old) == 'Active'
    assert json.load(open(journal))['groups'] == []


@pytest.mark.parametrize('kind', v2.CLOSING_OPS)
def test_v2_closes_a_running_term_with_a_reason_and_keeps_it(tmp_path, bangkok, kind):
    old, entries = _closing_entries(kind, REASON)
    path = _file(tmp_path, entries)
    assert f'TERM STILL RUNNING (ends 2026-12-31), closed early: {REASON}' in _run('--file', path)
    out, journal = _execute(tmp_path, path)
    assert '[APPLIED]' in out and _status(old) in ('Cancelled', 'Renewed')
    assert json.load(open(journal))['groups'][0]['ops'][0]['running_term_reason'] == REASON
    assert _audits(old.pk).get().additional_data['running_term_reason'] == REASON
    _run('--revert', journal, '--execute')
    assert _status(old) == 'Active'


@pytest.mark.parametrize('day, refused', [(date(2026, 12, 31), True), (date(2027, 1, 1), False)])
def test_the_last_day_still_counts_as_running(tmp_path, bangkok, day, refused):
    c = _running()
    path = _file(tmp_path, [_cancel(c)])
    bangkok(day)
    assert ('[SKIPPED:term_still_running]' in _run('--file', path)) is refused


def test_an_open_ended_contract_counts_as_running(tmp_path, bangkok):
    c = _running()
    Contract.objects.filter(pk=c.pk).update(end_date=None)
    assert '[SKIPPED:term_still_running]' in _run('--file', _file(tmp_path, [_cancel(c)]))


@pytest.mark.parametrize('status', ['Draft', 'Sent'])
def test_an_offer_nobody_agreed_to_is_cancelled_without_a_reason(tmp_path, bangkok, status):
    c = _running(status=status)
    path = _file(tmp_path, [_cancel(c)])
    assert 'never concluded (no signature, active zone or invoice), dates run to 2026-12-31' in _run('--file', path)
    out, _ = _execute(tmp_path, path)
    assert '[APPLIED]' in out and _status(c) == 'Cancelled'


@pytest.mark.parametrize('sign', ['signed', 'zone', 'invoice'])
def test_a_sent_contract_the_customer_agreed_to_needs_a_reason(tmp_path, bangkok, sign):
    c = _running(status='Sent', signed_date=date(2025, 12, 1) if sign == 'signed' else None)
    if sign == 'zone':
        _zone_link(c)
    if sign == 'invoice':
        Invoice.objects.create(company=c.company, contract=c, invoice_number='TEST-INV-1', issue_date=START,
                               due_date=START, amount=1, total_amount=1)
    assert '[SKIPPED:term_still_running]' in _run('--file', _file(tmp_path, [_cancel(c)]))


@pytest.mark.parametrize('shape', ['A', 'B'])
def test_v1_refuses_a_running_old_term_without_a_reason(tmp_path, bangkok, shape):
    old, new = _v1_pair()
    if shape == 'A':
        Contract.objects.filter(pk=new.pk).update(status='Active')
        entries = v1_helpers._a(old)
    else:
        entries = v1_helpers._b(old, new)
    path = _v1_file(tmp_path, entries)
    out, _ = _execute(tmp_path, path)
    assert '[SKIPPED:term_still_running]' in out and _status(old) == 'Active'

    entries[-1]['running_term_reason'] = REASON
    out, journal = _execute(tmp_path, _v1_file(tmp_path, entries, 'reason.json'), 'reason-journal.json')
    assert '[SKIPPED' not in out and _status(old) == 'Renewed'
    rows = json.load(open(journal))['groups'][0]['contracts']
    assert [r.get('running_term_reason') for r in rows][-1] == REASON
    assert _audits(old.pk).get().additional_data['running_term_reason'] == REASON
    _run('--revert', journal, '--execute')
    assert _status(old) == 'Active'


def test_reason_is_only_accepted_where_a_contract_is_closed(tmp_path, bangkok):
    old, new = _v1_pair()
    entries = v1_helpers._b(old, new)
    entries[0]['running_term_reason'] = REASON
    with pytest.raises(CommandError, match='Renewed targets only'):
        _run('--file', _v1_file(tmp_path, entries))
    with pytest.raises(CommandError, match='unknown keys'):
        _run('--file', _file(tmp_path, [{**_link(new, old), 'running_term_reason': REASON}]))
    with pytest.raises(CommandError, match='running_term_reason'):
        _run('--file', _file(tmp_path, [{**_cancel(old), 'running_term_reason': ' '}]))


def test_other_refusals_keep_their_name(tmp_path, bangkok):
    old = _running()
    _contract(old.company, status='Draft', start=NEXT, end=date(2027, 12, 31), renewed_from=old)
    out = _run('--file', _file(tmp_path, [_create(old, start_date='2027-01-01', end_date='2027-12-31')]))
    assert '[SKIPPED:open_renewal_exists]' in out
    assert _expected(old)['status'] == 'Active'

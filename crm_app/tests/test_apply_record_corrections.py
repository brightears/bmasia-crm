"""apply_record_corrections: dry run, execute, every refusal, sealing, journal and undo.

All data is invented; no test relies on primary-key values.
"""
import json
import uuid
from datetime import date
from functools import partial
from decimal import Decimal
from io import StringIO
from itertools import count

import pytest
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.db.models.signals import post_delete, post_save, pre_delete, pre_save
from django.test.utils import CaptureQueriesContext

from crm_app.models import (
    AuditLog, ClientTechDetail, Company, Contact, Contract, ContractZone, EmailLog, Opportunity,
    Quote, Task, User, Zone,
)
from crm_app.services import record_corrections as rc
from crm_app.services import record_corrections_seal as seal

_numbers = count(1)
SECRET_ID = '555 123 987'
OLD_ID = '777 000 111'
HAS_SALES_FIELDS = any(f.name == 'duplicate_of' for f in Opportunity._meta.get_fields())
needs_sales_fields = pytest.mark.skipif(not HAS_SALES_FIELDS, reason='arrives with the sales overview change')


@pytest.fixture(autouse=True)
def _secret_key(settings, monkeypatch):
    settings.SECRET_KEY = 'fixture-secret-for-record-corrections'
    monkeypatch.delenv('RENDER', raising=False)


# --- fixtures -----------------------------------------------------------------------------------

def _company(**extra):
    return Company.objects.create(name=f'Fixture venue {next(_numbers)}', **extra)


def _contact(company, **extra):
    n = next(_numbers)
    return Contact.objects.create(company=company, **{'name': f'Person {n}', 'email': f'p{n}@example.test', **extra})


def _opportunity(company=None, **extra):
    return Opportunity.objects.create(
        company=company or _company(), **{'name': f'Deal {next(_numbers)}', 'stage': 'Contacted', **extra})


def _quote(opportunity, **extra):
    return Quote.objects.create(**{
        'company': opportunity.company, 'opportunity': opportunity, 'quote_number': f'TEST-Q-{next(_numbers)}',
        'valid_from': date(2026, 1, 1), 'valid_until': date(2026, 2, 1), **extra})


def _contract(company, **extra):
    return Contract.objects.create(**{
        'company': company, 'contract_number': f'TEST-RC-{next(_numbers):05d}', 'status': 'Active',
        'start_date': date(2026, 1, 1), 'end_date': date(2026, 12, 31), 'value': Decimal('100.00'),
        'currency': 'USD', **extra})


def _zone(company, **extra):
    return Zone.objects.create(company=company, **{'name': f'Zone {next(_numbers)}', 'status': 'online', **extra})


def _entry(op, group='g1', **extra):
    return {'op': op, 'group': group, 'evidence': 'Fixture register, row 1', **extra}


def _set(model, record, group='g1', **changes):
    return _entry('set_fields', group, model=model, record_id=str(record.pk),
                  changes=[{'field': k, 'expected': v[0], 'new': v[1]} for k, v in changes.items()])


def _figures(company, group='g1', synced='2026-12-24', **changes):
    """set_fields on contracted figures, with the date the CRM keeps for them."""
    return _set('company', company, group, contracted_synced_at=['', synced], **changes)


def _new_contact(company, group='g1', replaces=None, **contact):
    e = _entry('create_contact', group, company_id=str(company.pk), contact={
        'name': 'New Person', 'email': 'new.person@example.test', 'contact_type': 'Billing', **contact})
    if replaces:
        e['replaces_primary_id'] = str(replaces.pk)
    return e


def _bounce(contact, group='g1', **extra):
    return _entry('deactivate_contact', group, contact_id=str(contact.pk), expected_email=contact.email,
                  note='Set inactive 2026-12-25: mail bounced.', **extra)


def _link(contract, zone, group='g1', **expected):
    return _entry('link_zone', group, contract_id=str(contract.pk), zone_id=str(zone.pk), expected={
        'status': contract.status, 'start_date': contract.start_date.isoformat(),
        'end_date': contract.end_date.isoformat(), **expected})


def _won(company, group='g1', **extra):
    return _entry('create_opportunity', group, company_id=str(company.pk), opportunity={
        'name': 'Fixture won deal', 'stage': 'Won', 'expected_value': '290.00',
        'actual_close_date': '2026-02-28', **extra})


def _duplicate(row, kept, group='g1', quotes=(), stage='Contacted'):
    return _entry('mark_duplicate', group, opportunity_id=str(row.pk), kept_id=str(kept.pk),
                  expected={'stage': stage, 'lost_reason': ''}, actual_close_date='2026-12-25',
                  quote_ids=[str(q.pk) for q in quotes])


def _data(*entries, label='fixture'):
    return {'format': rc.FILE_FORMAT, 'list': label, 'entries': list(entries)}


def _file(tmp_path, *entries, sealed=False):
    data = _data(*entries)
    path = tmp_path / f'list-{next(_numbers)}.json'
    path.write_text(json.dumps(seal.seal(data) if sealed else data), encoding='utf-8')
    return str(path)


def _run(*args):
    out = StringIO()
    call_command('apply_record_corrections', *args, stdout=out)
    return out.getvalue()


def _plan(out):
    return out.strip().splitlines()[-1].removeprefix('plan ')


def _batch(out):
    return out.split('batch ')[1][:36]


def _execute(path, *args):
    return _run('--file', path, '--execute', '--plan', _plan(_run('--file', path)), *args)


def _apply(tmp_path, *entries):
    return _execute(_file(tmp_path, *entries))


def _undo(batch):
    return _run('--revert', batch, '--execute', '--plan', _plan(_run('--revert', batch)))


def _writes(queries):
    return [q['sql'] for q in queries if q['sql'].lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE'))]


def _audits(**extra):
    return AuditLog.objects.filter(additional_data__command=rc.COMMAND, **extra)


# --- dry run and plan hash ------------------------------------------------------------------------

def test_dry_run_is_the_default_shows_the_change_and_writes_nothing(tmp_path):
    company = _company(contracted_zone_count=2)
    path = _file(tmp_path, _figures(company, contracted_zone_count=['2', '4'], tax_id=['', '0101']))
    with CaptureQueriesContext(connection) as queries:
        out = _run('--file', path)
    assert '[WOULD-APPLY] g1' in out
    assert 'contracted_zone_count 2 -> 4; tax_id [blank] -> [value not shown]' in out
    assert '0101' not in out
    assert _writes(queries.captured_queries) == []
    company.refresh_from_db()
    assert (company.contracted_zone_count, company.tax_id) == (2, '')
    assert not _audits().exists()


def test_execute_needs_the_hash_of_the_dry_run(tmp_path):
    path = _file(tmp_path, _set('company', _company(), industry=['', 'Hotels']))
    with pytest.raises(CommandError, match='go together'):
        _run('--file', path, '--execute')
    with pytest.raises(CommandError, match='go together'):
        _run('--file', path, '--plan', 'a' * 64)
    with pytest.raises(CommandError, match='64-character'):
        _run('--file', path, '--execute', '--plan', 'abc')
    with pytest.raises(CommandError, match='STOPPED'):
        _run('--file', path, '--execute', '--plan', 'a' * 64)
    assert not _audits().exists()


def test_any_edit_of_a_record_since_the_dry_run_stops_the_run_before_the_first_write(tmp_path):
    first, second = _company(), _company()
    path = _file(tmp_path, _set('company', first, 'a', industry=['', 'Hotels']),
                 _set('company', second, 'b', industry=['', 'Bars']))
    plan = _plan(_run('--file', path))
    second.phone = '1'
    second.save()  # another field than the one in the list
    with pytest.raises(CommandError, match='Nothing was written'):
        _run('--file', path, '--execute', '--plan', plan)
    first.refresh_from_db()
    assert first.industry == ''


def test_a_changed_file_does_not_run_under_the_old_hash(tmp_path):
    company = _company()
    plan = _plan(_run('--file', _file(tmp_path, _set('company', company, industry=['', 'Hotels']))))
    with pytest.raises(CommandError, match='STOPPED'):
        _run('--file', _file(tmp_path, _set('company', company, industry=['', 'Bars'])), '--execute', '--plan', plan)


def test_a_change_between_two_groups_stops_the_rest_and_keeps_what_was_done(tmp_path, monkeypatch):
    first, second = _company(), _company()
    path = _file(tmp_path, _set('company', first, 'a', industry=['', 'Hotels']),
                 _set('company', second, 'b', industry=['', 'Bars']))
    plan, real = _plan(_run('--file', path)), rc._write

    def write_then_edit(change, meta, actor):
        pk = real(change, meta, actor)
        Company.objects.filter(pk=second.pk).update(industry='Spas')  # somebody edits the second record
        return pk
    monkeypatch.setattr(rc, '_write', write_then_edit)
    out = StringIO()
    with pytest.raises(CommandError, match='STOPPED: group b changed during the run'):
        call_command('apply_record_corrections', '--file', path, '--execute', '--plan', plan, stdout=out)
    assert '[APPLIED] a' in out.getvalue() and 'applied=1' in out.getvalue()
    first.refresh_from_db(), second.refresh_from_db()
    assert (first.industry, second.industry) == ('Hotels', 'Spas')


def test_a_failure_inside_a_group_leaves_none_of_it(tmp_path, monkeypatch):
    company, contact = _company(), None
    contact = _contact(company)
    path = _file(tmp_path, _set('company', company, industry=['', 'Hotels']), _bounce(contact))
    plan, real, calls = _plan(_run('--file', path)), rc._write, []

    def fail_second(change, meta, actor):
        calls.append(change)
        if len(calls) == 2:
            from django.db import IntegrityError
            raise IntegrityError('Key (email)=(somebody@example.test) already exists')
        return real(change, meta, actor)
    monkeypatch.setattr(rc, '_write', fail_second)
    with pytest.raises(CommandError) as error:
        _run('--file', path, '--execute', '--plan', plan)
    assert 'IntegrityError' in str(error.value) and 'example.test' not in str(error.value)
    company.refresh_from_db()
    assert company.industry == '' and not _audits().exists()


# --- set_fields -----------------------------------------------------------------------------------

def test_company_fields_are_written_audited_and_undone(tmp_path):
    user = User.objects.create(username='fixture-operator')
    company = _company(contracted_product='soundtrack')
    path = _file(tmp_path, _figures(company, contracted_product=['soundtrack', 'mixed'],
                                    contracted_zone_count=['', '4'], address_line1=['', '1 Example Road']))
    out = _execute(path, '--actor', user.username)
    company.refresh_from_db()
    assert (company.contracted_product, company.contracted_zone_count, company.address_line1) \
        == ('mixed', 4, '1 Example Road')
    assert company.contracted_synced_at == date(2026, 12, 24)
    row = _audits().get()
    assert (row.user, row.action, row.model_name, row.record_id) == (user, 'UPDATE', 'Company', str(company.pk))
    assert row.changes['contracted_zone_count'] == {'old': None, 'new': 4}
    assert row.additional_data['batch_id'] == _batch(out)
    assert row.additional_data['evidence'] == 'Fixture register, row 1'

    assert '[ALREADY-APPLIED] g1' in _run('--file', path)
    assert '[REVERTED] g1' in _undo(_batch(out))
    company.refresh_from_db()
    assert (company.contracted_product, company.contracted_zone_count, company.address_line1) \
        == ('soundtrack', None, '')
    assert company.contracted_synced_at is None
    assert _audits(additional_data__mode='revert').count() == 1
    assert '[ALREADY-REVERTED] g1' in _run('--revert', _batch(out))


@pytest.mark.parametrize('field,value', [('contracted_product', 'mixed'), ('contracted_zone_count', '4')])
def test_contracted_figures_need_the_date_they_were_checked(tmp_path, field, value):
    company = _company()
    out = _run('--file', _file(tmp_path, _set('company', company, **{field: ['', value]})))
    assert '[SKIPPED:contracted_synced_at_missing]' in out


def test_a_value_that_is_neither_expected_nor_new_skips_the_whole_record(tmp_path):
    company, other = _company(contracted_zone_count=9), _company()
    out = _apply(tmp_path, _figures(company, 'a', contracted_zone_count=['2', '4'], tax_id=['', '0101']),
                 _set('company', other, 'b', industry=['', 'Hotels']))
    assert '[SKIPPED:expected_value_differs:contracted_zone_count] a' in out
    assert '[APPLIED] b' in out
    company.refresh_from_db()
    assert (company.contracted_zone_count, company.tax_id) == (9, '')


def test_a_field_that_is_already_right_is_left_and_the_rest_applied(tmp_path):
    company = _company(industry='Hotels')
    out = _apply(tmp_path, _set('company', company, industry=['', 'Hotels'], tax_id=['', '0101']))
    assert 'already right: industry' in out
    assert set(_audits().get().changes) == {'tax_id'}


@pytest.mark.parametrize('model,field', [
    ('company', 'soundtrack_account_id'), ('company', 'billing_entity'), ('company', 'name'),
    ('opportunity', 'company'), ('tech_detail', 'comments'),
])
def test_fields_outside_the_list_stop_the_file(tmp_path, model, field):
    e = _entry('set_fields', model=model, record_id=str(uuid.uuid4()),
               changes=[{'field': field, 'expected': '', 'new': 'x'}])
    with pytest.raises(CommandError, match='may not be set'):
        _run('--file', _file(tmp_path, e))


@pytest.mark.parametrize('field,value,reason', [
    ('industry', 'Spaceports', 'value_not_available:industry'),
    ('contracted_zone_count', 'many', 'invalid_value:contracted_zone_count'),
    ('contracted_zone_count', '-1', 'invalid_value:contracted_zone_count'),
    ('tax_id', '9' * 51, 'invalid_value:tax_id'),
])
def test_values_the_field_does_not_allow_are_refused(tmp_path, field, value, reason):
    entry = _figures if field.startswith('contracted') else partial(_set, 'company')
    out = _run('--file', _file(tmp_path, entry(_company(), **{field: ['', value]})))
    assert f'[SKIPPED:{reason}]' in out and '9999' not in out


def test_opportunity_stage_moves_the_stage_clock_like_save_does(tmp_path):
    owner = User.objects.create(username='fixture-owner')
    row = _opportunity(expected_value=Decimal('100.00'))
    clock = row.stage_changed_at
    out = _apply(tmp_path, _set('opportunity', row, stage=['Contacted', 'Won'], owner=['', str(owner.pk)],
                                expected_value=['100', '80.5'], actual_close_date=['', '2026-04-01']))
    row.refresh_from_db()
    assert (row.stage, row.owner, row.expected_value, row.actual_close_date) \
        == ('Won', owner, Decimal('80.50'), date(2026, 4, 1))
    assert row.stage_changed_at > clock
    _undo(_batch(out))
    row.refresh_from_db()
    assert (row.stage, row.owner, row.expected_value, row.actual_close_date, row.stage_changed_at) \
        == ('Contacted', None, Decimal('100.00'), None, clock)


@pytest.mark.parametrize('stage', ['Won', 'Lost'])
def test_closing_a_deal_needs_a_close_date(tmp_path, stage):
    row = _opportunity()
    path = _file(tmp_path, _set('opportunity', row, stage=['Contacted', stage]))
    assert '[SKIPPED:close_date_missing]' in _run('--file', path)
    Opportunity.objects.filter(pk=row.pk).update(actual_close_date=date(2026, 12, 1))
    assert '[WOULD-APPLY]' in _run('--file', path)


def test_an_unknown_or_disabled_owner_is_refused(tmp_path):
    off = User.objects.create(username='fixture-gone', is_active=False)
    row = _opportunity()
    for pk in (off.pk, uuid.uuid4()):
        assert 'SKIPPED:owner_not_found' in _run(
            '--file', _file(tmp_path, _set('opportunity', row, owner=['', str(pk)])))


@pytest.mark.skipif(HAS_SALES_FIELDS, reason='the sales overview fields exist')
def test_fields_of_the_sales_overview_are_refused_while_they_do_not_exist(tmp_path):
    row, kept = _opportunity(), _opportunity()
    out = _run('--file', _file(
        tmp_path, _set('opportunity', row, 'a', stage=['Contacted', 'Lost'], lost_reason=['', 'no_reply']),
        _duplicate(kept, row, 'b')))
    assert '[SKIPPED:field_not_available:lost_reason] a (lost_reason does not exist in this version of the CRM; ' \
           'it arrives with the sales overview change)' in out
    assert '[SKIPPED:field_not_available:duplicate_of] b' in out


@needs_sales_fields
def test_sales_overview_fields_are_set_and_undone(tmp_path):
    partner, row = _company(), _opportunity()
    out = _apply(tmp_path, _set(
        'opportunity', row, deal_kind=['', 'new'], market=['', 'thailand'], zone_count=['', '3'],
        currency=['', 'THB'], is_partner=[None, True], partner_company=['', str(partner.pk)],
        service_type=['', 'undecided']))
    row.refresh_from_db()
    assert (row.deal_kind, row.market, row.zone_count, row.currency, row.is_partner, row.partner_company) \
        == ('new', 'thailand', 3, 'THB', True, partner)
    _undo(_batch(out))
    row.refresh_from_db()
    assert (row.deal_kind, row.market, row.zone_count, row.currency, row.is_partner, row.partner_company) \
        == ('', '', None, '', False, None)


# --- contacts -------------------------------------------------------------------------------------

def test_a_contact_is_created_and_undoing_sets_it_inactive(tmp_path):
    company = _company()
    path = _file(tmp_path, _new_contact(company, is_primary=True, title='Manager'))
    out = _execute(path)
    contact = Contact.objects.get(company=company)
    assert (contact.name, contact.email, contact.contact_type, contact.title, contact.is_primary, contact.is_active) \
        == ('New Person', 'new.person@example.test', 'Billing', 'Manager', True, True)
    assert contact.unsubscribe_token
    assert 'example.test' not in out and 'New Person' not in out
    assert _audits().get().action == 'CREATE'
    assert '[ALREADY-APPLIED]' in _run('--file', path)
    _undo(_batch(out))
    contact.refresh_from_db()
    assert (contact.is_active, contact.is_primary) == (False, False)
    assert '[SKIPPED:contact_exists_but_inactive]' in _run('--file', path)


def test_a_known_address_is_not_added_twice(tmp_path):
    company = _company()
    _contact(company, email='New.Person@example.test')
    assert '[SKIPPED:contact_exists]' in _run('--file', _file(tmp_path, _new_contact(company)))


def test_the_main_contact_changes_only_when_the_file_names_the_one_it_replaces(tmp_path):
    company = _company()
    old = _contact(company, is_primary=True)
    out = _run('--file', _file(tmp_path, _new_contact(company, is_primary=True)))
    assert '[SKIPPED:company_has_another_main_contact]' in out
    out = _apply(tmp_path, _new_contact(company, is_primary=True, replaces=old))
    old.refresh_from_db()
    new = Contact.objects.get(company=company, is_primary=True)
    assert (old.is_primary, old.is_active, new.name) == (False, True, 'New Person')
    assert _audits().count() == 2
    _undo(_batch(out))
    old.refresh_from_db()
    assert list(Contact.objects.filter(company=company, is_primary=True)) == [old]


def test_a_bounced_contact_is_set_inactive_with_a_note(tmp_path):
    contact = _contact(_company(), notes='Prefers mornings')
    out = _apply(tmp_path, _bounce(contact))
    contact.refresh_from_db()
    assert (contact.is_active, contact.notes) \
        == (False, 'Prefers mornings\nSet inactive 2026-12-25: mail bounced.')
    assert contact.email not in out
    _undo(_batch(out))
    contact.refresh_from_db()
    assert (contact.is_active, contact.notes) == (True, 'Prefers mornings')


def test_a_main_contact_that_is_set_inactive_loses_the_flag_and_undo_gives_it_back(tmp_path):
    company = _company()
    main, other = _contact(company, is_primary=True), _contact(company)
    out = _apply(tmp_path, _bounce(main))
    main.refresh_from_db(), other.refresh_from_db()
    assert (main.is_active, main.is_primary, other.is_primary) == (False, False, False)
    assert f'without an active main contact: 1 ({company.pk})' in out
    _undo(_batch(out))
    main.refresh_from_db()
    assert (main.is_active, main.is_primary) == (True, True)


def test_the_named_successor_becomes_the_main_contact(tmp_path):
    company = _company()
    main, other = _contact(company, is_primary=True), _contact(company)
    path = _file(tmp_path, _bounce(main, successor_email=other.email.upper()))
    out = _execute(path)
    main.refresh_from_db(), other.refresh_from_db()
    assert (main.is_active, main.is_primary, other.is_primary) == (False, False, True)
    assert 'without an active main contact: 0' in out and other.email not in out
    assert '[ALREADY-APPLIED]' in _run('--file', path)
    _undo(_batch(out))
    main.refresh_from_db(), other.refresh_from_db()
    assert (main.is_active, main.is_primary, other.is_primary) == (True, True, False)


def test_successor_refusals(tmp_path):
    company = _company()
    main, off, third = _contact(company, is_primary=True), _contact(company, is_active=False), _contact(company)
    stranger = _contact(_company())

    def outcome(*entries):
        return _run('--file', _file(tmp_path, *entries))
    for contact in (off, stranger):
        assert 'SKIPPED:successor_not_found_or_inactive' in outcome(_bounce(main, successor_email=contact.email))
    assert 'SKIPPED:successor_not_found_or_inactive' in outcome(
        _bounce(main, successor_email=third.email), _bounce(third))
    # Not the main contact (any more): the role is not taken from whoever holds it.
    other = _contact(company)
    assert 'SKIPPED:company_has_another_main_contact' in outcome(_bounce(third, successor_email=other.email))


def test_a_contact_that_was_inactive_already_still_loses_the_main_flag(tmp_path):
    main = _contact(_company(), is_primary=True, is_active=False, notes='Left')
    _apply(tmp_path, _bounce(main))
    main.refresh_from_db()
    assert (main.is_active, main.is_primary, main.notes) == (False, False, 'Left')


def test_undo_does_not_make_a_second_main_contact(tmp_path):
    company = _company()
    main = _contact(company, is_primary=True)
    out = _apply(tmp_path, _bounce(main))
    _contact(company, is_primary=True)
    assert '[SKIPPED:company_has_another_main_contact]' in _run('--revert', _batch(out))


def test_a_new_contact_gets_the_email_settings_of_the_list(tmp_path):
    company = _company()
    off = {'receives_quote_emails': False, 'receives_contract_emails': False,
           'receives_invoice_emails': False, 'receives_seasonal_emails': False}
    out = _apply(tmp_path, _new_contact(company, contact_type='Technical', **off))
    contact = Contact.objects.get(company=company)
    assert {name: getattr(contact, name) for name in off} == off
    assert contact.receives_payment_emails and contact.receives_notifications
    assert 'receives_quote_emails False' in out
    with pytest.raises(CommandError, match='receives_quote_emails must be true or false'):
        _run('--file', _file(tmp_path, _new_contact(company, receives_quote_emails='no')))


def test_a_contact_with_another_address_is_not_set_inactive(tmp_path):
    contact = _contact(_company())
    entry = _bounce(contact)
    Contact.objects.filter(pk=contact.pk).update(email='corrected@example.test')
    assert '[SKIPPED:expected_value_differs:email]' in _run('--file', _file(tmp_path, entry))


def test_the_last_active_contact_stays_when_the_file_asks_for_another(tmp_path):
    company = _company()
    one, two = _contact(company), _contact(company)
    entries = [_bounce(c, needs_other_contact=True) for c in (one, two)]
    assert '[SKIPPED:no_other_active_contact]' in _run('--file', _file(tmp_path, *entries))
    _contact(company)
    assert '[WOULD-APPLY]' in _run('--file', _file(tmp_path, *entries))


# --- duplicates -----------------------------------------------------------------------------------

@needs_sales_fields
def test_a_duplicate_is_closed_after_its_quotes_moved(tmp_path):
    kept = _opportunity()
    row = _opportunity(kept.company)
    quote = _quote(row)
    path = _file(tmp_path, _duplicate(row, kept, quotes=[quote]))
    out = _execute(path)
    row.refresh_from_db(), quote.refresh_from_db()
    assert (row.stage, row.lost_reason, row.duplicate_of, quote.opportunity) == ('Lost', 'duplicate', kept, kept)
    assert row.actual_close_date == date(2026, 12, 25)
    assert [a.model_name for a in _audits().order_by('additional_data__seq')] == ['Quote', 'Opportunity']
    assert '[ALREADY-APPLIED]' in _run('--file', path)
    _undo(_batch(out))
    row.refresh_from_db(), quote.refresh_from_db()
    assert (row.stage, row.lost_reason, row.duplicate_of, quote.opportunity) == ('Contacted', '', None, row)
    assert row.actual_close_date is None


@needs_sales_fields
def test_a_duplicate_keeps_the_close_date_it_has(tmp_path):
    kept = _opportunity()
    row = _opportunity(stage='Won', actual_close_date=date(2026, 3, 1))
    _apply(tmp_path, _duplicate(row, kept, stage='Won'))
    row.refresh_from_db()
    assert (row.stage, row.actual_close_date) == ('Lost', date(2026, 3, 1))


@needs_sales_fields
def test_a_renewal_moves_to_won_only_after_its_kind_is_set(tmp_path):
    row = _opportunity()
    entry = {**_set('opportunity', row, stage=['Contacted', 'Won'], actual_close_date=['', '2026-12-01']),
             'requires': {'deal_kind': 'renewal'}}
    assert '[SKIPPED:required_value_missing:deal_kind] g1 (apply the list that sets deal_kind first)' \
        in _run('--file', _file(tmp_path, entry))
    Opportunity.objects.filter(pk=row.pk).update(deal_kind='renewal')
    assert '[WOULD-APPLY]' in _run('--file', _file(tmp_path, entry))


@needs_sales_fields
def test_duplicate_refusals(tmp_path):
    kept = _opportunity()

    def outcome(row, *args, **kwargs):
        return _run('--file', _file(tmp_path, _duplicate(row, *args, **kwargs)))
    row = _opportunity(kept.company)
    quote = _quote(row)
    assert 'SKIPPED:quotes_changed' in outcome(row, kept)
    assert 'SKIPPED:expected_value_differs' in outcome(row, kept, quotes=[quote], stage='Won')
    other = _opportunity()
    foreign = _quote(other)
    assert 'SKIPPED:quote_belongs_to_another_company' in outcome(other, kept, quotes=[foreign])
    signed = _opportunity(kept.company)
    _contract(kept.company, opportunity=signed)
    assert 'SKIPPED:duplicate_has_contracts' in outcome(signed, kept)
    Opportunity.objects.filter(pk=other.pk).update(duplicate_of=kept)
    assert 'SKIPPED:other_deals_are_duplicates_of_this_one' in outcome(kept, _opportunity())
    assert 'SKIPPED:kept_opportunity_is_not_kept' in outcome(_opportunity(), other)
    a, b, c = _opportunity(), _opportunity(), _opportunity()
    out = _run('--file', _file(tmp_path, _duplicate(a, b, 'a'), _duplicate(b, c, 'b')))
    assert '[SKIPPED:kept_opportunity_is_not_kept] a' in out


@needs_sales_fields
def test_set_fields_cannot_mark_a_duplicate_without_the_deal_that_is_kept(tmp_path):
    row = _opportunity(stage='Won', actual_close_date=date(2026, 3, 1))
    lost = _set('opportunity', row, stage=['Won', 'Lost'], lost_reason=['', 'duplicate'])
    out = _run('--file', _file(tmp_path, lost))
    assert '[SKIPPED:duplicate_needs_the_kept_deal] g1 (use mark_duplicate' in out
    Opportunity.objects.filter(pk=row.pk).update(stage='Lost')
    reason = _file(tmp_path, _set('opportunity', row, lost_reason=['', 'duplicate']))
    assert 'SKIPPED:duplicate_needs_the_kept_deal' in _run('--file', reason)
    assert '[WOULD-APPLY]' in _run('--file', _file(tmp_path, _set('opportunity', row, lost_reason=['', 'price'])))


@needs_sales_fields
def test_set_fields_cannot_leave_a_contradicting_duplicate_mark(tmp_path):
    kept = _opportunity()
    row = _opportunity(kept.company)
    _apply(tmp_path, _duplicate(row, kept))

    def outcome(**changes):
        return _run('--file', _file(tmp_path, _set('opportunity', row, **changes)))
    for stage in ('Won', 'Contacted'):
        assert '[SKIPPED:deal_is_marked_as_duplicate]' in outcome(stage=['Lost', stage])
        # Clearing only the reason would still leave the link to the kept deal.
        assert '[SKIPPED:deal_is_marked_as_duplicate]' in outcome(stage=['Lost', stage], lost_reason=['duplicate', ''])
    assert '[SKIPPED:deal_is_marked_as_duplicate]' in outcome(lost_reason=['duplicate', 'price'])
    assert '[WOULD-APPLY]' in outcome(next_step=['', 'Nothing to do'])


@needs_sales_fields
def test_a_deal_that_is_not_lost_keeps_no_lost_reason(tmp_path):
    row = _opportunity(stage='Lost', lost_reason='price', actual_close_date=date(2026, 3, 1))
    out = _run('--file', _file(tmp_path, _set('opportunity', row, stage=['Lost', 'Won'])))
    assert 'SKIPPED:lost_reason_on_a_deal_that_is_not_lost' in out
    path = _file(tmp_path, _set('opportunity', row, stage=['Lost', 'Won'], lost_reason=['price', '']))
    assert '[WOULD-APPLY]' in _run('--file', path)
    company = _company()
    assert 'SKIPPED:lost_reason_on_a_deal_that_is_not_lost' \
        in _run('--file', _file(tmp_path, _won(company, lost_reason='price')))


@needs_sales_fields
def test_undo_does_not_reopen_a_deal_that_was_marked_as_a_duplicate_since(tmp_path):
    row, kept = _opportunity(), _opportunity()
    out = _apply(tmp_path, _set('opportunity', row, stage=['Contacted', 'Lost'], actual_close_date=['', '2026-12-01']))
    Opportunity.objects.filter(pk=row.pk).update(lost_reason='duplicate', duplicate_of=kept)
    assert '[SKIPPED:deal_is_marked_as_duplicate]' in _run('--revert', _batch(out))


@needs_sales_fields
def test_what_mark_duplicate_and_its_undo_leave_agrees_with_the_model(tmp_path):
    kept = _opportunity()
    row = _opportunity(kept.company)
    out = _apply(tmp_path, _duplicate(row, kept, quotes=[_quote(row)]))
    row.refresh_from_db(), kept.refresh_from_db()
    assert (row.duplicate_problem(), kept.duplicate_problem()) == (None, None)
    _undo(_batch(out))
    row.refresh_from_db()
    assert row.duplicate_problem() is None


@needs_sales_fields
def test_quotes_do_not_move_to_a_prospecting_lead(tmp_path):
    kept = _opportunity(deal_kind='prospecting')
    row = _opportunity(kept.company)
    quote = _quote(row)
    out = _run('--file', _file(tmp_path, _duplicate(row, kept, quotes=[quote])))
    assert '[SKIPPED:kept_opportunity_is_a_prospecting_lead]' in out
    assert '[WOULD-APPLY]' in _run('--file', _file(tmp_path, _duplicate(_opportunity(), kept)))


# --- zone links -----------------------------------------------------------------------------------

def test_zones_are_linked_from_the_start_of_the_contract(tmp_path):
    company = _company(soundtrack_account_id='fixture-account')
    contract, zones = _contract(company), [_zone(company), _zone(company)]
    before = contract.updated_at
    path = _file(tmp_path, *[_link(contract, z) for z in zones])
    out = _execute(path)
    links = ContractZone.objects.filter(contract=contract)
    assert {(link.zone_id, link.start_date, link.end_date, link.is_active) for link in links} \
        == {(z.pk, contract.start_date, None, True) for z in zones}
    contract.refresh_from_db()
    assert contract.updated_at == before
    assert set(Zone.objects.filter(company=company).values_list('status', flat=True)) == {'online'}
    assert '[ALREADY-APPLIED]' in _run('--file', path)
    _undo(_batch(out))
    assert set(links.values_list('is_active', 'end_date')) == {(False, contract.start_date)}
    assert links.count() == 2


def test_zone_link_refusals(tmp_path):
    company = _company()
    contract, zone = _contract(company), _zone(company)

    def outcome(*args, **kwargs):
        return _run('--file', _file(tmp_path, _link(*args, **kwargs)))
    assert 'SKIPPED:contract_changed_or_not_active' in outcome(contract, zone, end_date='2027-01-01')
    assert 'SKIPPED:contract_changed_or_not_active' in outcome(_contract(company, status='Expired'), zone)
    assert 'SKIPPED:zone_belongs_to_another_company' in outcome(contract, _zone(_company()))
    assert 'SKIPPED:zone_is_orphaned_or_cancelled' in outcome(contract, _zone(company, is_orphaned=True))
    ContractZone.objects.create(contract=_contract(company), zone=zone, start_date=date(2026, 1, 1))
    assert 'SKIPPED:zone_is_linked_to_another_contract' in outcome(contract, zone)
    ContractZone.objects.create(contract=contract, zone=_zone(company), start_date=date(2026, 1, 1))
    assert 'SKIPPED:contract_has_zone_links' in outcome(contract, _zone(company))


def _move(contract, zone, old, group='g1', **expected):
    return {**_link(contract, zone, group), 'moves_from': {
        'contract_id': str(old.pk), 'status': old.status, 'end_date': old.end_date.isoformat(), **expected}}


def _ended(company, status='Expired', **extra):
    return _contract(company, **{'status': status, 'start_date': date(2025, 1, 1), 'end_date': date(2025, 12, 31),
                                 **extra})


@pytest.mark.parametrize('status', ['Expired', 'Cancelled', 'Renewed'])
def test_a_zone_moves_from_an_ended_term_and_back(tmp_path, status):
    company = _company()
    old, new, zone = _ended(company, status), _contract(company), _zone(company)
    link = ContractZone.objects.create(contract=old, zone=zone, start_date=old.start_date)
    path = _file(tmp_path, _move(new, zone, old))
    out = _execute(path)
    link.refresh_from_db()
    assert (link.is_active, link.end_date) == (False, old.end_date)
    active = ContractZone.objects.get(zone=zone, is_active=True)
    assert (active.contract, active.start_date) == (new, new.start_date)
    assert '[ALREADY-APPLIED]' in _run('--file', path)
    _undo(_batch(out))
    link.refresh_from_db()
    assert (link.is_active, link.end_date) == (True, None)
    assert list(ContractZone.objects.filter(zone=zone, is_active=True)) == [link]


def test_undo_does_not_reopen_a_link_while_the_zone_is_used_elsewhere(tmp_path):
    company = _company()
    old, new, zone = _ended(company), _contract(company), _zone(company)
    ContractZone.objects.create(contract=old, zone=zone, start_date=old.start_date)
    out = _apply(tmp_path, _move(new, zone, old))
    ContractZone.objects.create(contract=_contract(company), zone=zone, start_date=date(2026, 6, 1))
    assert '[SKIPPED:zone_is_linked_to_another_contract]' in _run('--revert', _batch(out))


def test_zone_move_refusals(tmp_path):
    company = _company()
    old, new, zone = _ended(company), _contract(company), _zone(company)

    def outcome(*args, **kwargs):
        return _run('--file', _file(tmp_path, _move(*args, **kwargs)))
    assert 'SKIPPED:zone_is_not_linked_to_the_old_contract' in outcome(new, zone, old)
    link = ContractZone.objects.create(contract=old, zone=zone, start_date=old.start_date)
    assert '[WOULD-APPLY]' in outcome(new, zone, old)
    assert 'SKIPPED:old_contract_changed' in outcome(new, zone, old, end_date='2025-11-30')
    running = _ended(company, 'Active')
    assert 'SKIPPED:old_contract_has_not_ended' in outcome(new, zone, running)
    overlapping = _ended(company, end_date=date(2026, 1, 1))
    assert 'SKIPPED:old_contract_has_not_ended' in outcome(new, zone, overlapping)
    assert 'SKIPPED:old_contract_belongs_to_another_company' in outcome(new, zone, _ended(_company()))
    extra = ContractZone.objects.create(contract=_contract(company), zone=zone, start_date=date(2026, 1, 1))
    assert 'SKIPPED:zone_is_linked_to_another_contract' in outcome(new, zone, old)
    extra.delete()
    ContractZone.objects.filter(pk=link.pk).update(start_date=date(2026, 1, 1))
    assert 'SKIPPED:old_link_starts_after_its_contract' in outcome(new, zone, old)


# --- won opportunities ----------------------------------------------------------------------------

def test_a_won_opportunity_is_created_and_undoing_archives_it(tmp_path):
    company = _company()
    path = _file(tmp_path, _won(company))
    out = _execute(path)
    row = Opportunity.objects.get(company=company)
    assert (row.name, row.stage, row.expected_value, row.actual_close_date) \
        == ('Fixture won deal', 'Won', Decimal('290.00'), date(2026, 2, 28))
    assert '[ALREADY-APPLIED]' in _run('--file', path)
    _undo(_batch(out))
    row.refresh_from_db()
    assert (row.is_active, row.stage) == (False, 'Won')


def test_a_created_opportunity_that_is_in_use_is_not_archived(tmp_path):
    company = _company()
    out = _apply(tmp_path, _won(company))
    _quote(Opportunity.objects.get(company=company))
    assert '[SKIPPED:created_record_is_in_use]' in _run('--revert', _batch(out))


def test_won_opportunity_refusals(tmp_path):
    company = _company()
    _opportunity(company, name='fixture WON deal')
    assert 'SKIPPED:opportunity_with_this_name_exists' in _run('--file', _file(tmp_path, _won(company)))
    Opportunity.objects.update(name='Other name', stage='Won', expected_value=290, actual_close_date=date(2026, 2, 28))
    assert 'SKIPPED:similar_won_opportunity_exists' in _run('--file', _file(tmp_path, _won(company)))
    with pytest.raises(CommandError, match='only Won'):
        _run('--file', _file(tmp_path, _won(company, stage='Quotation Sent')))
    with pytest.raises(CommandError, match='with an actual_close_date'):
        _run('--file', _file(tmp_path, _won(company, actual_close_date='')))


def test_two_similar_wins_of_one_company_in_one_file_are_both_created(tmp_path):
    company = _company()
    _apply(tmp_path, _won(company, 'a', name='Venue one'), _won(company, 'b', name='Venue two'))
    assert Opportunity.objects.filter(company=company).count() == 2


# --- tech details: nothing readable outside the record itself --------------------------------------

def test_tech_detail_values_never_reach_the_output_or_the_audit_log(tmp_path, monkeypatch):
    monkeypatch.setenv('RENDER', 'true')
    row = ClientTechDetail.objects.create(company=_company(), outlet_name='Bar', anydesk_id=OLD_ID, pc_make=SECRET_ID)
    path = _file(tmp_path, _set('tech_detail', row, anydesk_id=[OLD_ID, SECRET_ID], teamviewer_id=['', OLD_ID],
                                pc_make=[SECRET_ID, 'Fixture make']), sealed=True)
    dry = _run('--file', path)
    out = _execute(path)
    row.refresh_from_db()
    assert (row.anydesk_id, row.teamviewer_id, row.pc_make) == (SECRET_ID, OLD_ID, 'Fixture make')
    audit = _audits().get()
    assert audit.changes['anydesk_id'] == {'old': '[value not shown]', 'new': '[value not shown]'}
    assert audit.changes['teamviewer_id'] == {'old': None, 'new': '[value not shown]'}
    undo = _undo(_batch(out))
    everything = dry + out + undo + open(path).read() + json.dumps(
        [[a.changes, a.additional_data] for a in _audits()])
    for value in (OLD_ID, SECRET_ID, 'Fixture make'):
        assert value not in everything
    assert 'tech_detail.anydesk_id=1' in dry
    row.refresh_from_db()
    assert (row.anydesk_id, row.teamviewer_id, row.pc_make) == (OLD_ID, '', SECRET_ID)


def test_a_differing_id_is_reported_without_the_value(tmp_path):
    row = ClientTechDetail.objects.create(company=_company(), outlet_name='Bar', anydesk_id=OLD_ID)
    out = _run('--file', _file(tmp_path, _set('tech_detail', row, anydesk_id=['1', SECRET_ID])))
    assert '[SKIPPED:expected_value_differs:anydesk_id]' in out
    assert OLD_ID not in out and SECRET_ID not in out


def test_malformed_files_are_refused_without_quoting_them(tmp_path):
    row = ClientTechDetail.objects.create(company=_company(), outlet_name='Bar')
    good = _set('tech_detail', row, anydesk_id=['', SECRET_ID])
    bad = [
        {**good, SECRET_ID: 1}, {**good, 'group': SECRET_ID}, {**good, 'evidence': f'{SECRET_ID}\n'},
        {**good, 'changes': [{'field': SECRET_ID, 'expected': '', 'new': '1'}]},
        {**good, 'changes': [{'field': 'anydesk_id', 'expected': SECRET_ID, 'new': SECRET_ID}]},
        {**good, 'changes': [{'field': 'anydesk_id', 'expected': '', 'new': [SECRET_ID]}]},
        {**good, 'record_id': SECRET_ID}, {**good, 'op': SECRET_ID}, SECRET_ID,
    ]
    for entry in bad:
        with pytest.raises(CommandError) as error:
            _run('--file', _file(tmp_path, entry))
        assert SECRET_ID not in str(error.value)
    path = tmp_path / 'broken.json'
    path.write_text(f'{{"{SECRET_ID}')
    with pytest.raises(CommandError) as error:
        _run('--file', str(path))
    assert SECRET_ID not in str(error.value)


# --- sealing --------------------------------------------------------------------------------------

def test_render_accepts_only_sealed_files(tmp_path, monkeypatch):
    monkeypatch.setenv('RENDER', 'true')
    entry = _set('company', _company(), industry=['', 'Hotels'])
    with pytest.raises(CommandError, match='only a sealed'):
        _run('--file', _file(tmp_path, entry))
    assert '[WOULD-APPLY]' in _run('--file', _file(tmp_path, entry, sealed=True))


def test_a_file_sealed_to_the_printed_key_opens_only_with_the_same_secret(settings):
    key = _run('--public-key').split()[3]
    sealed = seal.seal({'a': SECRET_ID}, key)
    assert SECRET_ID not in json.dumps(sealed)
    assert seal.unseal(sealed) == {'a': SECRET_ID}
    damaged = {**sealed, 'box': 'AAAA' + sealed['box'][4:]}
    with pytest.raises(seal.SealError, match='damaged'):
        seal.unseal(damaged)
    settings.SECRET_KEY = 'another-secret-for-record-corrections'
    with pytest.raises(seal.SealError, match='another key'):
        seal.unseal(sealed)


def test_the_public_development_key_is_refused(settings):
    for value in (settings._BUILTIN_SECRET_KEY, 'django-insecure-anything-that-is-long-enough'):
        settings.SECRET_KEY = value
        with pytest.raises(CommandError, match='SECRET_KEY is not set'):
            _run('--public-key')


@pytest.mark.parametrize('value', [
    'your-secret-key-here', 'your-secret-key', '[Django secret key]', 'x' * 31, 'a' * 64,
    'YOUR-SECRET-KEY-HERE-your-secret-key-here-0123456789', 'replace-me-with-a-real-key-0123456789abcdef',
])
def test_sample_and_short_keys_are_refused(settings, value):
    settings.SECRET_KEY = value
    with pytest.raises(CommandError, match='SECRET_KEY is not set'):
        _run('--public-key')


# --- no side effects ------------------------------------------------------------------------------

def test_no_mail_no_sync_no_signal_and_no_delete(tmp_path, soundtrack_calls):
    """One run with every operation that writes. A company with a Soundtrack account is the case
    where Company.save() could start a zone sync."""
    company = _company(soundtrack_account_id='fixture-account')
    contact, contract, zone = _contact(company), _contract(company), _zone(company)
    tech = ClientTechDetail.objects.create(company=company, outlet_name='Bar')
    row = _opportunity(company)
    soundtrack_calls.clear()
    counts = (Task.objects.count(), EmailLog.objects.count())
    seen = []

    def record(sender, **kwargs):
        seen.append(sender)
    signals = (pre_save, post_save, pre_delete, post_delete)
    for signal in signals:
        signal.connect(record)
    try:
        with CaptureQueriesContext(connection) as queries:
            out = _apply(
                tmp_path, _set('company', company, industry=['', 'Hotels']), _bounce(contact),
                _new_contact(company), _link(contract, zone), _won(company),
                _set('tech_detail', tech, pc_make=['', 'x']), _set('opportunity', row, stage=['Contacted', 'Lost'],
                                                       actual_close_date=['', '2026-12-01']))
            _undo(_batch(out))
    finally:
        for signal in signals:
            signal.disconnect(record)
    assert soundtrack_calls == [] and mail.outbox == []
    assert (Task.objects.count(), EmailLog.objects.count()) == counts
    assert not [q for q in _writes(queries.captured_queries) if q.lstrip().upper().startswith('DELETE')]
    # Only the new rows went through save(); no company, contract, zone or quote did.
    assert set(seen) == {AuditLog, Contact, ContractZone, Opportunity}


def test_the_models_written_with_save_have_no_signal_receivers():
    for model in (Contact, Opportunity, ContractZone, AuditLog):
        for signal in (pre_save, post_save):
            assert not signal.has_listeners(model), model


# --- undo -----------------------------------------------------------------------------------------

def test_a_field_changed_since_is_not_undone_but_other_edits_do_not_matter(tmp_path):
    company, other = _company(), _company()
    out = _apply(tmp_path, _set('company', company, 'a', industry=['', 'Hotels']),
                 _set('company', other, 'b', industry=['', 'Bars']))
    company.refresh_from_db(), other.refresh_from_db()
    company.industry, other.phone = 'Spas', '123'
    company.save(), other.save()
    result = _undo(_batch(out))
    assert '[SKIPPED:changed_since_apply:industry] a' in result and '[REVERTED] b' in result
    company.refresh_from_db(), other.refresh_from_db()
    assert (company.industry, other.industry, other.phone) == ('Spas', '', '123')


def test_undo_needs_its_own_dry_run_and_a_known_batch(tmp_path):
    company = _company()
    batch = _batch(_apply(tmp_path, _set('company', company, industry=['', 'Hotels'])))
    with pytest.raises(CommandError, match='go together'):
        _run('--revert', batch, '--execute')
    with pytest.raises(CommandError, match='STOPPED'):
        _run('--revert', batch, '--execute', '--plan', 'b' * 64)
    assert 'nothing was written under this batch id' in _run('--revert', str(uuid.uuid4()))
    company.refresh_from_db()
    assert company.industry == 'Hotels'


def test_the_operator_can_choose_the_batch_id_once(tmp_path):
    company, batch = _company(), str(uuid.uuid4())
    path = _file(tmp_path, _set('company', company, industry=['', 'Hotels']))
    assert _batch(_execute(path, '--batch', batch)) == batch
    company.refresh_from_db()
    assert company.industry == 'Hotels'
    again = _file(tmp_path, _set('company', company, industry=['Hotels', 'Bars']))
    with pytest.raises(CommandError, match='already used'):
        _execute(again, '--batch', batch)
    with pytest.raises(CommandError, match='--batch wants a UUID'):
        _execute(again, '--batch', 'x')
    with pytest.raises(CommandError, match='only with --file and --execute'):
        _run('--file', again, '--batch', str(uuid.uuid4()))
    _undo(batch)
    company.refresh_from_db()
    assert company.industry == ''


def test_a_run_that_dies_half_way_is_undone_by_its_batch_id(tmp_path, monkeypatch):
    first, second, batch = _company(), _company(), str(uuid.uuid4())
    path = _file(tmp_path, _set('company', first, 'a', industry=['', 'Hotels']),
                 _set('company', second, 'b', industry=['', 'Bars']))
    plan, real = _plan(_run('--file', path)), rc._write

    def die_on_second(change, meta, actor):
        if change.pk == str(second.pk):
            raise KeyboardInterrupt
        return real(change, meta, actor)
    monkeypatch.setattr(rc, '_write', die_on_second)
    with pytest.raises(KeyboardInterrupt):
        _run('--file', path, '--execute', '--plan', plan, '--batch', batch)
    monkeypatch.undo()
    first.refresh_from_db()
    assert first.industry == 'Hotels'
    assert 'groups: reverted=1' in _undo(batch)
    first.refresh_from_db()
    assert first.industry == ''



# --- a run that wrote nothing, and closing a batch id ------------------------------------------------

def test_undoing_a_run_that_wrote_nothing_closes_its_batch_id(tmp_path):
    batch, company = str(uuid.uuid4()), _company()
    path = _file(tmp_path, _set('company', company, industry=['', 'Hotels']))
    plan = _plan(_run('--file', path))
    dry = _run('--revert', batch)
    assert 'nothing was written under this batch id' in dry and dry.count(': 0 groups') == 1
    assert not _audits().exists()
    out = _run('--revert', batch, '--execute', '--plan', _plan(dry))
    assert 'groups: none' in out and 'batch id closed' in out
    with pytest.raises(CommandError, match='already used'):  # the job starts late after all
        _run('--file', path, '--execute', '--plan', plan, '--batch', batch)
    company.refresh_from_db()
    assert company.industry == ''
    assert 'groups: none' in _undo(batch)  # undoing twice is harmless
    assert _audits().count() == 1


def test_a_job_that_is_already_running_writes_nothing_after_its_batch_id_was_closed(tmp_path, monkeypatch):
    first, second, batch = _company(), _company(), str(uuid.uuid4())
    path = _file(tmp_path, _set('company', first, 'a', industry=['', 'Hotels']),
                 _set('company', second, 'b', industry=['', 'Bars']))
    plan, real, seen = _plan(_run('--file', path)), rc.make_plan, []

    def undone_meanwhile(groups):
        made = real(groups)
        if not seen:
            seen.append(_undo(batch))
        return made
    monkeypatch.setattr(rc, 'make_plan', undone_meanwhile)
    with pytest.raises(CommandError, match='STOPPED: this batch was undone or closed'):
        _run('--file', path, '--execute', '--plan', plan, '--batch', batch)
    assert not Company.objects.filter(pk__in=[first.pk, second.pk]).exclude(industry='').exists()


def test_undoing_half_a_run_stops_the_other_half(tmp_path, monkeypatch):
    first, second, batch = _company(), _company(), str(uuid.uuid4())
    path = _file(tmp_path, _set('company', first, 'a', industry=['', 'Hotels']),
                 _set('company', second, 'b', industry=['', 'Bars']))
    plan, out = _plan(_run('--file', path)), StringIO()

    class UndoAfterFirst(StringIO):
        def write(self, text):
            if '[APPLIED] a' in text:
                out.write(_undo(batch))
            return super().write(text)
    with pytest.raises(CommandError, match='STOPPED: this batch was undone or closed'):
        call_command('apply_record_corrections', '--file', path, '--execute', '--plan', plan, '--batch', batch,
                     stdout=UndoAfterFirst())
    assert 'groups: reverted=1' in out.getvalue()
    assert not Company.objects.filter(pk__in=[first.pk, second.pk]).exclude(industry='').exists()


def test_groups_written_between_the_dry_run_and_the_undo_stop_the_undo(tmp_path):
    company, batch = _company(), str(uuid.uuid4())
    plan = _plan(_run('--revert', batch))  # the job had written nothing yet
    _execute(_file(tmp_path, _set('company', company, industry=['', 'Hotels'])), '--batch', batch)
    with pytest.raises(CommandError, match='STOPPED: the plan differs'):
        _run('--revert', batch, '--execute', '--plan', plan)
    company.refresh_from_db()
    assert company.industry == 'Hotels'
    assert 'groups: reverted=1' in _undo(batch)


# --- file rules -----------------------------------------------------------------------------------

def test_a_record_may_be_in_one_group_only_and_a_field_changes_once(tmp_path):
    company = _company()
    with pytest.raises(CommandError, match='another group'):
        _run('--file', _file(tmp_path, _set('company', company, 'a', industry=['', 'Hotels']),
                             _set('company', company, 'b', tax_id=['', '1'])))
    out = _run('--file', _file(tmp_path, _set('company', company, industry=['', 'Hotels']),
                               _set('company', company, industry=['', 'Bars'])))
    assert '[SKIPPED:field_changed_twice]' in out


def test_the_audit_log_api_cannot_change_or_delete_the_journal(tmp_path):
    from rest_framework.test import APIClient
    _apply(tmp_path, _set('company', _company(), industry=['', 'Hotels']))
    client = APIClient()
    client.force_authenticate(User.objects.create(username='fixture-admin', role='Admin', is_superuser=True))
    url = f'/api/v1/audit-logs/{_audits().get().pk}/'
    assert client.get(url, secure=True).status_code == 200
    assert client.delete(url, secure=True).status_code == 405
    assert client.patch(url, {'changes': {}}, format='json', secure=True).status_code == 405

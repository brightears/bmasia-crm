"""Follow-up dates and remark per term: the page, the agent's tools, and the one-time import."""
import json
import threading
from datetime import date, timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, connections
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from crm_app import agent_policy
from crm_app import mcp as crm_mcp
from crm_app.dates import business_today
from crm_app.management.commands.import_renewal_tracking import looks_private
from crm_app.models import AgentRequest, AuditLog, Contract, RenewalTracking, User, WinBackCandidate
from crm_app.renewal_mcp_tools import sync
from crm_app.services.renewal_tracking import FIELDS, tracking_of
from crm_app.services.renewal_worklist_service import build_worklist
from crm_app.services.renewals_page_service import build_renewals_view
from crm_app.tests.test_renewals_page_api import company, contract, invoice, renewal_of

# The MCP endpoint answers on its own database connection, so the data must be committed.
pytestmark = pytest.mark.django_db(transaction=True)
TODAY = date(2026, 11, 18)
SECRET = 'a-long-Private-key-for-this-test-only-0123456789'


def ago(days):
    return (business_today() - timedelta(days=days)).isoformat()


@pytest.fixture
def term():
    return contract(company('Riverside Hotel'), business_today() + timedelta(days=10))


@pytest.fixture
def agent():
    return User.objects.create_user(username='theo', password='not-a-real-password', role='Sales')


@pytest.fixture
def writes_on():
    with override_settings(RENEWAL_TRACKING_AGENT_WRITES_ENABLED=True):
        sync(crm_mcp.mcp_server)
        yield
    sync(crm_mcp.mcp_server)


def website(role='Sales', username='nikki.tester'):
    person = User.objects.create_user(username=username, password='not-a-real-password', role=role)
    api = APIClient()
    assert api.login(username=username, password='not-a-real-password')
    api.person = person
    return api


def patch(api, term, **body):
    return api.patch(f'/api/v1/renewals/{term.pk}/tracking/', body, format='json')


def rpc(user, method, params):
    token, _ = Token.objects.get_or_create(user=user)
    response = APIClient().post(
        '/mcp/', {'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params}, format='json',
        HTTP_ACCEPT='application/json, text/event-stream', HTTP_AUTHORIZATION=f'Token {token.key}')
    assert response.status_code == 200, response.content
    return response.json()['result']


def tool(user, name, **arguments):
    result = rpc(user, 'tools/call', {'name': name, 'arguments': arguments})
    return json.loads(result['content'][0]['text'])


def names(user):
    return {item['name'] for item in rpc(user, 'tools/list', {})['tools']}


# ------------------------------------------------------------------ people


def test_a_person_notes_follow_ups_and_the_contract_stays_as_it_is(term):
    api = website()
    before = Contract.objects.filter(pk=term.pk).values().get()
    first = patch(api, term, version='new', followup_1_on=ago(9), remark='  Waiting for the new GM ').json()
    assert first['changed'] is True
    assert (first['tracking']['followup_1_on'], first['tracking']['remark']) == (ago(9), 'Waiting for the new GM')
    assert first['tracking']['updated_by'] == 'nikki.tester'
    second = patch(api, term, version=first['tracking']['version'], followup_2_on=ago(4), music_off_on='2027-03-01')
    assert second.status_code == 200, second.content
    assert Contract.objects.filter(pk=term.pk).values().get() == before
    rows = AuditLog.objects.filter(model_name='RenewalTracking').order_by('timestamp')
    assert [r.action for r in rows] == ['CREATE', 'UPDATE']
    assert rows[1].changes == {'followup_2_on': {'old': None, 'new': ago(4)},
                               'music_off_on': {'old': None, 'new': '2027-03-01'}}
    assert rows[0].user == api.person


def test_an_old_version_is_refused_and_a_repeat_is_not(term):
    api = website()
    first = patch(api, term, version='new', followup_1_on=ago(9)).json()['tracking']
    assert patch(api, term, version='new', followup_1_on=ago(9)).json()['changed'] is False
    stale = patch(api, term, version='new', followup_1_on=ago(8))
    assert (stale.status_code, stale.json()['code']) == (409, 'changed')
    assert stale.json()['current']['version'] == first['version']
    assert patch(api, term, followup_1_on=ago(8)).status_code == 409
    emptied = patch(api, term, version=first['version'], followup_1_on=None).json()
    assert emptied['tracking']['followup_1_on'] is None


@pytest.mark.parametrize('body, code', [
    ({'followup_2_on': ago(3)}, 'gap'),
    ({'followup_1_on': ago(3), 'followup_2_on': ago(5)}, 'order'),
    ({'followup_1_on': ago(-2)}, 'invalid'),
    ({'followup_1_on': '2026-02-30'}, 'invalid'),
    ({'followup_1_on': '05/01/2027'}, 'invalid'),
    ({'followup_1_on': 20270105}, 'invalid'),
    ({'remark': 'two\nlines'}, 'invalid'),
    ({'remark': 'x' * 501}, 'invalid'),
    ({'value': '900'}, 'invalid'),
    ({'status': 'Cancelled', 'remark': 'x'}, 'invalid'),
    ({}, 'invalid'),
])
def test_wrong_input_stores_nothing(term, body, code):
    response = patch(website(), term, version='new', **body)
    assert response.status_code in (400, 422)
    assert response.json()['code'] == code
    assert not RenewalTracking.objects.exists()


@pytest.mark.parametrize('body, field, problem, detail', [
    ({'followup_2_on': ago(-2)}, 'followup_2_on', 'future', 'followup_2_on is in the future; only what was sent is noted'),
    ({'followup_2_on': '0006-03-12'}, 'followup_2_on', 'too_early', 'followup_2_on is too long ago'),
    ({'music_off_on': '2026-02-30'}, 'music_off_on', 'not_a_date', 'music_off_on must be a date like 2027-01-31'),
    ({'followup_2_on': ago(3)}, 'followup_2_on', None, 'Follow-up 2 needs the date of Follow-up 1 first'),
    ({'followup_1_on': ago(3), 'followup_2_on': ago(5)}, 'followup_2_on', None, 'Follow-up 2 is before Follow-up 1'),
])
def test_a_refused_date_names_its_field_for_the_page(term, body, field, problem, detail):
    refusal = patch(website(), term, version='new', **body).json()
    assert (refusal['field'], refusal.get('problem'), refusal['detail']) == (field, problem, detail)


def test_the_page_gets_the_name_of_the_person_who_changed_it_last(term):
    api = website()
    first = patch(api, term, version='new', remark='One').json()['tracking']
    assert (first['updated_by'], first['updated_by_name']) == ('nikki.tester', '')
    User.objects.filter(pk=api.person.pk).update(first_name='Nikki', last_name='Tester')
    stale = patch(api, term, version='new', remark='Two').json()['current']
    assert (stale['updated_by'], stale['updated_by_name']) == ('nikki.tester', 'Nikki Tester')
    other = contract(term.company, term.end_date)
    RenewalTracking.objects.create(contract=other, remark='x', updated_by_username='somebody.gone')
    url = f'/api/v1/renewals/?view=open&basis=calendar&year={term.end_date.year}'
    with CaptureQueriesContext(connection) as queries:
        rows = {r['contract_number']: r['tracking'] for r in api.get(url).json()['rows']}
    assert rows[term.contract_number]['updated_by_name'] == 'Nikki Tester'
    assert (rows[other.contract_number]['updated_by'], rows[other.contract_number]['updated_by_name']) == ('somebody.gone', '')
    assert len([q for q in queries if '"username" IN' in q['sql']]) == 1


def test_who_may_not_write_on_the_page(term, agent):
    body = {'version': 'new', 'remark': 'x'}
    url = f'/api/v1/renewals/{term.pk}/tracking/'
    assert APIClient().patch(url, body, format='json').status_code in (401, 403)
    assert patch(website('Owner', 'owner.tester'), term, **body).status_code == 403
    with_token = APIClient()
    with_token.credentials(HTTP_AUTHORIZATION=f'Token {Token.objects.create(user=agent).key}')
    assert with_token.patch(url, body, format='json').status_code == 403
    as_agent = APIClient()
    assert as_agent.login(username='theo', password='not-a-real-password')
    assert as_agent.patch(url, body, format='json').status_code == 403
    assert not RenewalTracking.objects.exists()


def test_a_draft_has_no_follow_ups(term):
    draft = renewal_of(term, status='Draft')
    assert patch(website(), draft, version='new', remark='x').json()['code'] == 'not_a_term'


@pytest.mark.parametrize('renewal', [
    {'status': 'Sent', 'start': date(2026, 1, 1)},  # sent, not signed
    {'status': 'Active', 'start': business_today() + timedelta(days=11)},  # signed, not running yet
])
def test_a_renewal_that_has_not_started_has_no_follow_ups(term, renewal, tmp_path):
    waiting = renewal_of(term, **renewal)
    for field in ('followup_1_on', 'reminder_sent_on'):
        assert patch(website(username=field), waiting, version='new', **{field: ago(1)}).json()['code'] == 'not_a_term'
    assert patch(website(), waiting, version='new', remark='Signed by the GM').status_code == 200
    RenewalTracking.objects.all().delete()
    assert 'SKIPPED:renewal that has not started' in run('--file', seed_file(tmp_path, (waiting, {'followup_1_on': ago(9)})))
    assert patch(website(username='third.person'), term, version='new', followup_1_on=ago(1)).status_code == 200


def test_a_running_renewal_is_a_term_itself(term):
    running = renewal_of(term, status='Active', start=business_today() - timedelta(days=300))
    assert patch(website(), running, version='new', followup_1_on=ago(1)).status_code == 200


def test_the_page_shows_what_is_noted_without_extra_queries(term):
    other = contract(term.company, term.end_date)
    RenewalTracking.objects.create(contract=term, followup_1_on=date(2026, 11, 2), remark='Call again')
    with CaptureQueriesContext(connection) as noted:
        rows = {r['contract_number']: r for r in build_renewals_view(year=term.end_date.year, view='open', basis='calendar')['rows']}
    assert not [q for q in noted if 'FROM "crm_app_renewaltracking"' in q['sql']]
    assert rows[term.contract_number]['tracking']['followup_1_on'] == '2026-11-02'
    assert rows[other.contract_number]['tracking']['version'] == 'new'
    assert set(rows[other.contract_number]['tracking']) == {*FIELDS, 'updated_at', 'updated_by', 'version'}


@pytest.mark.skipif(connection.vendor == 'sqlite', reason='SQLite has no row locks')
def test_two_first_notes_at_once_keep_one(term):
    codes, start = [], threading.Barrier(2)
    apis = [website(username='first.person'), website(username='second.person')]

    def save(api, text):
        start.wait()
        codes.append(patch(api, term, version='new', remark=text).status_code)
        connections.close_all()

    threads = [threading.Thread(target=save, args=(api, text)) for api, text in zip(apis, ('one', 'two'))]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [200, 409]
    assert RenewalTracking.objects.get().remark in ('one', 'two')


# ------------------------------------------------------------------ work list


def test_the_work_list_has_the_facts_of_each_term(agent):
    co = company('Lagoon Resort')
    lapsed = contract(co, date(2025, 11, 30), contract_number='HK-A')
    sent = contract(co, date(2026, 11, 29), contract_number='HK-B')
    renewal = renewal_of(sent, status='Sent', sent_date=date(2026, 11, 3), contract_number='HK-C')
    auto = contract(company('Pier Bar'), date(2026, 12, 31), auto_renew=True, contract_number='HK-D')
    contract(co, date(2027, 1, 1), contract_number='HK-LATER')
    contract(co, date(2025, 10, 31), contract_number='HK-TOO-OLD')
    RenewalTracking.objects.create(contract=auto, reminder_sent_on=date(2026, 11, 10))
    data = build_worklist(today=TODAY)
    assert data['window'] == {'start': '2025-11-01', 'end': '2026-12-31'}
    terms = {t['contract_number']: t for t in data['terms']}
    assert set(terms) == {'HK-A', 'HK-B', 'HK-D'}
    assert (terms['HK-B']['state'], terms['HK-B']['renewal']['sent_date']) == ('sent', '2026-11-03')
    assert terms['HK-B']['renewal']['contract_number'] == renewal.contract_number
    assert terms['HK-B']['renewal_type'] == 'renew'
    assert (terms['HK-D']['renewal_type'], terms['HK-D']['renewal_month']) == ('auto', '2027-01')
    assert terms['HK-D']['tracking']['reminder_sent_on'] == '2026-11-10'
    assert terms['HK-A']['contract_id'] == str(lapsed.pk)
    fresh = tool(agent, 'renewal_worklist', contract_id=str(lapsed.pk))
    assert [t['contract_number'] for t in fresh['terms']] == ['HK-A']
    assert build_worklist(today=TODAY, company_id=str(auto.company_id))['count'] == 1


def test_the_work_list_agrees_with_the_page():
    co = company('Same Answer Hotel')
    for end in (date(2026, 11, 20), date(2026, 11, 25)):
        invoice(renewal_of(contract(co, end)), 'Paid')
    page = {r['contract_id']: r['renewal']['state'] for r in build_renewals_view(year=2026, month=11, today=TODAY)['rows']}
    mine = {t['contract_id']: t['state'] for t in build_worklist(today=TODAY)['terms']}
    assert page and {k: mine[k] for k in page} == page


def test_the_work_list_names_what_a_person_should_look_at_first():
    def item(name, *, renewals=(), **over):
        made = contract(company(name), date(2026, 11, 29), contract_number=f'HK-{name}', **over)
        for status in renewals:
            renewal_of(made, status=status)
        return made
    item('Plain')
    item('Declined', renewals=['Cancelled'])
    item('Renewed', status='Renewed')
    item('Addon', lifecycle_type='addon')
    item('Trial', notes='Free trial, then a yearly contract')
    item('Short', start=date(2026, 10, 30))
    item('Gone', lifecycle_type='churn')
    inactive = item('Inactive')
    type(inactive.company).objects.filter(pk=inactive.company_id).update(is_active=False)
    WinBackCandidate.objects.create(company=item('Left').company, churned_on=date(2026, 10, 1))
    WinBackCandidate.objects.create(company=item('Back').company, churned_on=date(2026, 1, 1), status='won_back')
    terms = {t['company']: t for t in build_worklist(today=TODAY)['terms']}
    assert {k: t['doubts'] for k, t in terms.items() if t['doubts']} == {
        'Trial': ['looks_like_trial'], 'Short': ['looks_like_trial'], 'Gone': ['churn_recorded'],
        'Inactive': ['company_inactive'], 'Left': ['churn_recorded']}
    assert (terms['Declined']['state'], terms['Declined']['state_reason']) == ('lost', 'renewal_cancelled')
    assert (terms['Renewed']['state'], terms['Renewed']['renewal']) == ('renewed_unlinked', None)
    assert [k for k, t in terms.items() if t['is_addon']] == ['Addon']


def test_the_work_list_can_look_further_ahead():
    contract(company('Later Hotel'), date(2027, 6, 30), contract_number='HK-JUNE')
    assert build_worklist(today=TODAY)['count'] == 0
    far = build_worklist(today=TODAY, months_ahead=12)
    assert (far['window']['end'], [t['contract_number'] for t in far['terms']]) == ('2027-11-30', ['HK-JUNE'])


def test_bad_work_list_parameters_are_named(agent):
    for arguments in ({'months_back': 99}, {'months_ahead': 0}, {'months_ahead': 25}, {'company_id': 'x'}, {'contract_id': 'x'}):
        text = rpc(agent, 'tools/call', {'name': 'renewal_worklist', 'arguments': arguments})['content'][0]['text']
        assert text.startswith('Error: ')


# ------------------------------------------------------------------ the agent writes


def test_the_write_tool_is_absent_until_switched_on(agent, term):
    assert 'renewal_worklist' in names(agent)
    assert 'record_renewal_progress' not in names(agent)
    from crm_app.renewal_mcp_tools import record_renewal_progress
    assert json.loads(record_renewal_progress(str(term.pk), 'new', remark='x'))['ok'] is False
    assert not RenewalTracking.objects.exists()


def test_the_agent_notes_a_follow_up(agent, term, writes_on):
    assert 'record_renewal_progress' in names(agent)
    before = Contract.objects.filter(pk=term.pk).values().get()
    args = {'contract_id': str(term.pk), 'version': 'new', 'followup_1_on': ago(0)}
    first = tool(agent, 'record_renewal_progress', **args)
    assert (first['ok'], first['changed']) == (True, True)
    again = tool(agent, 'record_renewal_progress', **args)
    assert (again['ok'], again['changed']) == (True, False)
    assert Contract.objects.filter(pk=term.pk).values().get() == before
    row = AuditLog.objects.get(model_name='RenewalTracking')
    assert (row.user, row.additional_data['tool']) == (agent, 'record_renewal_progress')
    observed = AgentRequest.objects.filter(tool='record_renewal_progress')
    assert {(r.principal, r.collection) for r in observed} == {('theo', 'renewaltracking')}


def test_the_agent_does_not_overwrite_what_a_person_noted_meanwhile(agent, term, writes_on):
    patch(website(), term, version='new', remark='Do not write to them before Friday')
    refused = tool(agent, 'record_renewal_progress', contract_id=str(term.pk), version='new', remark='Follow-up 1 sent')
    assert (refused['ok'], refused['code']) == (False, 'changed')
    assert refused['current']['remark'] == 'Do not write to them before Friday'
    assert tracking_of(Contract.objects.get(pk=term.pk))['remark'] == 'Do not write to them before Friday'


def test_the_agent_fills_an_empty_date_but_changes_none(agent, term, writes_on):
    noted = patch(website(), term, version='new', followup_1_on=ago(9)).json()['tracking']
    args = {'contract_id': str(term.pk), 'version': noted['version']}
    refused = tool(agent, 'record_renewal_progress', **args, followup_1_on=ago(2))
    assert (refused['ok'], refused['code']) == (False, 'date_noted')
    both = tool(agent, 'record_renewal_progress', **args, followup_1_on=ago(8), followup_2_on=ago(1))
    assert both['code'] == 'date_noted'
    assert RenewalTracking.objects.get().followup_2_on is None
    mine = tool(agent, 'record_renewal_progress', **args, followup_1_on=ago(9), followup_2_on=ago(1))
    assert mine['ok'] is True
    again = tool(agent, 'record_renewal_progress', contract_id=str(term.pk), version=mine['tracking']['version'], followup_2_on=ago(0))
    assert again['code'] == 'date_noted'


@pytest.mark.parametrize('days, code', [(14, None), (15, 'too_old'), (-1, 'invalid')])
def test_the_agent_notes_only_recent_dates(agent, term, writes_on, days, code):
    reply = tool(agent, 'record_renewal_progress', contract_id=str(term.pk), version='new', followup_1_on=ago(days))
    assert (reply['ok'], reply.get('code')) == (code is None, code)


@pytest.mark.parametrize('username', sorted(u for u in agent_policy.USERNAME_TO_PRINCIPAL if u != 'theo'))
def test_other_agents_are_refused(username, term, writes_on):
    other = User.objects.create_user(username=username, password='not-a-real-password', role='Admin')
    reply = tool(other, 'record_renewal_progress', contract_id=str(term.pk), version='new', remark='x')
    assert (reply['ok'], reply['code']) == (False, 'not_allowed')


def test_a_person_with_a_token_uses_the_page_instead(term, writes_on):
    person = User.objects.create_user(username='some.person', password='not-a-real-password', role='Admin')
    assert tool(person, 'record_renewal_progress', contract_id=str(term.pk), version='new', remark='x')['ok'] is False


def test_the_agent_rule_has_no_contract_field_and_no_music_off():
    rule = agent_policy.PRINCIPALS['theo'].update['renewaltracking']
    assert rule.fields == set(FIELDS) - {'music_off_on'}


# ------------------------------------------------------------------ import


def run(*args):
    out = StringIO()
    with override_settings(SECRET_KEY=SECRET):
        call_command('import_renewal_tracking', *args, stdout=out)
    return out.getvalue()


def seed_file(tmp_path, *entries):
    path = tmp_path / 'seed.json'
    path.write_text(json.dumps({'format': 'renewal-tracking/v1', 'entries': [
        {'contract_id': str(term.pk), 'values': values} for term, values in entries]}))
    return str(path)


def plan_of(text):
    return text.strip().rsplit(' ', 1)[1]


def test_import_fills_only_what_is_empty_and_can_be_undone(term, tmp_path):
    noted = contract(term.company, term.end_date)
    RenewalTracking.objects.create(contract=noted, followup_1_on=date(2026, 11, 2))
    path = seed_file(tmp_path, (term, {'followup_1_on': '2026-10-01', 'remark': 'Private words'}),
                     (noted, {'followup_1_on': '2026-10-09'}))
    dry = run('--file', path)
    assert 'WRITE=1' in dry and 'SKIPPED:something' in dry and 'Private words' not in dry
    assert RenewalTracking.objects.count() == 1
    with pytest.raises(CommandError, match='STOPPED'):
        run('--file', path, '--execute', '--plan', '0' * 64)
    done = run('--file', path, '--execute', '--plan', plan_of(dry))
    row = RenewalTracking.objects.get(contract=term)
    assert (row.followup_1_on, row.remark) == (date(2026, 10, 1), 'Private words')
    assert RenewalTracking.objects.get(contract=noted).followup_1_on == date(2026, 11, 2)
    assert 'ALREADY=1' in run('--file', path)
    batch = plan_of(done)
    back = run('--revert', batch)
    run('--revert', batch, '--execute', '--plan', plan_of(back))
    row.refresh_from_db()
    assert (row.followup_1_on, row.remark) == (None, '')


def test_import_undo_leaves_what_was_changed_since(term, tmp_path):
    path = seed_file(tmp_path, (term, {'remark': 'From the sheet'}))
    batch = plan_of(run('--file', path, '--execute', '--plan', plan_of(run('--file', path))))
    RenewalTracking.objects.filter(contract=term).update(remark='Typed by a person')
    assert 'SKIPPED:changed since' in run('--revert', batch)


def test_import_undo_restores_the_fields_nobody_touched(term, tmp_path):
    path = seed_file(tmp_path, (term, {'followup_1_on': '2026-10-01', 'music_off_on': '2026-12-01', 'remark': 'From the sheet'}))
    batch = plan_of(run('--file', path, '--execute', '--plan', plan_of(run('--file', path))))
    stored = tracking_of(Contract.objects.get(pk=term.pk))
    assert patch(website(), term, version=stored['version'], remark='Typed by a person').status_code == 200
    dry = run('--revert', batch)
    assert 'WRITE=1' in dry and 'changed since, stays: remark' in dry
    run('--revert', batch, '--execute', '--plan', plan_of(dry))
    row = RenewalTracking.objects.get()
    assert (row.followup_1_on, row.music_off_on, row.remark) == (None, None, 'Typed by a person')


def test_import_undo_leaves_no_gap_in_the_follow_ups(term, tmp_path):
    path = seed_file(tmp_path, (term, {'followup_1_on': '2026-10-01', 'remark': 'From the sheet'}))
    batch = plan_of(run('--file', path, '--execute', '--plan', plan_of(run('--file', path))))
    RenewalTracking.objects.update(followup_2_on=date(2026, 10, 8))
    run('--revert', batch, '--execute', '--plan', plan_of(run('--revert', batch)))
    row = RenewalTracking.objects.get()
    assert (row.followup_1_on, row.followup_2_on, row.remark) == (date(2026, 10, 1), date(2026, 10, 8), '')


@pytest.mark.parametrize('remark, private', [
    ('Agreed at USD 900 a year', True), ('1,160.00 for four zones', True), ('asks for 10% off', True), ('wants a discount', True),
    ('\u0e3f12000', True), ('15000 per year', True), ('write to gm@example.com', True), ('call +66 2 123 4567', True),
    ('call 081-234-5678', True), ('call 0812345678', True),
    ('Waiting for the new GM', False), ('sent again 05/12/2026', False), ('see HK-CT26145 and TH260411', False),
    ('closed 2026-12-01 to 2027-02-28', False), ('4 zones, 2 players', False), ('moves to 2027', False),
])
def test_remarks_with_money_or_contacts_are_held_back(term, tmp_path, remark, private):
    assert looks_private(remark) is private
    if private:
        with pytest.raises(CommandError, match='entry 0: the remark looks like'):
            run('--file', seed_file(tmp_path, (term, {'remark': remark})))


def test_import_refuses_clear_text_on_render(term, tmp_path, monkeypatch):
    monkeypatch.setenv('RENDER', 'true')
    with pytest.raises(CommandError, match='sealed'):
        run('--file', seed_file(tmp_path, (term, {'remark': 'x'})))

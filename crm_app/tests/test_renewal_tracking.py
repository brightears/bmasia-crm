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
from crm_app.models import AgentRequest, AuditLog, Contract, RenewalTracking, User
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


def test_bad_work_list_parameters_are_named(agent):
    for arguments in ({'months_back': 99}, {'company_id': 'x'}, {'contract_id': 'x'}):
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


def test_import_refuses_clear_text_on_render(term, tmp_path, monkeypatch):
    monkeypatch.setenv('RENDER', 'true')
    with pytest.raises(CommandError, match='sealed'):
        run('--file', seed_file(tmp_path, (term, {'remark': 'x'})))

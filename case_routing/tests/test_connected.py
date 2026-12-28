"""The app inside the project: off by default, and invisible to people until a case exists."""
import json

import pytest
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext

from bmasia_crm import settings as project
from case_routing.models import CaseRoutingRule, RoutedCase
from case_routing.permissions import NOT_YOURS, USE_HANDOVER, mcp_case_refusal
from case_routing.services import rekey_moved_cases, resolve_case
from case_routing.tests.conftest import FakeRequest
from case_routing.tests.test_agents import website
from crm_app import mcp
from crm_app.agent_policy import CREATE, DELETE, PRINCIPALS, UPDATE, evaluate
from crm_app.models import Company, Ticket

TICKETS = '/api/v1/tickets/'
CASE_TOOLS = {'open_case', 'list_my_cases', 'add_case_note', 'resolve_case', 'hand_over_case'}


def test_everything_is_off_unless_the_server_says_otherwise():
    assert (project.CASE_ROUTING_ENABLED, project.CASE_NOTIFICATIONS_ENABLED) == (False, False)
    assert project.CASE_NOTIFICATION_ALLOWED_DOMAINS == ['bmasiamusic.com']
    assert (project.CASE_REMINDER_AFTER_HOURS, project.CASE_NOTIFICATION_MIN_GAP_MINUTES) == ('48', '60')
    assert project.CASE_LINK_BASE_URL.startswith('https://')
    # The project's own server was built with the switch off.
    assert not CASE_TOOLS & {tool.name for tool in mcp.mcp_server._tool_manager.list_tools()}


@pytest.mark.parametrize('switches', [False, True])
def test_a_persons_ticket_works_as_before(staff, company, switches):
    with override_settings(CASE_ROUTING_ENABLED=switches, CASE_NOTIFICATIONS_ENABLED=switches):
        client = website(staff['tech-person'])
        made = client.post(TICKETS, {'subject': 'By hand', 'description': 'x', 'company': str(company.pk)},
                           format='json')
        assert made.status_code == 201, made.content
        page = f"{TICKETS}{made.json()['id']}/"
        assert client.post(f'{page}assign/', {'user_id': str(staff['finance-person'].pk)},
                           format='json').status_code == 200
        assert client.post(f'{page}add_comment/', {'text': 'Called'}, format='json').status_code in (200, 201)
        changed = client.patch(page, {'status': 'resolved', 'category': 'billing'}, format='json')
        assert (changed.status_code, changed.json()['status'], changed.json()['case']) == (200, 'resolved', None)
        assert Ticket.objects.get().assigned_to == staff['finance-person']
        refused = client.delete(page)  # it has a comment, which the guard on deletes protects
        assert (refused.status_code, 'case' in refused.content.decode().lower()) == (409, False), refused.content
        plain = Ticket.objects.create(company=company, subject='Empty', description='x')
        assert client.delete(f'{TICKETS}{plain.pk}/').status_code == 204
    assert (RoutedCase.objects.count(), mail.outbox) == (0, [])


def test_the_website_shows_the_case_and_the_evidence_only_on_the_ticket(open_case, staff):
    case = open_case().case
    client = website(staff['finance-person'])
    listed, = client.get(TICKETS).json()['results']
    assert (listed['case']['person_name'], listed['case']['evidence']) == ('Tech', None)
    shown = client.get(f'{TICKETS}{case.ticket_id}/').json()['case']
    assert shown['evidence'][0]['quote'] == 'No music since 8'
    assert website(staff['music-agent']).get(f'{TICKETS}{case.ticket_id}/').json()['case']['evidence'] is None


def test_a_page_of_tickets_needs_no_query_per_case(open_case, staff):
    client = website(staff['tech-person'])

    def queries():
        with CaptureQueriesContext(connection) as seen:
            assert client.get(TICKETS).status_code == 200
        return len(seen)
    open_case('music_design')
    before = queries()
    for _ in range(4):
        open_case('music_design')
    assert queries() == before


def test_an_agent_leaves_the_cases_of_others_alone_on_every_ticket_route(open_case, staff, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    ticket = open_case().ticket
    note = ticket.comments.create(author=staff['tech-person'], text='Mine')
    agent, person = website(staff['music-agent']), website(staff['finance-person'])
    page = f'{TICKETS}{ticket.pk}/'

    def attempts(client):
        upload = {'ticket': str(ticket.pk), 'file': SimpleUploadedFile('a.txt', b'x')}
        return [
            client.patch(page, {'priority': 'low'}, format='json').status_code,
            client.post(f'{page}add_comment/', {'text': 'x'}, format='json').status_code,
            client.post(f'{page}assign/', {'user_id': str(staff['tech-person'].pk)}, format='json').status_code,
            client.post('/api/v1/ticket-comments/', {'ticket': str(ticket.pk), 'text': 'x'}, format='json').status_code,
            client.patch(f'/api/v1/ticket-comments/{note.pk}/', {'text': 'y'}, format='json').status_code,
            client.post('/api/v1/ticket-attachments/', upload, format='multipart').status_code,
        ]
    assert attempts(agent) == [403, 403, 403, 403, 404, 403]  # it does not even see the note
    assert all(code in (200, 201) for code in attempts(person))
    assert agent.delete(page).status_code == 403


# ------------------------------------------------------------------ the general MCP tools


@pytest.fixture
def raw():
    """Call an MCP tool as an account and get its reply as text."""
    from mcp_server.djangomcp import django_request_ctx

    def call(user, tool, *arguments, **named):
        token = django_request_ctx.set(FakeRequest(user))
        try:
            return tool(*arguments, **named)
        finally:
            django_request_ctx.reset(token)
    return call


def test_update_record_keeps_an_agent_to_its_own_cases(open_case, staff, raw):
    ticket = open_case().ticket
    version = Ticket.objects.get().updated_at.isoformat()
    change = ('ticket', str(ticket.pk), json.dumps({'priority': 'low'}))
    agent, holder = staff['music-agent'], staff['tech-person']
    assert raw(agent, mcp.update_record, *change) == f'Error: {NOT_YOURS}'
    assert raw(agent, mcp.update_record, *change, expected_version=version,
               expected_values='{"priority": "medium"}') == f'Error: {NOT_YOURS}'
    assert raw(agent, mcp.delete_record, 'ticket', str(ticket.pk)) == f'Error: {NOT_YOURS}'
    assert Ticket.objects.get().priority == 'medium'
    away = json.dumps({'assigned_to': str(agent.pk)})
    assert raw(holder, mcp.update_record, 'ticket', str(ticket.pk), away) == f'Error: {USE_HANDOVER}'
    raw(holder, mcp.update_record, *change)
    assert Ticket.objects.get().priority == 'low'


def test_the_general_tools_treat_a_plain_ticket_as_before(company, staff, raw):
    ticket = Ticket.objects.create(company=company, subject='By hand', description='x')
    agent = staff['music-agent']
    raw(agent, mcp.update_record, 'ticket', str(ticket.pk), json.dumps({'priority': 'low', 'category': 'billing'}))
    ticket.refresh_from_db()
    assert (ticket.priority, ticket.category) == ('low', 'billing')
    assert raw(agent, mcp_case_refusal, 'ticket', 'no-uuid') == raw(agent, mcp_case_refusal, 'ticket', ticket.pk, '{') == ''
    raw(agent, mcp.delete_record, 'ticket', str(ticket.pk))
    assert not Ticket.objects.exists()


def test_the_agent_policy_lets_every_active_agent_work_on_cases():
    for principal in PRINCIPALS.values():
        verdicts = [evaluate(principal, verb, 'case', ()) == ([], '') for verb in (CREATE, UPDATE, DELETE)]
        assert verdicts == [not principal.retired, not principal.retired, False], principal.name
    assert evaluate(PRINCIPALS['vera'], UPDATE, 'contact', ('title',))[0]  # nothing else was opened


# ------------------------------------------------------------------ the merge of two companies


def test_a_company_merge_takes_rules_and_cases_along(open_case, staff, company):
    """The order a merge has to keep: the rules, the tickets, then the keys."""
    twin = Company.objects.create(name='Example Riverside Hotel (copy)', billing_entity='BMAsia Limited')
    CaseRoutingRule.objects.create(name='Riverside', company=twin, person=staff['finance-person'])
    moved = open_case(company=twin, matter_key='thread-1').case
    closed = open_case(company=twin, matter_key='thread-2').case
    resolve_case(closed, actor=staff['finance-person'], note='Done')

    CaseRoutingRule.objects.filter(company=twin).update(company=company)
    Ticket.objects.filter(company=twin).update(company=company)
    assert rekey_moved_cases(company) == {'cases': 2, 'conflicts': []}
    twin.delete()  # nothing holds it back any more

    assert RoutedCase.objects.get(pk=moved.pk).person == staff['finance-person']
    assert open_case(company=company, matter_key='thread-1').case.pk == moved.pk
    assert open_case('sales', company=company).case.person == staff['finance-person']

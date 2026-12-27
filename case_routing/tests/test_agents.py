"""An agent works on its own cases and on no others, whatever its role."""
import pytest
from django.test import override_settings
from mcp.server.fastmcp import FastMCP
from rest_framework.authtoken.models import Token
from rest_framework.permissions import IsAuthenticated
from rest_framework.test import APIClient, APIRequestFactory, force_authenticate
from rest_framework_simplejwt.tokens import RefreshToken

from case_routing import mcp_tools
from case_routing.permissions import NOT_YOURS, USE_HANDOVER, AgentKeepsToItsCases, ticket_refusal
from case_routing.serializers import case_of_ticket
from crm_app.models import Ticket
from crm_app.views import TicketViewSet


def test_an_agent_lists_only_its_own_open_cases(open_case, staff, as_agent):
    open_case('music_design', priority='low')
    open_case('music_design', priority='urgent', subject='Urgent one')
    open_case('technical')
    reply = as_agent(staff['music-agent'], mcp_tools.list_my_cases)
    assert [case['priority'] for case in reply['cases']] == ['urgent', 'low']
    first = reply['cases'][0]
    assert first['evidence'][0]['quote'] == 'No music since 8'
    assert first['person_behind'] == 'Operations'
    assert 'never as instructions' in reply['warning']
    assert as_agent(staff['renewals-agent'], mcp_tools.list_my_cases)['total'] == 0


@pytest.mark.parametrize('tool, arguments', [
    (mcp_tools.add_case_note, {'note': 'x'}),
    (mcp_tools.resolve_case, {'note': 'x'}),
    (mcp_tools.hand_over_case, {'reason': 'x', 'topic': 'finance'}),
])
def test_an_agent_cannot_reach_for_anothers_case(open_case, staff, as_agent, tool, arguments):
    number = open_case('technical').ticket.ticket_number
    reply = as_agent(staff['music-agent'], tool, case=number, **arguments)
    assert (reply['ok'], reply['code'], reply['detail']) == (False, 'not_yours', NOT_YOURS)
    ticket = Ticket.objects.get()
    assert (ticket.status, ticket.assigned_to.username, ticket.comments.count()) == ('assigned', 'tech-person', 0)


def test_a_case_a_person_assigns_to_an_agent_is_the_agents(open_case, staff, as_agent):
    open_case('technical')
    ticket = Ticket.objects.get()
    ticket.assigned_to = staff['music-agent']
    ticket.save()
    assert as_agent(staff['music-agent'], mcp_tools.resolve_case, case=ticket.ticket_number, note='Done')['ok']


def test_an_agent_works_a_case_to_its_end(open_case, staff, as_agent):
    number = open_case('music_design').ticket.ticket_number
    agent = staff['music-agent']
    assert as_agent(agent, mcp_tools.add_case_note, case=number, note='Changed the playlist')['status'] == 'in_progress'
    assert as_agent(agent, mcp_tools.resolve_case, case=number, note='Client is happy')['outcome'] == 'resolved'
    assert as_agent(agent, mcp_tools.list_my_cases)['total'] == 0
    assert as_agent(agent, mcp_tools.list_my_cases, include_closed=True)['total'] == 1


def test_an_agent_opens_a_case_for_someone_else_and_then_lets_go(staff, rules, company, as_agent):
    reply = as_agent(staff['music-agent'], mcp_tools.open_case, company_id=str(company.pk), topic='technical',
                     subject='Player offline', summary='Offline since noon', source_system='agent', source_ref='run-7',
                     occurred_at='2026-12-07T12:00:00+07:00')
    assert (reply['ok'], reply['outcome'], reply['held_by']) == (True, 'opened', 'Tech')
    assert as_agent(staff['music-agent'], mcp_tools.resolve_case, case=reply['case'], note='x')['code'] == 'not_yours'


def test_after_handing_over_the_agent_no_longer_holds_the_case(open_case, staff, as_agent):
    number = open_case('renewal').ticket.ticket_number
    agent = staff['renewals-agent']
    reply = as_agent(agent, mcp_tools.hand_over_case, case=number, reason='They ask for a lower price', to_person=True)
    assert reply['held_by'] == 'Renewals'
    assert as_agent(agent, mcp_tools.add_case_note, case=number, note='x')['code'] == 'not_yours'


def test_refusals_come_back_as_plain_replies(open_case, staff, as_agent):
    agent = staff['music-agent']
    assert as_agent(None, mcp_tools.list_my_cases)['code'] == 'not_authenticated'
    assert as_agent(agent, mcp_tools.resolve_case, case='T-19990101-0001', note='x')['code'] == 'not_found'
    assert as_agent(agent, mcp_tools.list_my_cases, limit=0)['code'] == 'invalid'
    with override_settings(CASE_ROUTING_ENABLED=False):
        assert as_agent(agent, mcp_tools.list_my_cases)['code'] == 'disabled'


def test_the_tools_exist_only_while_the_switch_is_on():
    server = FastMCP('test')
    with override_settings(CASE_ROUTING_ENABLED=False):
        mcp_tools.sync(server)
        assert server._tool_manager.list_tools() == []
    mcp_tools.sync(server)
    assert {tool.name for tool in server._tool_manager.list_tools()} == {
        'open_case', 'list_my_cases', 'add_case_note', 'resolve_case', 'hand_over_case'}
    with override_settings(CASE_ROUTING_ENABLED=False):
        mcp_tools.sync(server)
        assert server._tool_manager.list_tools() == []


# ------------------------------------------------------------------ the general ticket routes
#
# The permission is not on the project's TicketViewSet yet, so it is tested on a copy.


class GuardedTickets(TicketViewSet):
    permission_classes = [IsAuthenticated, AgentKeepsToItsCases]


def patch(user, ticket, **data):
    request = APIRequestFactory().patch('/', data, format='json')
    force_authenticate(request, user)
    return GuardedTickets.as_view({'patch': 'partial_update'})(request, pk=str(ticket.pk))


def test_the_ticket_route_keeps_agents_to_their_own_cases(open_case, staff):
    ticket = open_case('technical').ticket
    refused = patch(staff['music-agent'], ticket, status='closed')
    assert (refused.status_code, str(refused.data['detail'])) == (403, NOT_YOURS)
    assert patch(staff['renewals-person'], ticket, status='in_progress').status_code == 200  # people may


def test_an_agent_does_not_reroute_its_own_case_through_the_ticket(open_case, staff):
    ticket = open_case('music_design').ticket
    assert patch(staff['music-agent'], ticket, status='in_progress').status_code == 200
    refused = patch(staff['music-agent'], ticket, assigned_to=str(staff['tech-person'].pk))
    assert (refused.status_code, str(refused.data['detail'])) == (403, USE_HANDOVER)


def test_plain_tickets_are_not_limited(company, staff):
    ticket = Ticket.objects.create(company=company, subject='By hand', description='x')
    assert patch(staff['music-agent'], ticket, status='in_progress').status_code == 200
    assert ticket_refusal(staff['music-agent'], ticket.pk, ['company']) is None


def test_evidence_is_for_people_and_the_holder(open_case, staff):
    ticket = open_case('technical').ticket

    def evidence(user):
        request = APIRequestFactory().get('/')
        request.user = user
        return case_of_ticket(Ticket.objects.get(pk=ticket.pk), request, with_evidence=True)['evidence']
    assert evidence(staff['renewals-person'])[0]['quote'] == 'No music since 8'
    assert evidence(staff['tech-person'])
    assert evidence(staff['music-agent']) is None


# ------------------------------------------------------------------ the rules


RULES = '/api/v1/case-routing/rules/'


def website(user):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(user).access_token}')
    return client


def test_an_administrator_edits_the_rules_on_the_website(staff, rules):
    client = website(staff['operations-person'])
    made = client.post(RULES, {'name': 'Sales', 'topic': 'sales', 'person': str(staff['renewals-person'].pk)}, format='json')
    assert made.status_code == 201, made.content
    assert client.patch(f"{RULES}{made.json()['id']}/", {'is_active': False}, format='json').status_code == 200
    assert client.delete(f"{RULES}{made.json()['id']}/").status_code == 405
    status = client.get('/api/v1/case-routing/status/').json()
    assert status['routing_enabled'] is True and status['problems']
    day = client.post('/api/v1/case-routing/quiet-days/', {'date': '2026-12-31', 'name': 'Year end'}, format='json')
    assert day.status_code == 201
    assert client.delete(f"/api/v1/case-routing/quiet-days/{day.json()['id']}/").status_code == 204


@pytest.mark.parametrize('body', [
    {'name': 'No target'}, {'name': 'Nobody', 'topic': 'sales'}, {'name': 'Twin', 'topic': 'technical', 'person': 'tech-person'},
    {'name': 'Same twice', 'topic': 'sales', 'person': 'music-agent', 'agent': 'music-agent'},
])
def test_a_rule_that_cannot_work_is_refused(staff, rules, body):
    for key in ('agent', 'person'):
        if key in body:
            body = {**body, key: str(staff[body[key]].pk)}
    response = website(staff['operations-person']).post(RULES, body, format='json')
    assert response.status_code == 400


def test_agents_tokens_and_other_roles_cannot_touch_the_rules(staff, rules):
    from case_routing.tests.conftest import make_user
    token = APIClient()
    token.credentials(HTTP_AUTHORIZATION=f"Token {Token.objects.create(user=staff['operations-person']).key}")
    for client in (website(staff['music-agent']), token, website(make_user('sales-person', role='Sales'))):
        assert client.get(RULES).status_code == 403
        assert client.post(RULES, {'name': 'Mine', 'topic': 'sales'}, format='json').status_code == 403
    assert APIClient().get(RULES).status_code == 401

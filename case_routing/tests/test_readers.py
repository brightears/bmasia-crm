"""The notes and files of a case are for people and for its holder; so are its help articles."""
import pytest
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from case_routing.models import CaseRoutingRule
from case_routing.permissions import NOT_YOURS, mcp_case_refusal
from case_routing.tests.conftest import make_user
from case_routing.tests.test_agents import website
from case_routing.tests.test_connected import raw  # noqa: F401  (a fixture)
from crm_app import mcp
from crm_app.models import KBArticle, KBCategory, Ticket, TicketAttachment, TicketComment, TicketKBArticle

TICKETS, COMMENTS, FILES = '/api/v1/tickets/', '/api/v1/ticket-comments/', '/api/v1/ticket-attachments/'
ARTICLES, LINKS = '/api/v1/kb/articles/', '/api/v1/kb/ticket-articles/'


def by_token(user):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Token {Token.objects.get_or_create(user=user)[0].key}')
    return client


def with_notes(ticket, author):
    note = TicketComment.objects.create(ticket=ticket, author=author, text='The owner is unhappy', is_internal=True)
    file = TicketAttachment.objects.create(ticket=ticket, file='x.txt', name='photo.txt', size=1, uploaded_by=author)
    return note, file


def what_it_reads(client, ticket, note, file):
    """Which routes give the notes and files of the ticket to this reader."""
    def rows(url):
        reply = client.get(url)
        assert reply.status_code == 200, (url, reply.content)
        reply = reply.json()
        return reply['results'] if isinstance(reply, dict) else reply
    detail = client.get(f'{TICKETS}{ticket.pk}/').json()
    listed, = [row for row in rows(TICKETS) if row['id'] == str(ticket.pk)]
    timeline = client.get(f'/api/v1/companies/{ticket.company_id}/timeline/')
    assert timeline.status_code == 200, timeline.content
    searched = client.get(f'/api/v1/companies/{ticket.company_id}/timeline/?search=unhappy')
    return {
        'ticket': bool(detail['comments']) and bool(detail['attachments']),
        'ticket list': bool(listed['comments']) and bool(listed['attachments']),
        'comments': bool(rows(COMMENTS)), 'comments of the ticket': bool(rows(f'{COMMENTS}?ticket={ticket.pk}')),
        'one comment': client.get(f'{COMMENTS}{note.pk}/').status_code == 200,
        'files': bool(rows(FILES)), 'one file': client.get(f'{FILES}{file.pk}/').status_code == 200,
        'timeline': 'unhappy' in timeline.content.decode(), 'timeline search': 'on ticket' in searched.content.decode(),
    }


@pytest.fixture
def case(open_case, staff):
    ticket = open_case().ticket
    return (ticket, *with_notes(ticket, staff['tech-person']))


def test_an_agent_reads_no_notes_or_files_of_a_case_it_does_not_hold(case, staff):
    for client in (website(staff['music-agent']), by_token(staff['music-agent']), by_token(make_user('service'))):
        assert not any(what_it_reads(client, *case).values()), what_it_reads(client, *case)


def test_people_read_them_as_before(case, staff):
    assert all(what_it_reads(website(staff['finance-person']), *case).values())
    Token.objects.create(user=staff['finance-person'])  # holding a token does not make a person an agent
    assert all(what_it_reads(website(staff['finance-person']), *case).values())


def test_the_agent_that_holds_the_case_reads_them(open_case, staff):
    ticket = open_case('music_design').ticket
    case = (ticket, *with_notes(ticket, staff['operations-person']))
    assert all(what_it_reads(by_token(staff['music-agent']), *case).values())


def test_a_plain_ticket_is_open_to_every_agent(company, staff):
    ticket = Ticket.objects.create(company=company, subject='By hand', description='x')
    case = (ticket, *with_notes(ticket, staff['tech-person']))
    assert all(what_it_reads(by_token(staff['music-agent']), *case).values())


def test_the_ticket_tools_of_the_mcp_server_carry_no_notes_or_files():
    assert not {'comments', 'attachments', 'kb_articles', 'routed_case'} & set(mcp.TicketQuery.fields)
    assert not {'ticketcomment', 'ticketattachment', 'ticketkbarticle'} & set(mcp._COLLECTION_MAP)


# ------------------------------------------------------------------ help articles


@pytest.fixture
def articles(staff):
    category = KBCategory.objects.create(name='Players', slug='players')
    return [KBArticle.objects.create(title=f'Restart {n}', content='x', author=staff['tech-person'],
                                     category=category) for n in range(3)]


def in_every_form(ticket):
    """All the ways the API reads a ticket id, and some it does not read."""
    return [str(ticket.pk), ticket.pk.int, ticket.pk.hex, f'{{{ticket.pk}}}', f'urn:uuid:{ticket.pk}',
            str(ticket.pk).upper(), f' {ticket.pk} ', str(ticket.pk.int), [str(ticket.pk)], [ticket.pk.int],
            {'id': str(ticket.pk)}, 'junk', 1.5]


def link_changes(client, ticket, articles, link):
    return [
        client.post(f'{ARTICLES}{articles[0].pk}/link_to_ticket/', {'ticket_id': str(ticket.pk)}, format='json').status_code,
        client.post(LINKS, {'ticket': str(ticket.pk), 'article': str(articles[1].pk)}, format='json').status_code,
        client.patch(f'{LINKS}{link.pk}/', {'is_helpful': True}, format='json').status_code,
        client.delete(f'{LINKS}{link.pk}/').status_code,
    ]


def test_an_agent_links_no_help_article_to_a_case_it_does_not_hold(open_case, staff, articles, company):
    ticket = open_case().ticket
    link = TicketKBArticle.objects.create(ticket=ticket, article=articles[2])
    for client in (website(staff['music-agent']), by_token(staff['music-agent'])):
        assert link_changes(client, ticket, articles, link) == [403] * 4
    # Nor by moving a link over from a ticket it may work on.
    plain = Ticket.objects.create(company=company, subject='By hand', description='x')
    own = TicketKBArticle.objects.create(ticket=plain, article=articles[0])
    moved = website(staff['music-agent']).patch(f'{LINKS}{own.pk}/', {'ticket': str(ticket.pk)}, format='json')
    assert moved.status_code == 403
    assert list(ticket.kb_articles.values_list('article', 'is_helpful')) == [(articles[2].pk, None)]


@pytest.mark.parametrize('reader, topic', [('finance-person', 'technical'), ('music-agent', 'music_design'),
                                           ('music-agent', None)])
def test_people_the_holder_and_plain_tickets_keep_their_links(open_case, staff, articles, company, reader, topic):
    ticket = open_case(topic).ticket if topic else Ticket.objects.create(company=company, subject='x', description='x')
    link = TicketKBArticle.objects.create(ticket=ticket, article=articles[2])
    assert link_changes(website(staff[reader]), ticket, articles, link) == [201, 201, 200, 204]


def test_no_form_of_the_ticket_id_gets_an_agent_into_a_case_of_others(open_case, staff, articles, company):
    ticket, plain = open_case().ticket, Ticket.objects.create(company=company, subject='By hand', description='x')
    agent = website(staff['music-agent'])
    mine = TicketComment.objects.create(ticket=plain, author=staff['music-agent'], text='mine')
    link = TicketKBArticle.objects.create(ticket=plain, article=articles[2])
    for named in in_every_form(ticket):
        note = {'ticket': named, 'text': 'x', 'author': str(staff['music-agent'].pk)}
        assert [
            agent.post(f'{ARTICLES}{articles[0].pk}/link_to_ticket/', {'ticket_id': named}, format='json').status_code,
            agent.post(LINKS, {'ticket': named, 'article': str(articles[1].pk)}, format='json').status_code,
            agent.patch(f'{LINKS}{link.pk}/', {'ticket': named}, format='json').status_code,
            agent.post(COMMENTS, note, format='json').status_code,
            agent.patch(f'{COMMENTS}{mine.pk}/', {'ticket': named}, format='json').status_code,
        ] == [403] * 5, named
    assert not ticket.kb_articles.exists() and not ticket.comments.exists()


def test_a_ticket_id_as_a_number_works_where_the_agent_may_write(open_case, staff, articles, company):
    agent = website(staff['music-agent'])
    for ticket in (open_case('music_design').ticket, Ticket.objects.create(company=company, subject='x', description='x')):
        note = {'ticket': ticket.pk.int, 'text': 'x', 'author': str(staff['music-agent'].pk)}
        assert agent.post(COMMENTS, note, format='json').status_code == 201
        linked = agent.post(LINKS, {'ticket': ticket.pk.int, 'article': str(articles[0].pk)}, format='json')
        assert linked.status_code == 201


def test_a_person_gets_the_answer_of_the_route_for_a_malformed_ticket_id(staff, articles):
    person = website(staff['finance-person'])
    for named in ('junk', True, ['junk']):
        note = {'ticket': named, 'text': 'x', 'author': str(staff['finance-person'].pk)}
        assert person.post(COMMENTS, note, format='json').status_code == 400
        assert person.post(LINKS, {'ticket': named, 'article': str(articles[0].pk)}, format='json').status_code == 400


def test_the_mcp_check_reads_the_id_as_the_tool_does_and_refuses_the_rest(open_case, staff, company, raw):
    ticket, plain = open_case().ticket, Ticket.objects.create(company=company, subject='By hand', description='x')
    agent = staff['music-agent']
    for named in in_every_form(ticket):
        assert raw(agent, mcp_case_refusal, 'ticket', named), named
    for unread in ('{', None, {'priority': 'low'}):  # the fields cannot be read, the holder still counts
        assert raw(agent, mcp_case_refusal, 'ticket', str(ticket.pk), unread) == f'Error: {NOT_YOURS}'
    assert raw(agent, mcp_case_refusal, 'ticket', plain.pk.int) == ''


# ------------------------------------------------------------------ an agent known by its rule only


def test_an_agent_stays_an_agent_when_its_rule_is_switched_off(case, staff, articles):
    account = make_user('new-assistant')
    rule = CaseRoutingRule.objects.create(name='New', topic='sales', agent=account, person=staff['finance-person'])
    link = TicketKBArticle.objects.create(ticket=case[0], article=articles[2])
    for active in (True, False):
        CaseRoutingRule.objects.filter(pk=rule.pk).update(is_active=active)
        assert not any(what_it_reads(website(account), *case).values()), active
        assert link_changes(website(account), case[0], articles, link) == [403] * 4, active
    # The person of the same rule is limited in neither state.
    assert all(what_it_reads(website(staff['finance-person']), *case).values())

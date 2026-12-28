"""The notes and files of a case are for people and for its holder; so are its help articles."""
import pytest
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from case_routing.tests.conftest import make_user
from case_routing.tests.test_agents import website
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

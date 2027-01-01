"""The client-care agent and the reader see the same mail: one open case, whoever comes first."""
import hashlib

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from case_routing.models import CaseEvidence, CaseRoutingRule, RoutedCase
from case_routing.policy import CLIENT_REQUEST
from case_routing.services import hand_over_case, resolve_case
from mail_capture.models import MailboxCopy
from mail_capture.purge import purge_messages
from mail_to_crm import runner
from mail_to_crm.models import MailReadState
from mail_to_crm.reading import SCHEMA, SYSTEM
from mail_to_crm.tests.conftest import MAILBOX, OURS, READER
from mail_to_crm.tests.fake import FakeModel, answer, case

TOKEN = 'synthetic_cara_mail_test_' + 'x' * 32
SILENT = 'The music in the lobby has stopped.'
INVOICE = 'Please send the January invoice again.'
BOTH = f'{SILENT}\n{INVOICE}'
THREAD = 'thread-a'


@pytest.fixture
def intake(ready, settings):
    settings.CARA_CUSTOMER_CARE_TOKEN_SHA256 = hashlib.sha256(TOKEN.encode()).hexdigest()
    settings.CARA_CUSTOMER_CARE_TOKEN_EXPIRES_AT = 'never'
    settings.CARA_CARE_WRITES_ENABLED = settings.CARA_CASES_ENABLED = True
    settings.CARA_CASE_USERNAME = 'care-agent'
    settings.AGENT_INBOX_AGENT_USERNAMES = [READER, 'care-agent', 'intake-agent']
    made = {name: get_user_model().objects.create_user(username=name, email=f'{name}@{OURS}', role='Admin')
            for name in ('care-agent', 'intake-agent')}
    CaseRoutingRule.objects.create(name='Requests', topic=CLIENT_REQUEST, agent=made['intake-agent'])
    return made['intake-agent']


@pytest.fixture
def captured(mail):
    """A stored message whose copy has a Gmail thread, as capture stores it."""
    def make(text=SILENT, thread=THREAD, **fields):
        message = mail(text, **fields)
        MailboxCopy.objects.filter(message=message).update(gmail_thread_id=thread)
        return message
    return make


def request_of(company, ref, mailbox=MAILBOX, thread=THREAD):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {TOKEN}')
    return client.post('/api/v1/cara/cases/', {
        'idempotency_key': f'request:{ref}'.replace('@', '-'), 'company_id': str(company.pk), 'mailbox': mailbox,
        'gmail_thread_id': thread, 'gmail_message_id': 'copy', 'rfc_message_id': f'<{ref}>',
        'received_at': '2026-12-31T10:00:00+07:00', 'category': 'technical', 'quote': SILENT, 'summary': 'Silent lobby.',
    }, format='json')


def read(*topics):
    topics = topics or ('technical', 'finance')
    quotes = {'finance': INVOICE}
    return runner.run(FakeModel(answer(cases=[case(name, f'About {name}.', quotes.get(name, SILENT)) for name in topics])))


def topics_of(routed):
    return sorted(routed.evidence.values_list('topic', flat=True))


@pytest.mark.parametrize('same_email', [True, False])
def test_the_agent_first_then_the_reader(intake, captured, company, same_email):
    message = captured(BOTH)
    opened = request_of(company, message.rfc_message_id if same_email else 'earlier@mail.example.com')
    assert opened.status_code == 201
    run = read()
    routed = RoutedCase.objects.get()
    assert (run.cases_opened, run.cases_updated, routed.agent) == (0, 2, intake), run.codes
    assert topics_of(routed) == ['client_request', 'finance', 'technical']

    MailReadState.objects.all().delete()  # even when its memory is lost
    again = read()
    assert (again.cases_opened, again.cases_updated, CaseEvidence.objects.count()) == (0, 0, 3)


def test_also_what_is_unclear_and_after_a_handover(intake, captured, company):
    message = captured()
    number = request_of(company, message.rfc_message_id).json()['case']
    hand_over_case(number, actor=intake, reason='A player', topic='technical')
    assert read('unclear').cases_updated == 1
    captured(INVOICE, conversation=message.conversation)
    assert read('finance').cases_updated == 1
    assert topics_of(RoutedCase.objects.get()) == ['client_request', 'finance', 'unclear']


@pytest.mark.parametrize('same_email', [True, False])
def test_the_reader_first_then_the_agent(intake, captured, company, people, same_email):
    message = captured()
    assert read('technical').cases_opened == 1
    added = request_of(company, message.rfc_message_id if same_email else 'later@mail.example.com')
    assert (added.status_code, added.json()['outcome']) == (201, 'updated')
    routed = RoutedCase.objects.get()
    assert routed.person == people['technical'] and topics_of(routed) == ['client_request', 'technical']
    captured(INVOICE, conversation=message.conversation)
    assert read('finance').cases_updated == 1 and RoutedCase.objects.count() == 1


def test_the_same_email_in_another_mailbox(intake, captured, company):
    """The reader never sees the thread the agent named, only the same email in a different mailbox."""
    message = captured(BOTH, thread='thread-b')
    request_of(company, message.rfc_message_id, mailbox=f'care@{OURS}')
    assert read().cases_updated == 2 and RoutedCase.objects.count() == 1


def test_a_closed_request_is_not_opened_again_by_the_same_email(intake, captured, company):
    message = captured(BOTH)
    number = request_of(company, message.rfc_message_id).json()['case']
    resolve_case(number, actor=intake, note='Done')
    run = read()
    assert (run.cases_opened, run.cases_updated, run.codes['case_already_resolved']) == (0, 0, 2)
    captured(conversation=message.conversation)
    assert read('technical').cases_opened == 1  # a new email is a new case, as ever
    assert RoutedCase.objects.latest('created_at').previous_case.ticket.ticket_number == number


def test_threads_without_a_request_are_read_as_before(intake, captured, company):
    request_of(company, 'elsewhere@mail.example.com', thread='thread-z')
    captured(BOTH)
    assert read().cases_opened == 2


def test_the_same_thread_id_in_another_mailbox_or_company_is_another_matter(intake, captured, company):
    from crm_app.models import Company
    request_of(company, 'one@mail.example.com', mailbox=f'other@{OURS}')
    request_of(Company.objects.create(name='Example Hill Hotel'), 'two@mail.example.com')
    captured()
    assert read('technical').cases_opened == 1


def test_the_model_is_never_offered_the_topic():
    offered = SCHEMA['properties']['cases']['items']['properties']['topic']['enum']
    assert offered == ['beat_breeze', 'finance', 'music_design', 'renewal', 'sales', 'soundtrack', 'technical', 'unclear']
    assert CLIENT_REQUEST not in SYSTEM


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('reader_first', [True, False])
def test_deleting_the_message_takes_the_agents_words_too(intake, captured, company, reader_first):
    message, other = captured(), 'other@mail.example.com'
    if reader_first:
        read('technical')
    request_of(company, message.rfc_message_id)
    request_of(company, other)
    purge_messages([message.pk])
    for row in CaseEvidence.objects.all():
        assert bool(row.quote or row.summary or row.source_url) == (row.source_ref == other), row.source_ref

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


def request_of(company, ref, mailbox=MAILBOX, thread=THREAD, key=None):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {TOKEN}')
    return client.post('/api/v1/cara/cases/', {
        'idempotency_key': key or f'request:{ref}'.replace('@', '-'), 'company_id': str(company.pk), 'mailbox': mailbox,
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


def test_also_what_is_unclear(intake, captured, company):
    request_of(company, captured().rfc_message_id)
    assert read('unclear').cases_updated == 1
    assert topics_of(RoutedCase.objects.get()) == ['client_request', 'unclear']


def test_after_a_handover_the_topics_count_again(intake, captured, company, people):
    message = captured()
    number = request_of(company, message.rfc_message_id).json()['case']
    hand_over_case(number, actor=intake, reason='A player', topic='technical')
    assert read('technical').cases_updated == 1
    captured(INVOICE, conversation=message.conversation)
    assert read('finance').cases_opened == 1
    assert RoutedCase.objects.get(topic='finance').person == people['finance']

    later = request_of(company, 'later@mail.example.com')  # the agent's next request stays with its first
    assert (later.status_code, later.json()['case']) == (201, number)
    handed = RoutedCase.objects.get(topic='technical')
    assert handed.person == people['technical'] and topics_of(handed) == ['client_request', 'client_request', 'technical']


@pytest.mark.parametrize('same_email', [True, False])
def test_the_reader_first_then_the_agent(intake, captured, company, people, same_email):
    message = captured()
    assert read('technical').cases_opened == 1
    added = request_of(company, message.rfc_message_id if same_email else 'later@mail.example.com')
    assert (added.status_code, added.json()['outcome']) == (201, 'updated')
    routed = RoutedCase.objects.get()
    assert routed.person == people['technical'] and topics_of(routed) == ['client_request', 'technical']
    captured(INVOICE, conversation=message.conversation)
    assert read('finance').cases_opened == 1  # the case is no client request, so another topic is another case
    later = request_of(company, 'latest@mail.example.com')
    assert later.json()['case'] == routed.ticket.ticket_number and topics_of(routed).count('client_request') == 2


def test_the_same_email_in_another_mailbox(intake, captured, company):
    """The reader never sees the thread the agent named, only the same email in a different mailbox."""
    message = captured(BOTH, thread='thread-b')
    request_of(company, message.rfc_message_id, mailbox=f'care@{OURS}')
    assert read().cases_updated == 2 and RoutedCase.objects.count() == 1


@pytest.mark.parametrize('topic', ['finance', 'unclear'])
def test_what_the_reader_finds_after_the_request_is_closed_is_not_lost(intake, captured, company, topic):
    message = captured(INVOICE)
    number = request_of(company, message.rfc_message_id).json()['case']
    resolve_case(number, actor=intake, note='Done')
    assert runner.run(FakeModel(answer(cases=[case(topic, 'An invoice.', INVOICE)]))).cases_opened == 1
    routed = RoutedCase.objects.latest('created_at')
    assert routed.previous_case.ticket.ticket_number == number
    assert routed.evidence.get().topic in (topic, 'finance')
    MailReadState.objects.all().delete()
    assert runner.run(FakeModel(answer(cases=[case(topic, 'An invoice.', INVOICE)]))).cases_opened == 0


def test_what_a_request_took_in_does_not_stick_after_a_handover(intake, captured, company, people):
    message = captured(BOTH)
    number = request_of(company, message.rfc_message_id).json()['case']
    assert read().cases_updated == 2
    hand_over_case(number, actor=intake, reason='A player', topic='technical')

    captured(INVOICE, conversation=message.conversation)
    assert read('finance').cases_opened == 1
    assert RoutedCase.objects.get(topic='finance').person == people['finance']
    captured(conversation=message.conversation)
    run = read('technical')
    assert (run.cases_opened, run.cases_updated, RoutedCase.objects.count()) == (0, 1, 2)
    assert topics_of(RoutedCase.objects.get(topic='technical')).count('technical') == 2


def test_two_threads_of_one_conversation(intake, captured, company):
    first = captured(thread='thread-1')
    number = request_of(company, first.rfc_message_id, thread='thread-1').json()['case']
    second = captured(thread='thread-2', conversation=first.conversation)
    assert request_of(company, second.rfc_message_id, thread='thread-2').json()['case'] == number


@pytest.mark.parametrize('closed', ['finance', 'technical'])
def test_an_email_on_two_cases_of_which_one_is_closed(intake, captured, company, people, closed):
    message = captured(BOTH)
    assert read().cases_opened == 2
    resolve_case(RoutedCase.objects.get(topic=closed), actor=people[closed], note='Done')
    added = request_of(company, message.rfc_message_id)
    assert (added.status_code, added.json()['outcome'], added.json()['open']) == (201, 'updated', True)
    assert 'client_request' in topics_of(RoutedCase.objects.exclude(topic=closed).get())


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('reader_first', [True, False])
def test_a_message_id_with_no_room_for_a_topic(intake, captured, company, reader_first):
    ref = 'a' * 480 + '@Mail.example.com'
    message = captured(message_id=ref)
    if reader_first:
        read('technical')
    assert request_of(company, ref, key='request:long').status_code == 201
    if not reader_first:
        assert read('technical').cases_updated == 1
    assert RoutedCase.objects.get().evidence.count() == 2
    purge_messages([message.pk])
    assert not CaseEvidence.objects.exclude(quote='', summary='', source_url='').exists()


@pytest.mark.django_db(transaction=True)
def test_a_deleted_email_is_not_stored_again(intake, captured, company):
    message = captured()
    purge_messages([message.pk])
    refused = request_of(company, message.rfc_message_id)
    assert (refused.status_code, refused.json()['code']) == (409, 'source_redacted')
    assert not CaseEvidence.objects.exists()


def test_the_account_of_the_reader_is_refused(intake, company, settings):
    settings.CARA_CASE_USERNAME = READER.upper()
    refused = request_of(company, 'one@mail.example.com')
    assert (refused.status_code, refused.json()['code']) == (503, 'account_not_ready')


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

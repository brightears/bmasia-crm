"""Shared fixtures. Every person, company and address is invented; all addresses are under example.com."""
import itertools

import pytest
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone

from case_routing.models import CaseRoutingRule
from crm_app.models import AuditLog, Company, Contact, Opportunity
from mail_capture.models import (
    CaptureMailbox, MailboxCopy, MailConversation, MailMatch, MailMessage, MailParticipant,
)

OURS = 'office.example.com'
CLIENT = 'riverside.example.com'
MAILBOX = f'hello@{OURS}'
READER = 'mail-reader'
OUR_RECORD = '00000000-0000-4000-8000-000000000001'  # our own company, which carries the daily summary
ANN = f'ann.sample@{CLIENT}'

READY = {
    'GOOGLE_CAPTURE_ENABLED': True,
    'CAPTURE_INTERNAL_DOMAINS': [OURS],
    'GOOGLE_CAPTURE_NEVER_MAILBOXES': [f'owner@{OURS}'],
    'AGENT_ACTIVITY_WRITES_ENABLED': True,
    'CHANGE_PROPOSALS_ENABLED': True,
    'AGENT_AUTO_APPLY_ENABLED': True,
    'AGENT_AUTO_APPLY_USERNAMES': [READER],
    'AGENT_INBOX_AGENT_USERNAMES': [READER],
    'AGENT_INBOX_TRUSTED_RECORDER_USERNAMES': [READER],
    'AGENT_INBOX_OWN_PHONE_NUMBERS': ['+66 2 000 0000'],
    'CASE_ROUTING_ENABLED': True,
    'MAIL_TO_CRM_ENABLED': True,
    'MAIL_TO_CRM_ALL_CHANGES_WAIT': False,
    'MAIL_TO_CRM_SUMMARY_COMPANY_ID': OUR_RECORD,
    'MAIL_TO_CRM_USERNAME': READER,
    'MAIL_TO_CRM_MAILBOXES': [MAILBOX],
    'MAIL_TO_CRM_MODEL': 'claude-opus-5-6',
    'MAIL_TO_CRM_API_KEY_ENV': 'TEST_ONLY_MODEL_KEY',
    'MAIL_TO_CRM_INFERENCE_GEO': 'global',
    'MAIL_TO_CRM_DAILY_MESSAGES': '50',
    'MAIL_TO_CRM_DAILY_USD': '5',
    'MAIL_TO_CRM_PER_RUN': '20',
    'MAIL_TO_CRM_TIMEOUT_SECONDS': '60',
}


@pytest.fixture(autouse=True)
def database(request):
    if request.node.get_closest_marker('django_db') is None:
        request.getfixturevalue('db')


@pytest.fixture(autouse=True)
def everything_set(monkeypatch):
    """Everything is on here; the tests of the off state take single settings away."""
    monkeypatch.setenv('TEST_ONLY_MODEL_KEY', 'invented-value')
    with override_settings(**READY):
        yield


@pytest.fixture(autouse=True)
def clear_mcp_request_context():
    from mcp_server.djangomcp import django_request_ctx
    token = django_request_ctx.set(None)
    yield
    django_request_ctx.reset(token)


@pytest.fixture
def reader(database):
    user = get_user_model().objects.create_user(username=READER, email=f'{READER}@{OURS}', role='Admin')
    user.set_unusable_password()
    user.save()
    return user


@pytest.fixture
def people(database):
    """One person per topic, and one for what is unclear."""
    made = {}
    for topic in ('technical', 'renewal', 'sales', 'finance', 'unclear'):
        made[topic] = get_user_model().objects.create_user(
            username=f'{topic}-person', email=f'{topic}@{OURS}', password='test-only-password', role='Admin')
        CaseRoutingRule.objects.create(name=topic.title(), topic=topic, person=made[topic])
    return made


@pytest.fixture
def ready(reader, people):
    Company.objects.create(id=OUR_RECORD, name='Zephyrine House', billing_entity='BMAsia Limited')
    return reader


@pytest.fixture
def mailbox(database):
    return CaptureMailbox.objects.create(email=MAILBOX, enabled=True, body_mode='body')


@pytest.fixture
def company(database):
    return Company.objects.create(name='Example Riverside Hotel', billing_entity='BMAsia Limited')


@pytest.fixture
def ann(company):
    """A contact who gets no documents, so that changes to it can apply by themselves."""
    flags = {f'receives_{name}_emails': False for name in ('contract', 'quote', 'renewal', 'invoice', 'payment')}
    return Contact.objects.create(company=company, name='Ann Sample', email=ANN, title='Manager', **flags)


@pytest.fixture
def deal(company):
    row = Opportunity.objects.create(company=company, name='Pool bar', stage='Contacted')
    AuditLog.objects.create(action='CREATE', model_name='Opportunity', record_id=str(row.pk),
                            changes={'stage': {'old': None, 'new': 'Contacted'}})
    return row


@pytest.fixture
def mail(mailbox, company, ann):
    """Stores a captured message the way capture does, matched to ``company`` unless told otherwise."""
    count = itertools.count(1)

    def make(body, subject='A question', sender=ANN, sender_name='Ann Sample', to=(MAILBOX,), direction='inbound',
             matched=(company,), conversation=None, labels=('INBOX',), copies=(mailbox,), message_id=None, **fields):
        number = next(count)
        now = timezone.now()
        if conversation is None:
            conversation = MailConversation.objects.create(
                conversation_key=f'thread-{number}@mail.example.com', link_state='auto' if len(matched) == 1 else 'none',
                company=matched[0] if len(matched) == 1 else None)
        if direction == 'inbound':  # signed by the sender's own mail server, unless a test says otherwise
            fields.setdefault('dkim_pass_domains', [sender.rpartition('@')[2]])
        message = MailMessage.objects.create(**{
            'rfc_message_id': message_id or f'message-{number}@mail.example.com', 'conversation': conversation,
            'sent_at': now, 'from_address': sender, 'from_name': sender_name, 'subject': subject,
            'direction': direction, 'body_text': body, 'capture_state': 'body' if body else 'headers', **fields})
        for place, box in enumerate(copies):
            MailboxCopy.objects.create(message=message, mailbox=box, gmail_id=f'copy{number}-{place}', label_ids=list(labels))
        for role, address, name in [('from', sender, sender_name), *(('to', address, '') for address in to)]:
            domain = address.rpartition('@')[2]
            MailParticipant.objects.create(
                message=message, role=role, address=address, display_name=name, domain=domain,
                is_internal=domain == OURS, contact=Contact.objects.filter(email=address).first())
        for one in matched:
            MailMatch.objects.create(message=message, target_type='company', target_id=str(one.pk),
                                     method='contact_email', confidence='high', status='auto')
        return message

    return make

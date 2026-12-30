"""CAPTURE_BODY_RETENTION_DAYS: the text of old mail goes, its headers stay, and it never comes back."""
from datetime import timedelta
from io import StringIO

import pytest
from django.core.checks import run_checks
from django.core.management import CommandError, call_command
from django.db import DatabaseError
from django.utils import timezone

from mail_capture import conf, purge
from mail_capture.management.commands.gmail_sync import OUTCOME_EXIT
from mail_capture.models import CapturePurge, CaptureRule, CaptureRun, MailboxCopy, MailConversation, MailMessage
from mail_capture.signals import mail_text_removed
from mail_capture.sync import sync_mailbox

from .builders import SALES, factory_for, gmail_message, make_company, make_contact, make_mailbox, primed, recent
from .test_purge import _confirm

pytestmark = pytest.mark.django_db

TEXT = 'The lobby closes in May.'


@pytest.fixture
def make():
    def message(name, days, **fields):
        ref = f'{name}@mail.example.org'
        return MailMessage.objects.create(**{
            'rfc_message_id': ref, 'conversation': MailConversation.objects.create(conversation_key=ref),
            'sent_at': timezone.now() - timedelta(days=days), 'subject': f'Subject {name}', 'direction': 'inbound',
            'from_address': 'pat@lagoon.test', 'body_text': TEXT, 'body_sha256': 'a' * 64, 'capture_state': 'body',
            'attachments': [{'filename': 'plan.pdf'}], **fields})
    return message


@pytest.fixture
def told():
    refs = []

    def receiver(sender, source_refs, **kwargs):
        refs.extend(source_refs)
        return len(source_refs)

    mail_text_removed.connect(receiver, dispatch_uid='test-text-removed')
    yield refs
    mail_text_removed.disconnect(dispatch_uid='test-text-removed')


def command(*args):
    out = StringIO()
    call_command('expire_mail_text', *args, stdout=out)
    return out.getvalue()


def with_text():
    return sorted(MailMessage.objects.filter(body_text__isnull=False).values_list('rfc_message_id', flat=True))


@pytest.mark.parametrize('value', ['', '0', 0, None, ' '])
def test_by_default_everything_is_kept(make, settings, value, told):
    settings.CAPTURE_BODY_RETENTION_DAYS = value
    make('old', 3000)
    assert 'text is kept' in command()
    assert purge.expire_bodies()['messages'] == 0
    assert len(with_text()) == 1 and not told and conf.body_retention_problem() == ''


@pytest.mark.parametrize('value', ['-1', '30 days', '1.5', 'abc', '3651', '9' * 5000, True, '３０'])
def test_a_value_that_cannot_be_read_deletes_nothing_and_shows(make, settings, value, caplog):
    settings.CAPTURE_BODY_RETENTION_DAYS = value
    make('old', 5000)
    for args in ((), ('--dry-run',)):
        with pytest.raises(CommandError, match='CAPTURE_BODY_RETENTION_DAYS'):
            command(*args)
    assert purge.expire_bodies()['messages'] == 0 and len(with_text()) == 1
    assert 'CAPTURE_BODY_RETENTION_DAYS' in caplog.text
    assert 'mail_capture.W001' in {found.id for found in run_checks()}


def test_old_text_goes_while_capture_is_off_and_the_headers_stay(make, settings, told):
    settings.GOOGLE_CAPTURE_ENABLED = False
    settings.CAPTURE_BODY_RETENTION_DAYS = '30'
    old, _ = make('old', 31), make('young', 29)
    never = make('never', 31, body_text=None, body_sha256='', capture_state='headers')

    out = command('--dry-run')
    assert out.split() == ['retention_days=30', 'open=1'] and len(with_text()) == 2 and not told

    assert command().split() == ['retention_days=30', 'messages=1', 'copies_elsewhere=1', 'open=0']
    assert with_text() == ['young@mail.example.org'] and told == [old.rfc_message_id]
    old.refresh_from_db()
    assert (old.body_text, old.body_sha256, old.text_expired) == (None, '', True)
    assert (old.subject, old.from_address, old.attachments) == ('Subject old', 'pat@lagoon.test', [{'filename': 'plan.pdf'}])
    assert not never.text_expired
    row = CapturePurge.objects.get()
    assert (row.reason, row.bodies_cleared, row.actor) == ('expiry', 1, 'job:expire_mail_text')
    assert 'messages=0' in command() and CapturePurge.objects.count() == 1


def test_a_mail_dated_in_the_future_goes_by_its_capture(make, settings):
    settings.CAPTURE_BODY_RETENTION_DAYS = '30'
    message = make('future', -900)
    assert purge.expire_bodies()['messages'] == 0
    MailMessage.objects.filter(pk=message.pk).update(first_seen_at=timezone.now() - timedelta(days=31))
    assert purge.expire_bodies()['messages'] == 1


def test_it_goes_in_chunks_the_oldest_first(make, settings):
    settings.CAPTURE_BODY_RETENTION_DAYS = '30'
    for days in (40, 60, 50):
        make(f'd{days}', days)
    assert purge.expire_bodies(cap=2, max_chunks=1)['messages'] == 2
    assert with_text() == ['d40@mail.example.org']
    assert purge.expire_bodies(cap=2)['messages'] == 1


def test_a_copy_that_cannot_be_removed_keeps_the_text_for_the_next_time(make, settings):
    settings.CAPTURE_BODY_RETENTION_DAYS = '30'
    make('old', 31)

    def broken(sender, **kwargs):
        raise RuntimeError

    mail_text_removed.connect(broken, dispatch_uid='test-broken')
    try:
        with pytest.raises(RuntimeError):
            purge.expire_bodies()
    finally:
        mail_text_removed.disconnect(dispatch_uid='test-broken')
    assert len(with_text()) == 1 and not CapturePurge.objects.exists()
    assert purge.expire_bodies()['messages'] == 1


# ------------------------------------------------------------------ in a capture run


@pytest.fixture
def captured(capture_on):
    make_contact(make_company('Lagoon Test Hotel'), 'pat@lagoon.test')
    mailbox = make_mailbox(body_mode='body')
    client = primed(mailbox)
    client.add_message(gmail_message('g1', 'pat@lagoon.test', [SALES], date=recent(), body=TEXT))
    run(mailbox, client)
    assert MailMessage.objects.get().body_text == TEXT
    return mailbox, client


def run(mailbox, client, **kwargs):
    return sync_mailbox(mailbox.pk, factory_for(client), sleep=lambda s: None, **kwargs)


def age(days):
    MailMessage.objects.update(sent_at=timezone.now() - timedelta(days=days))


def test_a_run_removes_old_text_and_a_second_mailbox_does_not_bring_it_back(captured, settings):
    mailbox, client = captured
    settings.CAPTURE_BODY_RETENTION_DAYS = '30'
    run(mailbox, client)
    assert len(with_text()) == 1
    age(31)
    run(mailbox, client, dry_run=True)
    assert len(with_text()) == 1
    run(mailbox, client)
    assert not with_text() and MailMessage.objects.get().text_expired

    other = make_mailbox('ops@ourco.example', body_mode='body')
    second = primed(other)
    second.add_message(gmail_message('h1', 'pat@lagoon.test', [SALES], date=recent(), body=TEXT,
                                     message_id='<g1@mail.example.org>'))
    run(other, second)
    run(mailbox, client, kind='backfill', since=(timezone.now() - timedelta(days=60)).date())
    assert MailboxCopy.objects.count() == 2 and MailMessage.objects.get().text_expired


def test_text_that_is_too_old_already_is_not_fetched(captured, settings):
    mailbox, client = captured
    settings.CAPTURE_BODY_RETENTION_DAYS = '30'
    client.add_message(gmail_message('g2', 'pat@lagoon.test', [SALES], date=recent(24 * 40), body='Old words.'))
    run(mailbox, client)
    message = MailMessage.objects.get(rfc_message_id='g2@mail.example.org')
    assert message.text_expired and message.subject
    full = [call[1]['message_id'] for call in client.calls
            if call[0] == 'get_message' and call[1]['format'] == 'full']
    assert full == ['g1']


def test_a_headers_only_rule_removes_the_copies_elsewhere_too(captured, told):
    rule = CaptureRule.objects.create(kind='domain', value='lagoon.test', action='headers_only')
    _confirm(rule)
    purge.enforce_rules()
    message = MailMessage.objects.get()
    assert (message.body_text, message.capture_state, message.text_expired) == (None, 'headers', False)
    assert told == [message.rfc_message_id]


def test_text_that_cannot_be_removed_does_not_stop_capture(captured, settings, caplog):
    mailbox, client = captured
    settings.CAPTURE_BODY_RETENTION_DAYS = '30'
    age(31)

    def broken(sender, **kwargs):
        raise DatabaseError('words of the mail')

    mail_text_removed.connect(broken, dispatch_uid='test-broken')
    try:
        for number in range(2, 6):  # more than the failed runs after which a mailbox is stopped
            client.add_message(gmail_message(f'g{number}', 'pat@lagoon.test', [SALES], date=recent(), body=TEXT))
            result = run(mailbox, client)
            assert (result.outcome, result.counts['stored'], result.counts['errors']) == ('ok_with_failures', 1, 1)
            assert result.reason == 'old text not removed (DatabaseError)'
        client.add_message(gmail_message('g6', 'pat@lagoon.test', [SALES], date=recent(), body=TEXT))
        client.add_message(gmail_message('g7', 'pat@lagoon.test', [SALES], date=recent(), body=TEXT))
        result = run(mailbox, client, max_messages=1)
        assert result.outcome == 'partial' and result.reason.startswith('old text not removed (DatabaseError); ')
        with pytest.raises(DatabaseError):
            command()
    finally:
        mail_text_removed.disconnect(dispatch_uid='test-broken')
    assert OUTCOME_EXIT['ok_with_failures'] == 5
    mailbox.refresh_from_db()
    assert not mailbox.needs_attention and mailbox.consecutive_errors == 0
    row = CaptureRun.objects.filter(outcome='ok_with_failures').first()
    assert row.error_class == 'DatabaseError' and row.error_summary == 'old text not removed (DatabaseError)'
    assert 'could not remove old text: DatabaseError' in caplog.text and 'words of the mail' not in caplog.text
    assert 'g1@mail.example.org' in with_text()
    assert run(mailbox, client).outcome == 'ok' and 'g1@mail.example.org' not in with_text()


def test_rules_that_cannot_be_enforced_still_end_the_run(captured, monkeypatch):
    mailbox, client = captured

    def broken(**kwargs):
        raise DatabaseError

    monkeypatch.setattr('mail_capture.sync.enforce_rules', broken)
    with pytest.raises(DatabaseError):
        run(mailbox, client)
    assert CaptureRun.objects.first().outcome == 'error'

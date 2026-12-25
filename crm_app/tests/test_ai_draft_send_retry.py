"""An approved AI draft that was certainly not sent goes back to review; one that may have gone out never does.

The fake mail server is Django's in-memory backend. All data is invented; nothing connects.
"""
import smtplib
import socket
import threading
import time
from datetime import timedelta

import pytest
from django.core import mail
from django.core.mail.backends import locmem
from django.core.mail.backends.smtp import EmailBackend as SmtpBackend  # the real one, for 127.0.0.1 only
from django.db import connection
from django.utils import timezone
from rest_framework.test import APIClient

from crm_app.models import (
    AIEmailDraft, Company, Contact, EmailLog, Opportunity, ProspectEnrollment, ProspectSequence,
    ProspectSequenceStep, ProspectStepExecution, User,
)

SERVER_REPLY = b'server reply marker 5e1'


@pytest.fixture
def client(db):
    user = User.objects.create_user(username='draft-reviewer', password='test-only-password', role='Admin', is_staff=True)
    client = APIClient(raise_request_exception=False)
    client.force_authenticate(user)
    client.reviewer = user
    return client


@pytest.fixture
def draft(db):
    company = Company.objects.create(name='Draft Test Hotel')
    contact = Contact.objects.create(company=company, name='Pat Example', email='pat@lagoon.test')
    deal = Opportunity.objects.create(company=company, name='Lobby music')
    sequence = ProspectSequence.objects.create(name='Follow-up')
    first = ProspectSequenceStep.objects.create(sequence=sequence, step_number=1, action_type='ai_email')
    ProspectSequenceStep.objects.create(sequence=sequence, step_number=2, action_type='ai_email', delay_days=3)
    enrollment = ProspectEnrollment.objects.create(sequence=sequence, opportunity=deal, contact=contact)
    execution = ProspectStepExecution.objects.create(
        enrollment=enrollment, step=first, scheduled_for=timezone.now(), status='pending_approval')
    return AIEmailDraft.objects.create(execution=execution, subject='Music for your lobby', body_html='<p>Hello</p>',
                                       expires_at=timezone.now() + timedelta(hours=1))


def post(client, draft, action='approve', data=None):
    return client.post(f'/api/v1/ai-email-drafts/{draft.pk}/{action}/', data or {}, format='json')


def execution_of(draft):
    return ProspectStepExecution.objects.get(pk=draft.execution_id)


def state(draft):
    draft.refresh_from_db()
    return draft.status, execution_of(draft).status


def next_steps():
    return ProspectStepExecution.objects.filter(step__step_number=2).count()


def fail_with(monkeypatch, error, method='send_messages', after_sending=False):
    real = getattr(locmem.EmailBackend, method)

    def failing(self, *args):
        if after_sending:
            real(self, *args)
        raise error
    monkeypatch.setattr(locmem.EmailBackend, method, failing)


CERTAINLY_NOT_SENT = {
    'no connection': (ConnectionRefusedError('refused'), 'open'),
    'connection timed out': (TimeoutError('timed out'), 'open'),
    'login refused': (smtplib.SMTPAuthenticationError(535, SERVER_REPLY), 'open'),
    'sender refused': (smtplib.SMTPSenderRefused(550, SERVER_REPLY, 'us@example.test'), 'send_messages'),
    'recipient refused': (smtplib.SMTPRecipientsRefused({'pat@lagoon.test': (550, SERVER_REPLY)}), 'send_messages'),
    'message refused': (smtplib.SMTPDataError(554, SERVER_REPLY), 'send_messages'),
}
MAY_HAVE_BEEN_SENT = {
    'connection lost': smtplib.SMTPServerDisconnected('Connection unexpectedly closed'),
    'no answer': TimeoutError('timed out'),
    'unreadable answer': smtplib.SMTPResponseException(500, 'Line too long.'),
    'unknown error': RuntimeError('unexpected'),
    'unreadable final answer': smtplib.SMTPDataError(-1, SERVER_REPLY),
    'another success code': smtplib.SMTPDataError(251, SERVER_REPLY),
}
EDIT = {'subject': 'New subject', 'body_html': '<p>New text</p>'}


@pytest.mark.parametrize('action,data', [('approve', None), ('edit_and_approve', EDIT)])
@pytest.mark.parametrize('case', CERTAINLY_NOT_SENT)
def test_a_draft_that_was_not_sent_can_be_sent_again(client, draft, monkeypatch, caplog, case, action, data):
    error, method = CERTAINLY_NOT_SENT[case]
    with monkeypatch.context() as broken:
        fail_with(broken, error, method)
        response = post(client, draft, action, data)
    assert response.status_code == 500
    assert 'was not sent' in response.json()['error'] and 'send it again' in response.json()['error']
    assert state(draft) == ('pending_review', 'pending_approval')
    assert (draft.reviewer, draft.reviewed_at) == (None, None)
    assert mail.outbox == [] and next_steps() == 0
    assert SERVER_REPLY.decode() not in response.content.decode() + execution_of(draft).error_message + caplog.text

    again = post(client, draft)
    assert again.status_code == 200, again.content
    assert state(draft) == ('approved', 'sent')
    assert draft.reviewer == client.reviewer
    # The text the reviewer wrote before the failure is the one that goes out.
    assert [m.subject for m in mail.outbox] == ['New subject' if data else 'Music for your lobby']
    assert next_steps() == 1
    assert execution_of(draft).error_message == ''


@pytest.mark.parametrize('case', MAY_HAVE_BEEN_SENT)
def test_a_draft_that_may_have_been_sent_is_never_sent_again(client, draft, monkeypatch, case):
    with monkeypatch.context() as broken:
        fail_with(broken, MAY_HAVE_BEEN_SENT[case], after_sending=True)
        response = post(client, draft)
    assert response.status_code == 500
    assert 'may have been sent' in response.json()['error']
    assert state(draft) == ('approved', 'failed')
    assert 'may have been sent' in execution_of(draft).error_message
    for action in ('approve', 'edit_and_approve', 'reject'):
        assert post(client, draft, action).status_code == 400
    assert len(mail.outbox) == 1


def test_a_sent_email_counts_as_sent_when_its_log_row_cannot_be_updated(client, draft, monkeypatch):
    def broken(self):
        raise RuntimeError('database hiccup')
    monkeypatch.setattr(EmailLog, 'mark_as_sent', broken)
    assert post(client, draft).status_code == 200
    assert state(draft) == ('approved', 'sent')
    assert post(client, draft).status_code == 400
    assert len(mail.outbox) == 1


def test_a_failure_after_sending_does_not_offer_to_send_again(client, draft, monkeypatch):
    def broken(self, enrollment, step):
        raise RuntimeError('database hiccup')
    monkeypatch.setattr('crm_app.views.AIEmailDraftViewSet._schedule_next_step', broken)
    response = post(client, draft)
    assert response.status_code == 500
    assert response.json()['error'].startswith('The email was sent, but')
    assert state(draft) == ('approved', 'sent')
    assert post(client, draft).status_code == 400
    assert len(mail.outbox) == 1


def test_a_second_click_while_the_email_is_going_out_sends_nothing(client, draft, monkeypatch):
    real = locmem.EmailBackend.send_messages
    second = []

    def clicked_again(self, messages):
        if not second:
            second.append(None)
            second[0] = [post(client, draft, a).status_code for a in ('approve', 'edit_and_approve', 'reject')]
        return real(self, messages)
    monkeypatch.setattr(locmem.EmailBackend, 'send_messages', clicked_again)
    assert post(client, draft).status_code == 200
    assert second == [[400, 400, 400]]
    assert len(mail.outbox) == 1 and next_steps() == 1


@pytest.mark.parametrize('action', ['approve', 'edit_and_approve', 'reject'])
def test_two_requests_that_both_read_the_draft_as_pending_act_once(client, draft, monkeypatch, action):
    """The second request read the draft before the first one finished: it must still lose."""
    from crm_app.views import AIEmailDraftViewSet
    stale = AIEmailDraft.objects.get(pk=draft.pk)
    assert post(client, draft).status_code == 200
    monkeypatch.setattr(AIEmailDraftViewSet, 'get_object', lambda self: stale)
    assert post(client, draft, action).status_code == 400
    assert state(draft) == ('approved', 'sent')
    assert len(mail.outbox) == 1 and next_steps() == 1


def test_a_text_edited_meanwhile_is_the_one_a_stale_approval_sends(client, draft, monkeypatch):
    from crm_app.views import AIEmailDraftViewSet
    stale = AIEmailDraft.objects.select_related('execution').get(pk=draft.pk)
    with monkeypatch.context() as broken:
        fail_with(broken, ConnectionRefusedError('refused'), 'open')
        post(client, draft, 'edit_and_approve', EDIT)
    monkeypatch.setattr(AIEmailDraftViewSet, 'get_object', lambda self: stale)
    assert post(client, draft).status_code == 200
    assert [m.subject for m in mail.outbox] == ['New subject']


def test_a_sent_draft_put_back_to_review_by_hand_is_not_sent_again(client, draft):
    assert post(client, draft).status_code == 200
    AIEmailDraft.objects.filter(pk=draft.pk).update(status='pending_review')
    for action in ('approve', 'edit_and_approve'):
        response = post(client, draft, action)
        assert response.status_code == 400 and 'already been sent' in response.json()['error']
    assert len(mail.outbox) == 1


def test_the_reviewer_gets_a_day_to_send_again(client, draft, monkeypatch):
    AIEmailDraft.objects.filter(pk=draft.pk).update(expires_at=timezone.now() + timedelta(minutes=1))
    with monkeypatch.context() as broken:
        fail_with(broken, ConnectionRefusedError('refused'), 'open')
        post(client, draft)
    draft.refresh_from_db()
    assert draft.expires_at > timezone.now() + timedelta(hours=23)


def test_a_contact_without_an_address_is_refused_before_anything_changes(client, draft):
    Contact.objects.update(email='')
    response = post(client, draft)
    assert 400 <= response.status_code < 500 and 'email address' in response.json()['error']
    assert state(draft) == ('pending_review', 'pending_approval')
    assert not EmailLog.objects.exists()


def test_the_sent_email_is_linked_to_its_own_log_row(client, draft):
    contact = Contact.objects.get()
    EmailLog.objects.create(company=contact.company, contact=contact, email_type='sequence', status='sent',
                            from_email='us@example.test', to_email=contact.email, subject='Older')
    assert post(client, draft, 'edit_and_approve', EDIT).status_code == 200
    assert state(draft) == ('edited', 'sent')
    assert execution_of(draft).email_log.subject == 'New subject'


def test_an_email_the_service_reports_as_sent_is_never_offered_again(client, draft, monkeypatch):
    monkeypatch.setattr('crm_app.services.email_service.EmailService.send_email', lambda self, **kw: (True, 'sent'))
    assert post(client, draft).status_code == 200
    assert state(draft) == ('approved', 'sent')


# ------------------------------------------------------------------ the status only moves through the actions

@pytest.mark.parametrize('method', ['patch', 'put'])
def test_the_status_cannot_be_changed_directly(client, draft, monkeypatch, method):
    with monkeypatch.context() as broken:
        fail_with(broken, MAY_HAVE_BEEN_SENT['connection lost'], after_sending=True)
        post(client, draft)
    body = {'status': 'pending_review', 'execution': str(draft.execution_id), 'subject': 's', 'body_html': 'b',
            'expires_at': (timezone.now() + timedelta(days=1)).isoformat()}
    response = getattr(client, method)(f'/api/v1/ai-email-drafts/{draft.pk}/', body, format='json')
    assert response.status_code == 200, response.content
    assert response.json()['status'] == 'approved'
    assert state(draft) == ('approved', 'failed')
    assert post(client, draft).status_code == 400 and len(mail.outbox) == 1


@pytest.mark.parametrize('step', ['pending', 'sent', 'skipped', 'failed', 'expired'])
def test_only_a_step_waiting_for_approval_is_sent(client, draft, step):
    ProspectStepExecution.objects.update(status=step)
    for action in ('approve', 'edit_and_approve'):
        assert post(client, draft, action).status_code == 400
    assert state(draft) == ('pending_review', step)
    assert mail.outbox == [] and not EmailLog.objects.exists()


def test_a_draft_of_a_closed_step_can_still_be_cleared_from_the_list(client, draft):
    ProspectStepExecution.objects.update(status='skipped')  # its enrolment was cancelled
    assert post(client, draft, 'reject').status_code == 200
    assert state(draft) == ('rejected', 'skipped') and next_steps() == 0


# ------------------------------------------------------------------ interrupted requests

def note_of(draft):
    return execution_of(draft).error_message


def test_a_worker_killed_while_sending_leaves_a_note_and_nothing_to_send(client, draft, monkeypatch):
    with monkeypatch.context() as broken:
        fail_with(broken, SystemExit(1), after_sending=True)
        with pytest.raises(SystemExit):
            post(client, draft)
    assert state(draft) == ('approved', 'failed') and 'may have been sent' in note_of(draft)
    assert post(client, draft).status_code == 400 and len(mail.outbox) == 1


def test_a_failure_while_putting_the_draft_back_is_reported_and_leaves_the_note(client, draft, monkeypatch):
    from django.db.models.query import QuerySet
    real = QuerySet.update

    def broken_update(self, **values):
        if self.model is AIEmailDraft and values.get('status') == 'pending_review':
            raise RuntimeError('database hiccup')
        return real(self, **values)
    monkeypatch.setattr(QuerySet, 'update', broken_update)
    fail_with(monkeypatch, ConnectionRefusedError('refused'), 'open')
    response = post(client, draft)
    assert response.status_code == 500 and 'could not be put back' in response.json()['error']
    assert state(draft) == ('approved', 'failed') and 'may have been sent' in note_of(draft)


# ------------------------------------------------------------------ a real mail conversation on this machine

class FakeMailServer:
    """Speaks just enough SMTP. ``final`` answers the message; None means silence. ``greet`` False: silence at once."""

    def __init__(self, final=None, greet=True):
        self.final, self.greet, self.messages = final, greet, 0
        self.stop = threading.Event()
        self.socket = socket.create_server(('127.0.0.1', 0))
        self.port = self.socket.getsockname()[1]
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        try:
            peer, _ = self.socket.accept()
        except OSError:
            return
        with peer, peer.makefile('rwb') as stream:
            def say(line):
                stream.write(line + b'\r\n')
                stream.flush()
            try:
                if not self.greet:
                    self.stop.wait(5)
                    return
                say(b'220 ready')
                for line in stream:
                    if line.upper().startswith(b'DATA'):
                        say(b'354 go on')
                        while stream.readline() not in (b'.\r\n', b''):
                            pass
                        self.messages += 1
                        if self.final is None:
                            self.stop.wait(5)
                            return
                        say(self.final)
                    else:
                        say(b'250 ok')
            except OSError:
                pass

    def close(self):
        self.stop.set()
        self.socket.close()
        self.thread.join(5)


@pytest.mark.parametrize('server,expected,messages', [
    ({'greet': False}, ('pending_review', 'pending_approval'), 0),
    ({'final': None}, ('approved', 'failed'), 1),
    ({'final': b'garbage'}, ('approved', 'failed'), 1),
    ({'final': b'251 will forward'}, ('approved', 'failed'), 1),
    ({'final': b'554 no'}, ('pending_review', 'pending_approval'), 1),
    ({'final': b'250 ok'}, ('approved', 'sent'), 1),
], ids=['silent at once', 'silent after the message', 'unreadable answer', 'code 251', 'refused', 'accepted'])
def test_against_a_real_mail_conversation(client, draft, monkeypatch, server, expected, messages):
    fake = FakeMailServer(**server)
    try:
        monkeypatch.setattr('crm_app.services.ai_draft_sending.MAIL_TIMEOUT', 0.5)
        monkeypatch.setattr('crm_app.services.ai_draft_sending.get_connection', lambda timeout: SmtpBackend(
            host='127.0.0.1', port=fake.port, username='', password='', use_tls=False, timeout=timeout))
        started = time.monotonic()
        response = post(client, draft)
        assert time.monotonic() - started < 4
        assert response.status_code == (200 if expected[1] == 'sent' else 500)
        assert state(draft) == expected
        assert fake.messages == messages
    finally:
        fake.close()


def test_the_mail_timeout_is_well_under_the_web_servers_limit():
    from crm_app.services.ai_draft_sending import MAIL_TIMEOUT
    assert 0 < MAIL_TIMEOUT <= 10  # gunicorn stops a request after 30 seconds


# ------------------------------------------------------------------ two people at the same moment

def at_the_same_time(count, call):
    """Run ``call(n)`` in ``count`` threads that start together; each has its own database connection."""
    barrier, results = threading.Barrier(count), [None] * count

    def run(n):
        try:
            barrier.wait(10)
            results[n] = call(n)
        finally:
            connection.close()
    threads = [threading.Thread(target=run, args=(n,)) for n in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    return results


@pytest.mark.skipif(connection.vendor != 'postgresql', reason='needs row locks and several connections')
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('round_', range(3))
def test_simultaneous_requests_send_one_email(draft, round_):
    user = User.objects.create_user(username='draft-reviewer', password='test-only-password', role='Admin')
    actions = ['approve', 'edit_and_approve', 'approve', 'reject']

    def act(n):
        client = APIClient(raise_request_exception=False)
        client.force_authenticate(user)
        return post(client, draft, actions[n], EDIT).status_code
    codes = at_the_same_time(len(actions), act)
    assert sorted(codes) == [200, 400, 400, 400], codes
    assert len(mail.outbox) == (0 if codes[3] == 200 else 1)
    assert next_steps() == 1


@pytest.mark.skipif(connection.vendor != 'postgresql', reason='needs several connections')
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('name', ['Player setup', 'การติดตั้ง'])
def test_simultaneous_requests_create_one_help_category(name):
    from rest_framework_simplejwt.tokens import RefreshToken
    from crm_app.models import KBCategory
    user = User.objects.create_user(username='kb-admin', password='test-only-password', role='Admin', is_staff=True)
    token = str(RefreshToken.for_user(user).access_token)

    def create(n):
        client = APIClient(raise_request_exception=False)
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + token)
        return client.post('/api/v1/kb/categories/', {'name': name}, format='json').status_code
    codes = at_the_same_time(4, create)
    assert sorted(codes) == [201, 400, 400, 400], codes
    assert KBCategory.objects.filter(name=name).count() == 1

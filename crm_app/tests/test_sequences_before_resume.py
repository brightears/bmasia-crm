"""What has to hold before the suspended sequence jobs could be resumed. Invented data only; no email leaves."""
import smtplib
import threading
import time
from datetime import timedelta
from io import StringIO
from unittest import mock

import pytest
from django.core import mail
from django.core.mail.backends.locmem import EmailBackend
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from crm_app.management.commands.process_prospect_sequences import Command
from crm_app.models import (
    AIEmailDraft, Contact, EmailLog, EmailSequence, Opportunity, ProspectEnrollment, ProspectSequence,
    ProspectSequenceStep, ProspectStepExecution, SequenceEnrollment, SequenceStep, SequenceStepExecution, User,
)
from crm_app.services.email_service import EmailService
from crm_app.services.mail_watch import MAIL_TIMEOUT, WatchedConnection
from crm_app.services.sequence_steps import email_logs_of
from crm_app.tests.test_send_now_once import (  # noqa: F401 (fixtures)
    client, enrollment, interrupt, make_enrollment, postgres_only, release, run_job, send, send_now, step,
)

pytestmark = pytest.mark.django_db
NOTHING = {'sent': 0, 'failed': 0, 'skipped': 0}


def plan(execution, days_ago):
    planned = timezone.now() - timedelta(days=days_ago)
    SequenceStepExecution.objects.filter(pk=execution.pk).update(scheduled_for=planned)


def overdue(client):
    return client.get('/api/v1/sequence-executions/overdue/').json()


def set_status(client, enrollment, status):
    response = client.patch(f'/api/v1/sequence-enrollments/{enrollment.pk}/', {'status': status}, format='json')
    assert response.status_code == 200, response.content
    return response.json()


# ------------------------------------------------------------------ 1. overdue steps wait for a person

@pytest.mark.parametrize('days_ago, sent', [(90, 0), (8, 0), (6, 1), (0, 1)])
def test_the_job_sends_nothing_planned_more_than_a_week_ago(enrollment, client, send, days_ago, sent):
    first = step(enrollment, 1)
    plan(first, days_ago)
    assert run_job() == {**NOTHING, 'sent': sent}
    assert send.call_count == sent
    assert [row['id'] for row in overdue(client)] == ([] if sent else [str(first.pk)])


def test_an_overdue_step_is_listed_and_sent_only_by_a_person(enrollment, client, send):
    plan(step(enrollment, 1), 90)
    row = overdue(client)[0]
    assert (row['enrollment'], row['sequence_name'], row['step_name'], row['contact_name']) == (
        str(enrollment.pk), 'Sequence', 'Step 1', 'Kim Enrolled')
    assert row['scheduled_for']
    out = StringIO()
    call_command('send_emails', type='sequences', dry_run=True, force=True, stdout=out)
    assert '1 sequence step is more than 7 days overdue' in out.getvalue()
    assert 'Would process 0 pending sequence steps' in out.getvalue()
    assert send_now(client, enrollment).status_code == 200
    assert send.call_count == 1 and overdue(client) == []


def test_a_released_overdue_step_waits_for_a_person(enrollment, client, send):
    first = interrupt(enrollment)
    plan(first, 90)
    assert release(client, first, False).status_code == 200
    assert run_job() == NOTHING
    assert [row['id'] for row in overdue(client)] == [str(first.pk)]
    send.assert_not_called()


def test_the_step_after_an_old_one_released_as_sent_waits_for_a_person(enrollment, client, send):
    assert release(client, interrupt(enrollment, minutes=60 * 24 * 90), True).status_code == 200
    assert run_job() == NOTHING
    assert [row['step_name'] for row in overdue(client)] == ['Step 2']
    send.assert_not_called()


def test_overdue_steps_of_a_stopped_enrolment_and_of_held_quarterly_care_are_not_listed(enrollment, client):
    plan(step(enrollment, 1), 90)
    set_status(client, enrollment, 'paused')
    assert overdue(client) == []
    SequenceEnrollment.objects.update(status='active')
    EmailSequence.objects.update(sequence_type='auto_quarterly')
    with mock.patch('crm_app.cara_ownership.legacy_quarterly_enabled', return_value=False):
        assert overdue(client) == []


# ------------------------------------------------------------------ 2. pause, a run, resume

def test_a_step_skipped_during_a_pause_comes_back_on_resume(enrollment, client, send):
    set_status(client, enrollment, 'paused')
    assert run_job() == {**NOTHING, 'skipped': 1}
    assert step(enrollment, 1).status == 'skipped'
    assert 'resume_note' not in set_status(client, enrollment, 'active')
    assert step(enrollment, 1).status == 'scheduled'
    assert run_job() == {**NOTHING, 'sent': 1}


def test_a_later_step_skipped_during_a_pause_comes_back_on_resume(enrollment, client, send):
    run_job()
    plan(step(enrollment, 2), 1)
    SequenceStepExecution.objects.filter(pk=step(enrollment, 1).pk).update(sent_at=timezone.now() - timedelta(days=4))
    assert client.post(f'/api/v1/sequence-enrollments/{enrollment.pk}/unenroll/', {}, format='json').status_code == 200
    assert step(enrollment, 2).status == 'skipped'
    set_status(client, enrollment, 'active')
    assert run_job() == {**NOTHING, 'sent': 1}


def test_resuming_after_a_long_pause_says_that_a_person_has_to_send(enrollment, client, send):
    SequenceEnrollment.objects.update(enrolled_at=timezone.now() - timedelta(days=60))
    set_status(client, enrollment, 'paused')
    SequenceStepExecution.objects.update(status='skipped')
    note = set_status(client, enrollment, 'active')['resume_note']
    assert 'Step 1 was planned for' in note and 'not sent on its own' in note
    assert run_job() == NOTHING and len(overdue(client)) == 1


@pytest.mark.parametrize('status, words', [('failed', 'mailbox full'), ('pending', 'An Admin has to settle it')])
def test_resuming_says_what_a_stuck_step_needs(enrollment, client, send, status, words):
    set_status(client, enrollment, 'paused')
    SequenceStepExecution.objects.update(status=status, error_message='mailbox full')
    assert words in set_status(client, enrollment, 'active')['resume_note']
    assert step(enrollment, 1).status == status


def test_resuming_for_a_contact_who_left_says_so(enrollment, client, send):
    set_status(client, enrollment, 'paused')
    Contact.objects.update(is_active=False)
    assert 'inactive' in set_status(client, enrollment, 'active')['resume_note']


def test_a_run_that_read_the_pause_too_early_does_not_skip_a_resumed_step(enrollment, send):
    stale = step(enrollment, 1)  # read while paused; the person resumed before the run got here
    EmailService._skip_scheduled_step(stale)
    assert step(enrollment, 1).status == 'scheduled'


# ------------------------------------------------------------------ 3. and 5. what the mail server said

class Server(EmailBackend):
    """Fails at one point of the conversation, like a real mail server."""
    at, error = None, None

    def open(self):
        if self.at == 'open':
            raise self.error

    def send_messages(self, messages):
        if self.at == 'send':
            raise self.error
        count = super().send_messages(messages)
        if self.at == 'after':
            raise self.error
        return count


@pytest.fixture
def server(settings):
    settings.EMAIL_BACKEND = f'{__name__}.Server'
    yield Server
    Server.at = Server.error = None


@pytest.mark.parametrize('at, error', [
    ('open', ConnectionRefusedError()), ('open', TimeoutError()),
    ('send', smtplib.SMTPDataError(550, b'refused')), ('send', smtplib.SMTPRecipientsRefused({})),
])
def test_an_email_that_certainly_did_not_leave_is_tried_again(enrollment, server, at, error):
    server.at, server.error = at, error
    assert run_job() == {**NOTHING, 'failed': 1}
    assert step(enrollment, 1).status == 'scheduled'
    server.at = None
    assert run_job() == {**NOTHING, 'sent': 1}
    assert len(mail.outbox) == 1


@pytest.mark.parametrize('error', [
    smtplib.SMTPServerDisconnected('lost'), TimeoutError(), ConnectionResetError(), smtplib.SMTPDataError(-1, b''),
])
def test_an_email_that_may_have_left_is_not_sent_again(enrollment, client, server, error):
    server.at, server.error = 'after', error
    assert run_job() == {**NOTHING, 'failed': 1}
    server.at = None
    for _ in range(2):
        assert run_job() == NOTHING
    assert len(mail.outbox) == 1
    first = step(enrollment, 1)
    assert first.status == 'pending' and first.email_log == EmailLog.objects.get()
    row, = client.get('/api/v1/sequence-executions/interrupted/').json()  # at once, not after half an hour
    assert row['id'] == str(first.pk) and 'may have been sent' in row['note']
    assert len(row['email_logs']) == 1
    response = send_now(client, enrollment)
    assert (response.status_code, response.json()['code']) == (409, 'may_have_been_sent')
    assert len(mail.outbox) == 1
    assert release(client, first, True).status_code == 200
    assert step(enrollment, 1).status == 'sent' and step(enrollment, 2).status == 'scheduled'


def test_an_email_that_may_have_left_can_be_put_back_by_an_admin(enrollment, client, server):
    server.at, server.error = 'after', TimeoutError()
    run_job()
    server.at = None
    assert release(client, step(enrollment, 1), False).status_code == 200
    assert (step(enrollment, 1).status, step(enrollment, 1).error_message) == ('scheduled', '')
    assert run_job() == {**NOTHING, 'sent': 1}


def test_the_senders_own_connection_has_a_timeout_and_is_watched():
    User.objects.create_user('sender', smtp_email='sender@example.test', smtp_password='test-only')
    with mock.patch('django.core.mail.get_connection') as made:
        EmailService()._get_smtp_connection_for_sender('Sender <sender@example.test>')
    assert made.call_args.kwargs['timeout'] == MAIL_TIMEOUT
    own = mock.Mock(send_messages=mock.Mock(return_value=1))
    watched = WatchedConnection(own)
    assert watched.send_messages([mock.Mock(extra_headers={'X-BMAsia-Email-ID': 'log-1'})]) == 1
    assert (watched.result, watched.email_log_id) == (WatchedConnection.SENT, 'log-1')
    own.open.assert_called_once_with()
    own.close.assert_called_once_with()


def log_for(enrollment, **fields):
    return EmailLog.objects.create(contact=enrollment.contact, company=enrollment.company, email_type='sequence',
                                   from_email='a@example.test', to_email='kim@example.test', subject='Other words',
                                   body_html='', body_text='', **fields)


def test_a_release_sees_an_email_whose_template_was_changed_since(enrollment, client):
    first = interrupt(enrollment)
    log = log_for(enrollment, status='sent', sent_at=timezone.now())  # not the template the step has now
    assert list(email_logs_of(step(enrollment, 1))) == [log]
    assert release(client, first, False).json()['code'] == 'email_was_sent'


def test_a_release_ignores_an_email_that_belongs_to_another_step(enrollment, client):
    interrupt(enrollment)
    other = SequenceStepExecution.objects.create(
        enrollment=enrollment, step=SequenceStep.objects.get(step_number=2), scheduled_for=timezone.now(),
        status='sent', email_log=log_for(enrollment, status='sent'))
    assert list(email_logs_of(step(enrollment, 1))) == []
    assert list(email_logs_of(other)) == []  # written before that row, so not since its claim


# ------------------------------------------------------------------ 4. an edit of the enrolment

def test_an_edit_does_not_write_back_what_changed_meanwhile(enrollment, client, send):
    from crm_app.views import SequenceEnrollmentViewSet
    real = SequenceEnrollmentViewSet.perform_update

    def slower(view, serializer):
        EmailService().unenroll_contact(enrollment.pk)
        return real(view, serializer)

    with mock.patch.object(SequenceEnrollmentViewSet, 'perform_update', slower):
        response = client.patch(f'/api/v1/sequence-enrollments/{enrollment.pk}/', {'current_step_number': 1}, format='json')
    assert response.status_code == 200
    enrollment.refresh_from_db()
    assert enrollment.status == 'paused' and 'Unenrolled on' in enrollment.notes
    assert response.json()['status'] == 'paused'


@postgres_only
@pytest.mark.django_db(transaction=True)
def test_an_edit_waits_for_the_step_being_claimed():
    from django.db import transaction
    from rest_framework.test import APIClient
    enrollment = make_enrollment()
    api = APIClient()
    api.force_authenticate(enrollment.sequence.created_by)
    held, done = threading.Event(), []

    def edit():
        try:
            held.wait(timeout=10)
            done.append((set_status(api, enrollment, 'active')['status'], time.monotonic()))
        finally:
            connection.close()

    thread = threading.Thread(target=edit)
    thread.start()
    with transaction.atomic():
        SequenceEnrollment.objects.select_for_update().get(pk=enrollment.pk)
        held.set()
        time.sleep(1)
        assert done == []
        SequenceEnrollment.objects.filter(pk=enrollment.pk).update(notes='written meanwhile')
    thread.join(timeout=30)
    enrollment.refresh_from_db()
    assert done and enrollment.notes == 'written meanwhile'


# ------------------------------------------------------------------ 1., 5. and 6. the prospect job

@pytest.fixture
def prospect(enrollment):
    opportunity = Opportunity.objects.create(company=enrollment.company, name='Deal', stage='Contacted',
                                             owner=enrollment.sequence.created_by)
    sequence = ProspectSequence.objects.create(name='Prospects', trigger_type='manual')
    for number in (1, 2):
        ProspectSequenceStep.objects.create(sequence=sequence, step_number=number, action_type='email', delay_days=0,
                                            email_subject_template='Hello',
                                            email_body_template='<p>Hello</p>')
    enrolled = ProspectEnrollment.objects.create(sequence=sequence, opportunity=opportunity, contact=enrollment.contact,
                                                 status='active', enrollment_source='manual')
    return ProspectStepExecution.objects.create(enrollment=enrolled, step=sequence.steps.get(step_number=1),
                                                scheduled_for=timezone.now())


def run_prospects(**options):
    out = StringIO()
    with mock.patch('crm_app.management.commands.process_prospect_sequences.ProspectEnrollmentService'), \
            mock.patch('crm_app.management.commands.process_prospect_sequences.AIEmailService'):
        call_command('process_prospect_sequences', force=True, stdout=out, **options)
    return out.getvalue()


def test_the_prospect_job_leaves_overdue_steps_until_a_person_resumes_them(prospect, client):
    ProspectStepExecution.objects.update(scheduled_for=timezone.now() - timedelta(days=90))
    out = run_prospects()
    assert '1 prospect step is more than 7 days overdue' in out
    assert mail.outbox == []
    for action in ('pause', 'resume'):  # a person goes ahead
        assert client.post(f'/api/v1/prospect-enrollments/{prospect.enrollment_id}/{action}/').status_code == 200
    run_prospects()
    assert len(mail.outbox) == 1


def test_a_prospect_email_is_claimed_first_and_never_sent_twice(prospect, server):
    seen = []

    def look(*args, **kwargs):
        seen.append(ProspectStepExecution.objects.get(pk=prospect.pk).status)
        run_prospects()  # a second run at the same moment
        return True, 'sent'

    with mock.patch('crm_app.management.commands.process_prospect_sequences.email_service.send_email',
                    side_effect=look) as sender:
        run_prospects()
    assert seen == ['failed'] and sender.call_count == 1
    prospect.refresh_from_db()
    assert (prospect.status, prospect.error_message) == ('sent', '')


def test_a_prospect_email_that_may_have_left_says_so_and_is_not_repeated(prospect, server):
    server.at, server.error = 'after', TimeoutError()
    run_prospects()
    prospect.refresh_from_db()
    assert prospect.status == 'failed' and 'may have been sent' in prospect.error_message
    run_prospects()
    assert len(mail.outbox) == 1


def draft_of(prospect, **fields):
    ProspectStepExecution.objects.filter(pk=prospect.pk).update(status='pending_approval')
    return AIEmailDraft.objects.create(execution=prospect, subject='Hello', body_html='<p>Hello</p>',
                                       **{'expires_at': timezone.now() - timedelta(minutes=1), **fields})


def test_an_old_draft_expires_and_the_sequence_goes_on(prospect):
    draft = draft_of(prospect)
    assert Command()._expire_old_drafts(timezone.now(), False) == 1
    draft.refresh_from_db()
    prospect.refresh_from_db()
    assert (draft.status, prospect.status) == ('expired', 'expired')
    assert prospect.enrollment.executions.filter(step__step_number=2, status='pending').count() == 1


@pytest.mark.parametrize('draft_status, step_status', [
    ('approved', 'sent'), ('approved', 'failed'), ('edited', 'pending_approval'), ('rejected', 'skipped')])
def test_expiry_leaves_a_draft_that_somebody_settled_meanwhile(prospect, draft_status, step_status):
    draft = draft_of(prospect)
    real = AIEmailDraft.objects.filter

    def settled(*args, **kwargs):  # the job has read its list; the person is faster than its first change
        found = list(real(*args, **kwargs).select_related('execution')) if 'expires_at__lt' in kwargs else None
        if found is None or settled.done:
            return real(*args, **kwargs)
        settled.done = True
        real(pk=draft.pk).update(status=draft_status)
        ProspectStepExecution.objects.filter(pk=prospect.pk).update(status=step_status)
        rows = mock.MagicMock()
        rows.select_related.return_value = rows
        rows.count.return_value = len(found)
        rows.__iter__.return_value = iter(found)
        return rows

    settled.done = False
    with mock.patch.object(AIEmailDraft.objects, 'filter', settled):
        assert Command()._expire_old_drafts(timezone.now(), False) == 0
    draft.refresh_from_db()
    prospect.refresh_from_db()
    assert (draft.status, prospect.status) == (draft_status, step_status)
    assert not prospect.enrollment.executions.filter(step__step_number=2).exists()


# ------------------------------------------------------------------ 7. the timeline and 8. the look before a resume

def test_the_timeline_is_in_the_order_of_the_steps(enrollment, client, send):
    run_job()
    rows = client.get('/api/v1/sequence-executions/', {'enrollment': str(enrollment.pk),
                                                       'ordering': 'step__step_number'}).json()['results']
    assert [row['step_name'] for row in rows] == ['Step 1', 'Step 2']


def test_the_look_before_a_resume_counts_by_age_and_changes_nothing(enrollment, prospect):
    first = step(enrollment, 1)
    plan(first, 90.5)
    template = first.step.email_template
    for number, status, days in ((3, 'failed', 20), (4, 'pending', 3), (5, 'scheduled', -2), (6, 'sent', 50)):
        extra = SequenceStep.objects.create(sequence=enrollment.sequence, step_number=number, name=f'Step {number}',
                                            email_template=template, delay_days=0)
        plan(SequenceStepExecution.objects.create(enrollment=enrollment, step=extra, status=status,
                                                  scheduled_for=timezone.now()), days)
    ProspectStepExecution.objects.update(scheduled_for=timezone.now() - timedelta(days=40))
    out = StringIO()
    with CaptureQueriesContext(connection) as queries:
        call_command('count_overdue_sequence_steps', stdout=out)
    assert all(query['sql'].lstrip().upper().startswith('SELECT') for query in queries)
    lines = [' '.join(line.split()) for line in out.getvalue().splitlines()]
    assert 'scheduled, enrolment active 0 0 0 1 1' in lines   # up to 7, 8 to 30, 31 to 90, over 90 days, all
    assert 'failed, enrolment active 0 1 0 0 1' in lines
    assert 'pending, enrolment active 1 0 0 0 1' in lines
    assert lines.count('pending, enrolment active 0 0 1 0 1') == 1  # the prospect step
    assert 'Kim' not in out.getvalue()


def test_archiving_a_sequence_from_the_overview_is_accepted(enrollment, client):
    url = f'/api/v1/email-sequences/{enrollment.sequence_id}/'
    assert client.patch(url, {'status': 'archived'}, format='json').status_code == 200
    enrollment.sequence.refresh_from_db()
    assert enrollment.sequence.status == 'archived'

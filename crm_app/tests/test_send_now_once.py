"""A sequence step is emailed once, only while its enrolment is active, and never early without a question.

Invented data only. The sender is replaced: no email leaves.
"""
import threading
import time
from datetime import timedelta
from io import StringIO
from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.db import connection
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from crm_app.models import (
    AuditLog, Company, Contact, EmailLog, EmailSequence, EmailTemplate, SequenceEnrollment, SequenceStep,
    SequenceStepExecution,
)
from crm_app.services.email_service import EmailService

pytestmark = pytest.mark.django_db
postgres_only = pytest.mark.skipif(connection.vendor != 'postgresql', reason='row locks need PostgreSQL')


def make_enrollment(delays=(0, 3)):
    owner = get_user_model().objects.create_user(username='seq-owner', password='test-only-password', role='Admin')
    company = Company.objects.create(name='Example Harbour Hotel', country='Thailand')
    contact = Contact.objects.create(company=company, name='Kim Enrolled', email='kim@example.test')
    template = EmailTemplate.objects.create(name='Step', template_type='payment_reminder', subject='Hello',
                                            body_text='Hello', body_html='<p>Hello</p>')
    sequence = EmailSequence.objects.create(name='Sequence', created_by=owner, sequence_type='manual', status='active')
    for number, delay in enumerate(delays, start=1):
        SequenceStep.objects.create(sequence=sequence, step_number=number, name=f'Step {number}',
                                    email_template=template, delay_days=delay)
    return EmailService().enroll_contact_in_sequence(sequence.pk, contact.pk, company.pk)


@pytest.fixture
def enrollment():
    return make_enrollment()


def step(enrollment, number):
    return SequenceStepExecution.objects.get(enrollment=enrollment, step__step_number=number)


@pytest.fixture
def send():
    with mock.patch.object(EmailService, 'send_email', return_value=(True, 'sent')) as send:
        yield send


@pytest.fixture
def client(enrollment):
    client = APIClient()
    client.force_authenticate(enrollment.sequence.created_by)
    return client


def send_now(client, enrollment, **body):
    return client.post(f'/api/v1/sequence-enrollments/{enrollment.pk}/trigger_send/', body, format='json')


# ------------------------------------------------------------------ execute_sequence_step

@pytest.mark.parametrize('status', ['sent', 'skipped', 'failed', 'pending'])
def test_a_step_that_is_not_scheduled_is_not_sent(enrollment, send, status):
    first = step(enrollment, 1)
    SequenceStepExecution.objects.filter(pk=first.pk).update(status=status)
    assert EmailService().execute_sequence_step(first.pk) is False
    send.assert_not_called()
    first.refresh_from_db()
    assert (first.status, first.attempt_count) == (status, 0)


@pytest.mark.parametrize('status', ['paused', 'completed', 'unsubscribed'])
def test_a_step_of_an_enrolment_that_is_not_active_is_not_sent(enrollment, send, status):
    SequenceEnrollment.objects.filter(pk=enrollment.pk).update(status=status)
    first = step(enrollment, 1)
    assert EmailService().execute_sequence_step(first.pk) is False
    send.assert_not_called()
    first.refresh_from_db()
    assert (first.status, first.attempt_count) == ('scheduled', 0)


def test_the_step_is_claimed_before_the_email_goes_out(enrollment, send):
    """A crash while sending leaves the step claimed: it is not sent a second time on its own."""
    first = step(enrollment, 1)

    def look(*args, **kwargs):
        assert step(enrollment, 1).status == 'pending'
        assert EmailService().execute_sequence_step(first.pk) is False
        return True, 'sent'

    send.side_effect = look
    assert EmailService().execute_sequence_step(first.pk) is True
    assert send.call_count == 1
    assert step(enrollment, 1).status == 'sent'


def test_a_failed_send_is_retried_and_given_up_after_three_attempts(enrollment, send):
    send.return_value = (False, 'refused')
    first = step(enrollment, 1)
    for status in ('scheduled', 'scheduled', 'failed', 'failed'):
        assert EmailService().execute_sequence_step(first.pk) is False
        assert step(enrollment, 1).status == status
    assert send.call_count == 3


def test_an_error_after_the_email_left_does_not_send_it_again(enrollment, send):
    first = step(enrollment, 1)
    with mock.patch.object(EmailService, 'schedule_missing_step', side_effect=RuntimeError('database went away')):
        assert EmailService().execute_sequence_step(first.pk) is True
    assert step(enrollment, 1).status == 'sent'
    assert EmailService().execute_sequence_step(first.pk) is False
    assert send.call_count == 1


def test_a_pause_while_the_email_goes_out_is_kept(enrollment, send):
    def pause(*args, **kwargs):
        EmailService().unenroll_contact(enrollment.pk)
        return True, 'sent'

    send.side_effect = pause
    assert EmailService().execute_sequence_step(step(enrollment, 1).pk) is True
    enrollment.refresh_from_db()
    assert (enrollment.status, enrollment.current_step_number) == ('paused', 2)
    assert 'Unenrolled on' in enrollment.notes
    assert not SequenceStepExecution.objects.filter(enrollment=enrollment, step__step_number=2).exists()


def test_the_loop_counts_a_step_sent_by_somebody_else_as_skipped(enrollment, send):
    first = step(enrollment, 1)

    def sent_elsewhere(service, execution_id):
        SequenceStepExecution.objects.filter(pk=first.pk).update(status='sent')
        return False

    with mock.patch.object(EmailService, 'is_business_hours', return_value=True), \
            mock.patch.object(EmailService, 'execute_sequence_step', sent_elsewhere):
        assert EmailService().process_sequence_steps() == {'sent': 0, 'failed': 0, 'skipped': 1}


# ------------------------------------------------------------------ "send now"

def test_send_now_asks_before_it_sends_a_later_step_early(enrollment, client, send):
    assert send_now(client, enrollment).status_code == 200  # step 1 is due
    second = step(enrollment, 2)
    for _ in range(2):  # clicking again is not a yes
        response = send_now(client, enrollment)
        assert response.status_code == 409
        body = response.json()
        assert (body['code'], body['execution_id'], body['step_number']) == ('before_planned_date', str(second.pk), 2)
        assert body['scheduled_for'] and 'planned for' in body['error']
    assert send.call_count == 1
    assert send_now(client, enrollment, send_early=str(second.pk)).status_code == 200
    assert send.call_count == 2


@pytest.mark.parametrize('answer', [True, 'true', 'yes', 1, '', None])
def test_a_yes_must_name_the_step(enrollment, client, send, answer):
    send_now(client, enrollment)
    assert send_now(client, enrollment, send_early=answer).json()['code'] == 'before_planned_date'
    assert send.call_count == 1


def test_a_yes_for_one_step_is_not_a_yes_for_the_next(client, enrollment, send):
    SequenceStep.objects.create(sequence=enrollment.sequence, step_number=3, name='Step 3', delay_days=3,
                                email_template=step(enrollment, 1).step.email_template)
    send_now(client, enrollment)
    yes = {'send_early': str(step(enrollment, 2).pk)}
    assert send_now(client, enrollment, **yes).status_code == 200
    response = send_now(client, enrollment, **yes)  # the same click twice
    assert (response.status_code, response.json()['step_number']) == (409, 3)
    assert send.call_count == 2


@pytest.mark.parametrize('status', ['paused', 'unsubscribed'])
def test_send_now_on_a_stopped_enrolment_sends_nothing(enrollment, client, send, status):
    SequenceEnrollment.objects.filter(pk=enrollment.pk).update(status=status)
    response = send_now(client, enrollment)
    assert (response.status_code, response.json()['code']) == (409, 'enrollment_not_active')
    send.assert_not_called()


def test_send_now_for_a_step_being_sent_says_so(enrollment, client, send):
    SequenceStepExecution.objects.filter(pk=step(enrollment, 1).pk).update(status='pending')
    response = send_now(client, enrollment)
    assert (response.status_code, response.json()['code']) == (409, 'already_handled')
    send.assert_not_called()


def test_send_now_on_a_completed_enrolment_is_refused_without_a_server_error(enrollment, client, send):
    SequenceEnrollment.objects.filter(pk=enrollment.pk).update(status='completed')
    response = send_now(client, enrollment)
    assert (response.status_code, response.json()['code']) == (409, 'enrollment_not_active')
    send.assert_not_called()


def test_send_now_on_an_enrolment_paused_in_the_meantime_says_so(enrollment, client, send):
    real = EmailService.execute_sequence_step

    def paused_first(service, execution_id):
        SequenceEnrollment.objects.filter(pk=enrollment.pk).update(status='paused')
        return real(service, execution_id)

    with mock.patch.object(EmailService, 'execute_sequence_step', paused_first):
        response = send_now(client, enrollment)
    assert (response.status_code, response.json()['code']) == (409, 'enrollment_not_active')
    send.assert_not_called()


def test_an_enrolment_without_a_company_uses_the_contacts_company(enrollment, client):
    SequenceEnrollment.objects.filter(pk=enrollment.pk).update(company=None)
    assert send_now(client, enrollment).status_code == 200
    assert len(mail.outbox) == 1
    assert EmailLog.objects.get().company == enrollment.contact.company


# ------------------------------------------------------------------ a missing next step

def lose_the_follow_up(enrollment):
    with mock.patch.object(EmailService, 'schedule_missing_step', side_effect=RuntimeError('database went away')):
        assert EmailService().execute_sequence_step(step(enrollment, 1).pk) is True
    assert not SequenceStepExecution.objects.filter(enrollment=enrollment, step__step_number=2).exists()


def run_job():
    with mock.patch.object(EmailService, 'is_business_hours', return_value=True):
        return EmailService().process_sequence_steps()


def test_the_job_schedules_a_missing_next_step_and_sends_nothing_twice(enrollment, send):
    lose_the_follow_up(enrollment)
    for _ in range(2):
        assert run_job() == {'sent': 0, 'failed': 0, 'skipped': 0}
    second = step(enrollment, 2)
    assert (second.status, second.scheduled_for) == ('scheduled', step(enrollment, 1).sent_at + timedelta(days=3))
    enrollment.refresh_from_db()
    assert (enrollment.status, enrollment.current_step_number) == ('active', 2)
    assert enrollment.started_at
    assert send.call_count == 1


def test_send_now_schedules_a_missing_next_step_and_asks(enrollment, client, send):
    lose_the_follow_up(enrollment)
    response = send_now(client, enrollment)
    assert (response.status_code, response.json()['code']) == (409, 'before_planned_date')
    assert response.json()['step_number'] == 2
    assert send.call_count == 1


def test_the_job_completes_an_enrolment_whose_last_step_was_sent(send):
    enrollment = make_enrollment(delays=(0,))
    lose_the_follow_up(enrollment)
    run_job()
    enrollment.refresh_from_db()
    assert enrollment.status == 'completed' and enrollment.completed_at
    assert send.call_count == 1


def test_the_job_leaves_a_long_overdue_missing_step_to_a_person(enrollment, client, send, caplog):
    lose_the_follow_up(enrollment)
    SequenceStepExecution.objects.filter(enrollment=enrollment).update(sent_at=timezone.now() - timedelta(days=60))
    run_job()
    assert not SequenceStepExecution.objects.filter(enrollment=enrollment, step__step_number=2).exists()
    assert 'long overdue' in caplog.text
    assert send.call_count == 1
    assert send_now(client, enrollment).status_code == 200  # a person decides: it is due
    assert send.call_count == 2


@pytest.mark.parametrize('status', ['failed', 'skipped', 'pending', 'scheduled'])
def test_the_job_does_not_touch_a_step_that_exists(enrollment, send, status):
    EmailService().execute_sequence_step(step(enrollment, 1).pk)
    SequenceStepExecution.objects.filter(pk=step(enrollment, 2).pk).update(status=status)
    run_job()
    assert step(enrollment, 2).status == status
    assert send.call_count == 1


def test_the_job_leaves_a_quarterly_sequence_held_by_cara_alone(enrollment, send):
    lose_the_follow_up(enrollment)
    EmailSequence.objects.update(sequence_type='auto_quarterly')
    with mock.patch('crm_app.cara_ownership.legacy_quarterly_enabled', return_value=False):
        run_job()
    assert not SequenceStepExecution.objects.filter(enrollment=enrollment, step__step_number=2).exists()


@pytest.mark.parametrize('how', ['resume', 'job'])
def test_an_enrolment_paused_during_the_send_goes_on_after_it_is_resumed(enrollment, client, send, how):
    def pause(*args, **kwargs):
        SequenceEnrollment.objects.filter(pk=enrollment.pk).update(status='paused')
        return True, 'sent'

    send.side_effect = pause
    EmailService().execute_sequence_step(step(enrollment, 1).pk)
    assert not SequenceStepExecution.objects.filter(enrollment=enrollment, step__step_number=2).exists()
    if how == 'resume':
        response = client.patch(f'/api/v1/sequence-enrollments/{enrollment.pk}/', {'status': 'active'}, format='json')
        assert response.status_code == 200, response.content
    else:
        SequenceEnrollment.objects.filter(pk=enrollment.pk).update(status='active')
        run_job()
    assert step(enrollment, 2).status == 'scheduled'
    assert send.call_count == 1


def test_a_step_sent_meanwhile_is_not_scheduled_again(enrollment, send):
    """Two clicks after a resumed pause: the slower one must not put the sent step back."""
    first = step(enrollment, 1)
    SequenceStepExecution.objects.filter(pk=first.pk).update(status='skipped')
    execution = SequenceStepExecution.objects.get(pk=first.pk)
    SequenceStepExecution.objects.filter(pk=first.pk).update(status='sent')
    with mock.patch.object(SequenceStepExecution.objects, 'get_or_create', return_value=(execution, False)):
        assert EmailService().schedule_step_execution(enrollment, 1) is None
    assert step(enrollment, 1).status == 'sent'


# ------------------------------------------------------------------ interrupted steps

def interrupt(enrollment, minutes=60, log=None):
    """Step 1 was claimed ``minutes`` ago and never finished; ``log`` is the status of its email log, if any."""
    first = step(enrollment, 1)
    claimed = timezone.now() - timedelta(minutes=minutes)
    SequenceStepExecution.objects.filter(pk=first.pk).update(status='pending', attempt_count=1, updated_at=claimed)
    if log:
        EmailLog.objects.create(company=enrollment.company, contact=enrollment.contact, email_type='sequence',
                                template_used=first.step.email_template, from_email='a@example.test',
                                to_email='kim@example.test', subject='Hello', body_html='', body_text='', status=log,
                                sent_at=timezone.now() if log == 'sent' else None)
    return first


def release(client, execution, email_left):
    return client.post(f'/api/v1/sequence-executions/{execution.pk}/release/', {'email_left': email_left},
                       format='json')


def test_interrupted_steps_are_listed_with_their_email_log(enrollment, client):
    first = interrupt(enrollment, log='pending')
    body = client.get('/api/v1/sequence-executions/interrupted/').json()
    assert [row['id'] for row in body] == [str(first.pk)]
    row = body[0]
    assert (row['sequence_name'], row['contact_name'], row['step_name']) == ('Sequence', 'Kim Enrolled', 'Step 1')
    assert row['interrupted_at'] and [log['status'] for log in row['email_logs']] == ['pending']


def test_a_step_being_sent_right_now_is_not_interrupted(enrollment, client):
    first = interrupt(enrollment, minutes=5)
    assert client.get('/api/v1/sequence-executions/interrupted/').json() == []
    assert release(client, first, False).status_code == 409
    assert step(enrollment, 1).status == 'pending'


def test_the_job_reports_interrupted_steps(enrollment, send, caplog):
    first = interrupt(enrollment)
    run_job()
    assert 'interrupted while sending' in caplog.text and str(first.pk) in caplog.text
    out = StringIO()
    call_command('send_emails', type='sequences', dry_run=True, force=True, stdout=out)
    assert '1 sequence step was interrupted' in out.getvalue()
    send.assert_not_called()


def test_a_released_step_that_did_not_leave_is_sent_once(enrollment, client, send):
    first = interrupt(enrollment, log='failed')
    assert release(client, first, False).status_code == 200
    assert step(enrollment, 1).status == 'scheduled'
    send.assert_not_called()  # releasing sends nothing itself
    audit = AuditLog.objects.get(model_name='SequenceStepExecution')
    assert audit.user == enrollment.sequence.created_by and audit.changes == {'status': ['pending', 'scheduled']}
    assert release(client, first, False).status_code == 409  # a second click
    assert run_job()['sent'] == 1
    assert send.call_count == 1


@pytest.mark.parametrize('log', [None, 'pending', 'sent'])
def test_a_released_step_that_left_counts_as_sent_and_the_next_is_scheduled(enrollment, client, send, log):
    first = interrupt(enrollment, log=log)
    assert release(client, first, True).status_code == 200
    done = step(enrollment, 1)
    assert done.status == 'sent' and done.sent_at and bool(done.email_log) == bool(log)
    assert step(enrollment, 2).status == 'scheduled'
    run_job()
    send.assert_not_called()


def test_a_step_whose_log_says_sent_cannot_be_released_for_sending(enrollment, client):
    first = interrupt(enrollment, log='sent')
    response = release(client, first, False)
    assert (response.status_code, response.json()['code']) == (409, 'email_was_sent')
    assert step(enrollment, 1).status == 'pending'


@pytest.mark.parametrize('answer', [None, '', 'maybe', 'false', 0])
def test_a_release_needs_a_clear_answer(enrollment, client, answer):
    assert release(client, interrupt(enrollment), answer).status_code == 400
    assert step(enrollment, 1).status == 'pending'


@pytest.mark.parametrize('who', ['sales', 'token'])
def test_only_an_admin_on_the_website_releases(enrollment, who):
    first = interrupt(enrollment)
    user = get_user_model().objects.create_user(username=who, password='test-only-password',
                                                role='Sales' if who == 'sales' else 'Admin')
    client = APIClient()
    if who == 'token':
        client.credentials(HTTP_AUTHORIZATION=f'Token {Token.objects.create(user=user).key}')
    else:
        client.force_authenticate(user)
    assert release(client, first, False).status_code == 403
    assert step(enrollment, 1).status == 'pending'


# ------------------------------------------------------------------ two at the same moment

@postgres_only
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('second', ['send_now', 'loop'])
def test_two_at_once_send_one_email(second):
    enrollment = make_enrollment()
    first = step(enrollment, 1)
    user = enrollment.sequence.created_by
    start = threading.Barrier(2)
    results, errors = [], []

    def click():
        client = APIClient()
        client.force_authenticate(user)
        results.append(send_now(client, enrollment).status_code)

    def job():
        results.append(EmailService().execute_sequence_step(first.pk))

    def run(target):
        try:
            start.wait(timeout=10)
            target()
        except Exception as exc:  # reported by the assertion below
            errors.append(exc)
        finally:
            connection.close()

    def slow(*args, **kwargs):
        time.sleep(0.5)
        return True, 'sent'

    with mock.patch.object(EmailService, 'send_email', side_effect=slow) as send:
        threads = [threading.Thread(target=run, args=(t,)) for t in (click, click if second == 'send_now' else job)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
    assert errors == []
    assert len(results) == 2
    assert send.call_count == 1
    assert step(enrollment, 1).status == 'sent'
    assert timezone.now() + timedelta(days=2) < step(enrollment, 2).scheduled_for

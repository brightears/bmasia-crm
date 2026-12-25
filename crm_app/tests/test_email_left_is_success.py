"""Once the mail server took an email, no sender says it failed: a failure is retried or sent again by hand.

Invented data only. Mail goes to Django's in-memory outbox.
"""
import logging
from datetime import timedelta
from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.db import DatabaseError
from django.utils import timezone
from rest_framework.test import APIClient

from crm_app.models import (
    AIEmailDraft, Company, Contact, DocumentAttachment, EmailLog, EmailTemplate, Note, Opportunity, ProspectEnrollment,
    ProspectSequence, ProspectSequenceStep, ProspectStepExecution, WinBackCandidate,
)
from crm_app.services import winback_service
from crm_app.services.email_service import EmailService
from crm_app.tests.test_send_now_once import make_enrollment, step

pytestmark = pytest.mark.django_db


@pytest.fixture
def company():
    return Company.objects.create(name='Example Harbour Hotel', country='Thailand')


@pytest.fixture
def contact(company):
    return Contact.objects.create(company=company, name='Kim Example', email='kim@example.test')


@pytest.fixture
def user():
    return get_user_model().objects.create_user(username='sender', password='test-only-password', role='Admin',
                                                email='sender@example.test')


@pytest.fixture(params=['note', 'log', 'everything'])
def broken_bookkeeping(request, monkeypatch):
    """What can go wrong after the mail left: the note, the log's own save, or the whole database."""
    def fail(*args, **kwargs):
        raise DatabaseError('database went away')

    if request.param == 'note':
        monkeypatch.setattr(Note.objects, 'create', fail)
    else:
        monkeypatch.setattr(EmailLog, 'mark_as_sent', fail)
        if request.param == 'everything':
            real = EmailLog.save

            def save(self, *args, **kwargs):
                return real(self, *args, **kwargs) if self._state.adding else fail()

            monkeypatch.setattr(EmailLog, 'save', save)
            monkeypatch.setattr(EmailService, '_note_incomplete_record', fail)
    return request.param


def send(company, contact, **kwargs):
    return EmailService().send_email(to_email=contact.email, subject=kwargs.pop('subject', 'Hello'),
                                     body_html='<p>Hello</p>', body_text='Hello', company=company, contact=contact,
                                     **kwargs)


# ------------------------------------------------------------------ send_email itself

@pytest.mark.parametrize('length', [10, 188, 195, 200])
def test_a_long_subject_is_sent_recorded_and_noted(company, contact, length):
    subject = 'S' * length
    assert send(company, contact, subject=subject)[0] is True
    log = EmailLog.objects.get()
    assert (log.status, log.subject, log.error_message) == ('sent', subject, '')
    title = Note.objects.get(company=company).title
    assert title.startswith('Email sent: S') and len(title) <= 200
    assert title == f'Email sent: {subject}' or title.endswith('…')


def test_a_failed_bookkeeping_is_still_a_success_and_is_reported(company, contact, broken_bookkeeping, caplog):
    with caplog.at_level(logging.ERROR):
        assert send(company, contact)[0] is True
    assert len(mail.outbox) == 1
    assert 'was sent, but recording it failed' in caplog.text
    log = EmailLog.objects.get()
    if broken_bookkeeping == 'everything':
        assert log.status == 'pending'  # nothing could be written; never 'failed'
    else:
        assert log.status == 'sent' and log.sent_at and log.message_id
        assert 'The email was sent' in log.error_message


def test_failed_attachment_links_do_not_make_it_a_failure(company, contact, caplog):
    class Unlinkable:
        name = 'terms.pdf'
        file = mock.Mock(path='/nowhere/terms.pdf')

    with caplog.at_level(logging.ERROR):
        assert send(company, contact, attachments=[Unlinkable()])[0] is True
    assert EmailLog.objects.get().status == 'sent'
    assert Note.objects.filter(company=company).count() == 1
    assert DocumentAttachment.objects.count() == 0


def test_a_mail_the_server_refused_is_still_a_failure(company, contact):
    with mock.patch('django.core.mail.message.EmailMessage.send', side_effect=OSError('no connection')):
        assert send(company, contact)[0] is False
    assert EmailLog.objects.get().status == 'failed'
    assert not Note.objects.exists()


# ------------------------------------------------------------------ the callers

def test_a_sequence_step_with_a_long_subject_goes_out_once():
    enrollment = make_enrollment()
    EmailTemplate.objects.update(subject='S' * 195)
    for _ in range(3):
        EmailService().execute_sequence_step(step(enrollment, 1).pk)
    assert len(mail.outbox) == 1
    assert step(enrollment, 1).status == 'sent'


def test_a_sequence_step_is_not_sent_again_after_failed_bookkeeping(broken_bookkeeping):
    enrollment = make_enrollment()
    for _ in range(3):
        EmailService().execute_sequence_step(step(enrollment, 1).pk)
    assert len(mail.outbox) == 1
    assert step(enrollment, 1).status == 'sent'


def test_a_template_email_reports_success(company, contact, broken_bookkeeping):
    EmailTemplate.objects.filter(template_type='renewal_30_days').delete()
    EmailTemplate.objects.create(name='Renewal', template_type='renewal_30_days', subject='Hello', body_text='Hello',
                                 body_html='<p>Hello</p>')
    assert EmailService().send_template_email('renewal_30_days', contact, {})[0] is True
    assert len(mail.outbox) == 1


def test_a_win_back_draft_does_not_come_back_for_review(company, contact, user, broken_bookkeeping):
    candidate = WinBackCandidate.objects.create(company=company, contact=contact, status='pending_review',
                                                product='beatbreeze', draft_subject='We miss you', churned_on=timezone.localdate(),
                                                draft_body_html='<p>Hello</p>')
    winback_service.approve_and_send(candidate, user)
    candidate.refresh_from_db()
    assert candidate.status == 'sent' and candidate.sent_at
    with pytest.raises(winback_service.WinBackError):
        winback_service.approve_and_send(candidate, user)
    assert len(mail.outbox) == 1


@pytest.fixture
def prospect(company, contact):
    deal = Opportunity.objects.create(company=company, name='Deal', stage='Contacted')
    sequence = ProspectSequence.objects.create(name='Prospect sequence')
    first = ProspectSequenceStep.objects.create(sequence=sequence, step_number=1, action_type='email',
                                                email_subject_template='Hello', email_body_template='<p>Hello</p>')
    enrollment = ProspectEnrollment.objects.create(sequence=sequence, opportunity=deal, contact=contact)
    ProspectStepExecution.objects.filter(enrollment=enrollment).delete()
    return ProspectStepExecution.objects.create(enrollment=enrollment, step=first, scheduled_for=timezone.now())


@pytest.mark.parametrize('action', ['approve', 'edit_and_approve'])
def test_an_approved_ai_draft_reports_success(prospect, user, broken_bookkeeping, action):
    ProspectStepExecution.objects.filter(pk=prospect.pk).update(status='pending_approval')  # as a drafted step is
    draft = AIEmailDraft.objects.create(execution=prospect, subject='Hello', body_html='<p>Hi</p>',
                                        expires_at=timezone.now() + timedelta(days=1))
    client = APIClient()
    client.force_authenticate(user)
    response = client.post(f'/api/v1/ai-email-drafts/{draft.pk}/{action}/',
                           {'subject': 'Hello', 'body_html': '<p>Hi</p>'}, format='json')
    assert response.status_code == 200, response.content
    prospect.refresh_from_db()
    assert prospect.status == 'sent'
    assert len(mail.outbox) == 1


def test_a_prospect_template_step_reports_success(prospect, broken_bookkeeping):
    from crm_app.management.commands.process_prospect_sequences import Command
    Command()._send_template_email(prospect, prospect.enrollment.contact, prospect.enrollment.opportunity,
                                   prospect.step, timezone.now())
    prospect.refresh_from_db()
    assert prospect.status == 'sent'
    assert len(mail.outbox) == 1

"""A contact set inactive gets no email from a sequence it is already in.

Invented data only. No email leaves: the sender is replaced and must not be called for a contact who left.
"""
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from crm_app.management.commands.process_prospect_sequences import Command
from crm_app.models import (
    AIEmailDraft, Company, Contact, EmailSequence, EmailTemplate, Opportunity, ProspectEnrollment, ProspectSequence,
    ProspectSequenceStep, ProspectStepExecution, SequenceEnrollment, SequenceStep, SequenceStepExecution,
)
from crm_app.services.email_service import EmailService

pytestmark = pytest.mark.django_db


@pytest.fixture
def company():
    return Company.objects.create(name='Example Harbour Hotel', legal_entity_name='Example Harbour Co., Ltd.',
                                  country='Thailand', billing_entity='BMAsia Limited')


def person(company, name, **fields):
    return Contact.objects.create(company=company, name=name, email=f'{name.split()[0].lower()}@example.test', **fields)


# ------------------------------------------------------------------ contacts already in a sequence

LEFT = [({'is_active': False}, 'inactive'), ({'unsubscribed': True}, 'unsubscribed'),
        ({'receives_notifications': False}, 'email switched off')]


@pytest.fixture
def owner():
    return get_user_model().objects.create_user(username='seq-owner', password='test-only-password', role='Admin')


@pytest.mark.parametrize('fields, reason', LEFT)
@pytest.mark.parametrize('runner', ['loop', 'send_now'])
def test_an_email_sequence_stops_for_a_contact_who_left(company, owner, fields, reason, runner):
    contact = person(company, 'Kim Enrolled')
    template = EmailTemplate.objects.create(name='Step', template_type='payment_reminder', subject='Hello',
                                            body_text='Hello', body_html='<p>Hello</p>')
    sequence = EmailSequence.objects.create(name='Sequence', created_by=owner, sequence_type='manual')
    step = SequenceStep.objects.create(sequence=sequence, step_number=1, name='Step 1', email_template=template)
    enrollment = SequenceEnrollment.objects.create(sequence=sequence, contact=contact, company=company)
    execution = SequenceStepExecution.objects.create(enrollment=enrollment, step=step,
                                                     scheduled_for=timezone.now() - timedelta(minutes=1))
    Contact.objects.filter(pk=contact.pk).update(**fields)
    service = EmailService()
    with mock.patch.object(EmailService, 'send_email') as send, \
            mock.patch.object(EmailService, 'is_business_hours', return_value=True):
        if runner == 'loop':
            assert service.process_sequence_steps() == {'sent': 0, 'failed': 0, 'skipped': 1}
        else:
            assert service.execute_sequence_step(execution.id) is False
    send.assert_not_called()
    execution.refresh_from_db()
    enrollment.refresh_from_db()
    assert execution.status == 'skipped'
    assert enrollment.status == ('paused' if reason == 'inactive' else 'unsubscribed')
    if runner == 'send_now':
        assert execution.error_message == f'Not sent: contact {reason}'


@pytest.mark.parametrize('fields, reason', LEFT)
@pytest.mark.parametrize('action', ['email', 'ai_email'])
def test_a_prospect_email_step_is_skipped_for_a_contact_who_left(company, fields, reason, action):
    contact = person(company, 'Kim Enrolled')
    deal = Opportunity.objects.create(company=company, name='Deal', stage='Contacted')
    sequence = ProspectSequence.objects.create(name='Prospect sequence')
    step = ProspectSequenceStep.objects.create(sequence=sequence, step_number=1, action_type=action,
                                               email_subject_template='Hello', email_body_template='<p>Hello</p>')
    call = ProspectSequenceStep.objects.create(sequence=sequence, step_number=2, action_type='task')
    enrollment = ProspectEnrollment.objects.create(sequence=sequence, opportunity=deal, contact=contact)
    ProspectStepExecution.objects.filter(enrollment=enrollment).delete()
    execution = ProspectStepExecution.objects.create(enrollment=enrollment, step=step, scheduled_for=timezone.now())
    Contact.objects.filter(pk=contact.pk).update(**fields)
    execution = ProspectStepExecution.objects.get(pk=execution.pk)
    ai = mock.Mock(is_available=True)
    with mock.patch('crm_app.management.commands.process_prospect_sequences.email_service.send_email') as send:
        Command()._process_execution(execution, ai, timezone.now())
    send.assert_not_called()
    ai.generate_prospect_email.assert_not_called()
    execution.refresh_from_db()
    assert (execution.status, execution.error_message) == ('skipped', f'Not sent: contact {reason}')
    # The salesperson's own steps go on.
    assert list(enrollment.executions.filter(status='pending').values_list('step', flat=True)) == [call.pk]


@pytest.fixture
def prospect(company):
    """A prospect sequence: email, stage change, call; the contact is enrolled and nothing has run."""
    contact = person(company, 'Kim Enrolled')
    deal = Opportunity.objects.create(company=company, name='Deal', stage='Contacted')
    sequence = ProspectSequence.objects.create(name='Prospect sequence')
    steps = [ProspectSequenceStep.objects.create(sequence=sequence, step_number=number, **fields) for number, fields in
             enumerate([{'action_type': 'email', 'email_subject_template': 'Hello', 'email_body_template': '<p>Hi</p>'},
                        {'action_type': 'stage_update', 'stage_to_set': 'Quotation Sent'},
                        {'action_type': 'task'}], start=1)]
    enrollment = ProspectEnrollment.objects.create(sequence=sequence, opportunity=deal, contact=contact)
    ProspectStepExecution.objects.filter(enrollment=enrollment).delete()
    ProspectStepExecution.objects.create(enrollment=enrollment, step=steps[0], scheduled_for=timezone.now())
    return SimpleNamespace(contact=contact, deal=deal, steps=steps, enrollment=enrollment)


def run_next(prospect):
    execution = ProspectStepExecution.objects.get(enrollment=prospect.enrollment, status='pending')
    with mock.patch('crm_app.management.commands.process_prospect_sequences.email_service.send_email',
                    return_value=(True, 'sent')) as send:
        Command()._process_execution(execution, mock.Mock(is_available=True), timezone.now())
    execution.refresh_from_db()
    return execution, send


@pytest.mark.parametrize('comes_back', [False, True])
def test_a_skipped_prospect_email_does_not_move_the_deal_later(prospect, comes_back):
    Contact.objects.filter(pk=prospect.contact.pk).update(is_active=False)
    execution, send = run_next(prospect)
    assert execution.status == 'skipped' and not send.called
    Contact.objects.filter(pk=prospect.contact.pk).update(is_active=comes_back)
    execution, _ = run_next(prospect)
    assert (execution.step, execution.status) == (prospect.steps[1], 'skipped')
    assert execution.error_message == 'Deal not moved: an earlier email of this sequence was not sent'
    prospect.deal.refresh_from_db()
    assert prospect.deal.stage == 'Contacted'
    pending = ProspectStepExecution.objects.get(enrollment=prospect.enrollment, status='pending')
    assert pending.step == prospect.steps[2]


def test_a_sent_prospect_email_still_moves_the_deal(prospect):
    _, send = run_next(prospect)
    assert send.called
    execution, _ = run_next(prospect)
    prospect.deal.refresh_from_db()
    assert (execution.status, prospect.deal.stage) == ('sent', 'Quotation Sent')


# ------------------------------------------------------------------ approving an AI draft

@pytest.fixture
def client(owner):
    client = APIClient()
    client.force_authenticate(owner)
    return client


@pytest.mark.parametrize('fields, reason', LEFT)
@pytest.mark.parametrize('action', ['approve', 'edit_and_approve'])
def test_a_draft_for_a_contact_who_left_is_refused_and_stays_pending(prospect, client, action, fields, reason):
    execution = ProspectStepExecution.objects.get(enrollment=prospect.enrollment)
    ProspectStepExecution.objects.filter(pk=execution.pk).update(status='pending_approval')  # as a drafted step is
    draft = AIEmailDraft.objects.create(execution=execution, subject='Hello', body_html='<p>Hi</p>',
                                        expires_at=timezone.now() + timedelta(hours=24))
    url = f'/api/v1/ai-email-drafts/{draft.pk}/{action}/'
    Contact.objects.filter(pk=prospect.contact.pk).update(**fields)
    with mock.patch.object(EmailService, 'send_email', return_value=(True, 'sent')) as send:
        response = client.post(url, {'subject': 'New', 'body_html': '<p>New</p>'}, format='json')
        assert response.status_code == 409, response.content
        assert response.json() == {'code': 'contact_unavailable', 'error': f'Not sent: contact {reason}'}
        send.assert_not_called()
        draft.refresh_from_db()
        execution.refresh_from_db()
        assert (draft.status, draft.edited_subject, execution.status) == ('pending_review', '', 'pending_approval')
        Contact.objects.filter(pk=prospect.contact.pk).update(is_active=True, unsubscribed=False,
                                                              receives_notifications=True)
        assert client.post(url, {'subject': 'New', 'body_html': '<p>New</p>'}, format='json').status_code == 200
        send.assert_called_once()


# ------------------------------------------------------------------ "send now" after a pause

@pytest.mark.parametrize('resumed', [True, False])
def test_send_now_after_a_pause_never_fails_with_a_server_error(company, owner, client, resumed):
    contact = person(company, 'Kim Enrolled', is_active=False)
    template = EmailTemplate.objects.create(name='Step', template_type='payment_reminder', subject='Hello',
                                            body_text='Hello', body_html='<p>Hello</p>')
    sequence = EmailSequence.objects.create(name='Sequence', created_by=owner, sequence_type='manual')
    SequenceStep.objects.create(sequence=sequence, step_number=1, name='Step 1', email_template=template)
    enrollment = SequenceEnrollment.objects.create(sequence=sequence, contact=contact, company=company)
    execution = EmailService().schedule_step_execution(enrollment, 1)
    assert EmailService().execute_sequence_step(execution.id) is False
    enrollment.refresh_from_db()
    assert enrollment.status == 'paused'
    Contact.objects.filter(pk=contact.pk).update(is_active=True)
    if resumed:
        SequenceEnrollment.objects.filter(pk=enrollment.pk).update(status='active')
    with mock.patch.object(EmailService, 'send_email', return_value=(True, 'sent')) as send:
        response = client.post(f'/api/v1/sequence-enrollments/{enrollment.pk}/trigger_send/')
        assert response.status_code == (200 if resumed else 400), response.content
        # Still paused: the step skipped by the pause is not sent. (Only skipped steps; one still planned would be.)
        assert send.call_count == (1 if resumed else 0)
        assert SequenceStepExecution.objects.filter(enrollment=enrollment).count() == 1
        # The step is sent now: asking again finds nothing to do.
        assert client.post(f'/api/v1/sequence-enrollments/{enrollment.pk}/trigger_send/').status_code == 400
        assert send.call_count == (1 if resumed else 0)


def test_send_now_for_a_contact_still_inactive_gives_the_reason(company, owner, client):
    contact = person(company, 'Kim Enrolled', is_active=False)
    template = EmailTemplate.objects.create(name='Step', template_type='payment_reminder', subject='Hello',
                                            body_text='Hello', body_html='<p>Hello</p>')
    sequence = EmailSequence.objects.create(name='Sequence', created_by=owner, sequence_type='manual')
    SequenceStep.objects.create(sequence=sequence, step_number=1, name='Step 1', email_template=template)
    enrollment = SequenceEnrollment.objects.create(sequence=sequence, contact=contact, company=company)
    EmailService().schedule_step_execution(enrollment, 1)
    with mock.patch.object(EmailService, 'send_email') as send:
        response = client.post(f'/api/v1/sequence-enrollments/{enrollment.pk}/trigger_send/')
    assert (response.status_code, response.json()) == (
        409, {'success': False, 'code': 'contact_unavailable', 'error': 'Not sent: contact inactive'})
    send.assert_not_called()

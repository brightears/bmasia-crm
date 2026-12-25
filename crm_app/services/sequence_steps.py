"""Sequence steps the job does not send on its own, but lists for a person.

Interrupted: a step is claimed (status 'pending') before its email goes out. When the process
dies in between, or the connection is lost before the mail server confirms the email, nobody can
know from the step alone whether it left, so it is never sent again on its own: an Admin settles
it after checking the email log.

Overdue: planned more than a week ago. After a long stop the job would otherwise send everything
that has piled up in one run. A person sends it with "send now" or pauses the enrolment.
"""
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from crm_app.models import AuditLog, EmailLog, ProspectStepExecution, SequenceEnrollment, SequenceStepExecution

# Sending one email takes seconds. The claim is the last save of a pending step, so its
# updated_at is the moment the sending started.
INTERRUPTED_AFTER = timedelta(minutes=30)
OVERDUE_AFTER = timedelta(days=7)
MAY_HAVE_BEEN_SENT = ('Sending was started and the mail server did not confirm this email, so it may have been sent. '
                      'It is not sent again on its own; check the sent mail of the sender.')
LEFT = ('sent', 'opened', 'clicked', 'bounced')  # email log statuses of an email that went out


class ReleaseRefused(Exception):
    """The step cannot be released; ``code`` and the message are for the person asking."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def interrupted_steps(queryset=None):
    queryset = SequenceStepExecution.objects.all() if queryset is None else queryset
    return queryset.filter(status='pending').filter(
        Q(updated_at__lt=timezone.now() - INTERRUPTED_AFTER) | Q(error_message=MAY_HAVE_BEEN_SENT),
    ).order_by('updated_at')


def due_steps(model=SequenceStepExecution, status='scheduled'):
    """The steps the job may send: due, and planned at most a week ago."""
    now = timezone.now()
    return model.objects.filter(status=status, scheduled_for__lte=now, scheduled_for__gte=now - OVERDUE_AFTER)


def overdue_steps(queryset=None):
    """Steps of active enrolments that wait for a person because they were planned more than a week ago."""
    from crm_app.cara_ownership import legacy_quarterly_enabled
    queryset = SequenceStepExecution.objects.all() if queryset is None else queryset
    queryset = queryset.filter(status='scheduled', scheduled_for__lt=timezone.now() - OVERDUE_AFTER,
                               enrollment__status='active')
    if not legacy_quarterly_enabled():  # held for Cara: nobody sends these here
        queryset = queryset.exclude(enrollment__sequence__sequence_type='auto_quarterly')
    return queryset.order_by('scheduled_for')


def email_logs_of(execution):
    """The sequence emails logged for the contact since the step was claimed, except those of other steps.

    Not only those of the step's template: that may have been changed since.
    """
    contact_id = execution.enrollment.contact_id
    others = SequenceStepExecution.objects.filter(email_log__contact_id=contact_id).exclude(pk=execution.pk)
    prospects = ProspectStepExecution.objects.filter(email_log__contact_id=contact_id)
    return EmailLog.objects.filter(
        contact_id=contact_id, email_type='sequence', created_at__gte=execution.updated_at,
    ).exclude(pk__in=others.values('email_log_id')).exclude(
        pk__in=prospects.values('email_log_id')).order_by('-created_at')


def resume_steps(enrollment):
    """Bring back the step that was due while the enrolment was stopped. Sends nothing itself.

    Returns what a person has to do before the next email goes out, or '' when nothing. Needs the
    enrolment locked and active.
    """
    from crm_app.services.email_service import email_service
    from crm_app.services.recipients import automated_stop_reason

    email_service.schedule_missing_step(enrollment.pk)
    enrollment.refresh_from_db()
    if enrollment.status == 'completed':
        return 'All emails of this sequence were sent, so the enrolment is completed.'

    executions = SequenceStepExecution.objects.filter(enrollment=enrollment).select_related('step')
    last_sent = executions.filter(status='sent').order_by('-step__step_number').first()
    number = last_sent.step.step_number + 1 if last_sent else 1
    execution = executions.filter(step__step_number=number).first()
    if execution is None or execution.status == 'skipped':
        execution = email_service.schedule_step_execution(enrollment, number)
        if execution is None:
            return f'The sequence has no active step {number}, so nothing is planned.'
    if execution.status == 'pending':
        return (f'Sending step {number} was interrupted. An Admin has to settle it on the Email Automations page '
                f'before the sequence goes on.')
    if execution.status == 'failed':
        return (f'Step {number} could not be sent and is not tried again, so the sequence stays stopped. '
                f'Reason: {execution.error_message or "unknown"}')
    stopped = automated_stop_reason(enrollment.contact)
    if stopped:
        return f'The contact is {stopped}, so nothing is sent until that is changed.'
    if execution.scheduled_for < timezone.now() - OVERDUE_AFTER:
        return (f'Step {number} was planned for {timezone.localtime(execution.scheduled_for):%d %b %Y}, more than a week '
                f'ago, so it is not sent on its own. Send it from the Email Automations page.')
    return ''


def release_step(execution_id, email_left, user):
    """Settle an interrupted step: count it as sent, or put it back to be sent. Sends nothing itself."""
    from crm_app.services.email_service import email_service

    enrollment_id = SequenceStepExecution.objects.values_list('enrollment_id', flat=True).get(pk=execution_id)
    with transaction.atomic():
        SequenceEnrollment.objects.select_for_update().get(pk=enrollment_id)
        execution = SequenceStepExecution.objects.select_for_update().get(pk=execution_id)
        if not interrupted_steps(SequenceStepExecution.objects.filter(pk=execution_id)).exists():
            raise ReleaseRefused('not_interrupted', 'This step is not waiting for a release. It was settled already, '
                                                    'or its email is being sent right now.')
        log = email_logs_of(execution).filter(status__in=LEFT).first()
        if log and not email_left:
            raise ReleaseRefused('email_was_sent', 'The email log says this email was sent. '
                                                   'Release the step as sent instead.')
        if email_left:
            log = log or email_logs_of(execution).first()
            execution.status = 'sent'
            execution.sent_at = (log and log.sent_at) or execution.updated_at
            execution.email_log = log
        else:
            execution.status = 'scheduled'
        execution.error_message = ''
        execution.save()
        AuditLog.objects.create(
            user=user, action='UPDATE', model_name='SequenceStepExecution', record_id=str(execution.pk),
            changes={'status': ['pending', execution.status]},
            additional_data={'reason': 'interrupted step released', 'email_left': email_left},
        )
    if email_left:
        email_service.schedule_missing_step(enrollment_id)
    return execution

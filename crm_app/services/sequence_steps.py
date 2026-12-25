"""Sequence steps interrupted while their email was being sent.

A step is claimed (status 'pending') before its email goes out. When the process dies in
between, nobody can know from the step alone whether the email left, so it is never sent
again on its own: it is reported, and an Admin settles it after checking the email log.
"""
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from crm_app.models import AuditLog, EmailLog, SequenceEnrollment, SequenceStepExecution

# Sending one email takes seconds. The claim is the last save of a pending step, so its
# updated_at is the moment the sending started.
INTERRUPTED_AFTER = timedelta(minutes=30)
LEFT = ('sent', 'opened', 'clicked', 'bounced')  # email log statuses of an email that went out


class ReleaseRefused(Exception):
    """The step cannot be released; ``code`` and the message are for the person asking."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def interrupted_steps(queryset=None):
    queryset = SequenceStepExecution.objects.all() if queryset is None else queryset
    return queryset.filter(status='pending', updated_at__lt=timezone.now() - INTERRUPTED_AFTER).order_by('updated_at')


def email_logs_of(execution):
    """The email logs written since the step was claimed, for its contact and template."""
    return EmailLog.objects.filter(
        contact_id=execution.enrollment.contact_id, email_type='sequence',
        template_used_id=execution.step.email_template_id, created_at__gte=execution.updated_at,
    ).order_by('-created_at')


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

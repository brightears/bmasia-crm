"""What the mail reader remembers. No text, subject, address or name from a mail is kept here.

``MailReadState`` says for each captured message whether it has been dealt with. It goes when
the message is purged. ``MailReadRun`` is the log of runs: counts, codes, tokens and cost.
"""
import uuid

from django.db import models


class MailReadRun(models.Model):
    """One run of ``read_captured_mail``. The daily limits are counted from these rows."""

    OUTCOME_CHOICES = [
        ('running', 'Running'),
        ('ok', 'Finished'),
        ('stopped', 'Stopped early'),
        ('interrupted', 'Interrupted'),
        ('error', 'Stopped by an error in the code'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    started_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    lock = models.CharField(max_length=10, null=True, blank=True, unique=True,
                            help_text='Set while the run is going, so that there is only one at a time')
    outcome = models.CharField(max_length=12, choices=OUTCOME_CHOICES, default='running')
    reason = models.CharField(max_length=40, blank=True, default='', help_text='Code: why it stopped')
    model = models.CharField(max_length=100, blank=True, default='')
    prompt_version = models.CharField(max_length=40, blank=True, default='')

    calls = models.PositiveIntegerField(default=0, help_text='Messages sent to the model')
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    cost_usd = models.DecimalField(max_digits=12, decimal_places=6, default=0,
                                   help_text='From the price list in the code; the highest possible cost '
                                             'where the real one is not known')

    messages_done = models.PositiveIntegerField(default=0)
    messages_skipped = models.PositiveIntegerField(default=0)
    messages_for_person = models.PositiveIntegerField(default=0)
    messages_failed = models.PositiveIntegerField(default=0)
    changes_applied = models.PositiveIntegerField(default=0)
    changes_waiting = models.PositiveIntegerField(default=0)
    changes_refused = models.PositiveIntegerField(default=0)
    cases_opened = models.PositiveIntegerField(default=0)
    cases_updated = models.PositiveIntegerField(default=0)
    findings_dropped = models.PositiveIntegerField(default=0)
    codes = models.JSONField(default=dict, blank=True, help_text='How often each reason code came up')

    class Meta:
        ordering = ['-started_at']
        indexes = [models.Index(fields=['updated_at'], name='m2c_run_updated')]
        verbose_name = 'mail reading run'

    def __str__(self):
        return f'{self.started_at:%Y-%m-%d %H:%M} ({self.outcome})'


class MailReadState(models.Model):
    """Where the reader stands with one captured message."""

    STATUS_CHOICES = [
        ('done', 'Read'),
        ('retry', 'Failed; will be tried again'),
        ('gave_up', 'Failed too often'),
        ('for_person', 'Needs a person'),
        ('too_old', 'Not read in time'),
        ('skipped', 'Never read'),
    ]

    # No constraint in the database: a purge that runs at the same moment must never fail because of
    # this row. The worst that can stay behind is a row with the ID of a message that is gone.
    message = models.OneToOneField('mail_capture.MailMessage', on_delete=models.CASCADE, primary_key=True,
                                   db_constraint=False, related_name='mail_read_state')
    status = models.CharField(max_length=12, choices=STATUS_CHOICES)
    reason = models.CharField(max_length=40, blank=True, default='', help_text='Code: why')
    attempts = models.PositiveSmallIntegerField(default=0)
    checked_at = models.DateTimeField()
    run = models.ForeignKey(MailReadRun, on_delete=models.SET_NULL, null=True, blank=True, related_name='states')
    reported_at = models.DateTimeField(null=True, blank=True, help_text='When it was listed in a daily summary case')
    reported_weight = models.PositiveSmallIntegerField(
        default=0, help_text='How important it was when it was last listed; it is listed again only when that grows')
    # No foreign key: only counted and compared. Also set for a known sender whose address is not proven.
    unknown_sender_at = models.UUIDField(
        null=True, blank=True, help_text='The company at which a sender the CRM does not know caused a case with this message')

    class Meta:
        ordering = ['-checked_at']
        indexes = [models.Index(fields=['status', 'checked_at'], name='m2c_state_status')]
        verbose_name = 'mail reading state'

    def __str__(self):
        return f'message {self.message_id} ({self.status})'

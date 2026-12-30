"""Routing rules, and what a ticket needs to be a case: owner, reason, evidence, delivery.

The case itself is an ordinary support ticket (crm_app.Ticket): number, status, priority,
company, conversation and pages are the ticket's. RoutedCase adds the rest, one-to-one.
"""
import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from case_routing.policy import TOPIC_CHOICES, UNCLEAR
from crm_app.models import User as CrmUser

SOURCE_CHOICES = [
    ('gmail', 'Email'), ('google_chat', 'Google Chat'), ('calendar', 'Calendar'), ('phone', 'Phone call'),
    ('sheet', 'Google Sheet'), ('drive', 'Google Drive'), ('soundtrack', 'Soundtrack'),
    ('beat_breeze', 'Beat Breeze'), ('agent', 'Agent conversation'), ('crm', 'CRM record'),
    ('other', 'Other'),
]


class CaseRoutingRule(models.Model):
    """Who gets a case. A rule for a company beats a rule for a topic."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100)
    topic = models.CharField(max_length=20, choices=TOPIC_CHOICES, blank=True, default='',
                             help_text='Empty means every topic (company rules only)')
    # PROTECT: a company with a rule is not deleted, so its cases never slip back to the topic rules
    # unnoticed. A merge of two companies has to move the rules to the company that stays (or switch
    # one off where both have a rule for the same topic) before it deletes the other one, move the
    # tickets, and then call case_routing.services.rekey_moved_cases(company_that_stays).
    company = models.ForeignKey('crm_app.Company', on_delete=models.PROTECT, null=True, blank=True,
                                related_name='case_routing_rules',
                                help_text='Also covers the companies below it in the group')
    agent = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='+', help_text='Agent account that works on the case')
    person = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='+', help_text='Person who gets the case, or stands behind the agent')
    team = models.CharField(max_length=20, choices=CrmUser.TEAM_CHOICES, blank=True, default='')
    tell_person = models.BooleanField(
        default=True, help_text='Email the person when a case is opened. If off and there is an agent, '
                                'the person hears only when the case is urgent or stays unanswered.')
    is_active = models.BooleanField(default=True)
    note = models.CharField(max_length=500, blank=True, default='')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(fields=['company', 'topic'], name='case_rule_unique_company_topic',
                                    condition=Q(is_active=True, company__isnull=False)),
            models.UniqueConstraint(fields=['topic'], name='case_rule_unique_topic',
                                    condition=Q(is_active=True, company__isnull=True)),
            models.CheckConstraint(condition=Q(company__isnull=False) | ~Q(topic=''),
                                   name='case_rule_company_or_topic'),
        ]

    def __str__(self):
        return self.name

    @property
    def is_fallback(self):
        """The rule for unclear cases also takes every case no other rule can place."""
        return self.topic == UNCLEAR and self.company_id is None


class CaseQuietDay(models.Model):
    """A holiday: only urgent emails go out. Saturdays and Sundays are always quiet."""
    date = models.DateField(unique=True)
    name = models.CharField(max_length=100, blank=True, default='')

    class Meta:
        ordering = ['date']

    def __str__(self):
        return f'{self.date} {self.name}'.strip()


class RoutedCase(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    ticket = models.OneToOneField('crm_app.Ticket', on_delete=models.CASCADE, related_name='routed_case')
    topic = models.CharField(max_length=20, choices=TOPIC_CHOICES)
    matter_key = models.CharField(max_length=220)
    # The company the keys and the owner were worked out for. Differs from the ticket's company
    # when the ticket was moved past Ticket.save(). No foreign key: only compared.
    company_ref = models.UUIDField()
    # Hash of company and matter while the case is open, empty once it is closed: the
    # database allows one open case per matter.
    open_key = models.CharField(max_length=64, unique=True, null=True, blank=True)
    rule = models.ForeignKey(CaseRoutingRule, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    agent = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='+')
    person = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='+')
    tell_person = models.BooleanField(default=True)
    reason = models.CharField(max_length=300, help_text='Why the case went to its holder, in plain words')
    assigned_by_person = models.BooleanField(default=False)
    assignment_no = models.PositiveIntegerField(default=1, help_text='Goes up when the case changes hands')
    assigned_at = models.DateTimeField()
    status_when_assigned = models.CharField(max_length=20, default='assigned')
    news_no = models.PositiveIntegerField(default=0, help_text='Goes up with new information the holder must hear of')
    news_at = models.DateTimeField(null=True, blank=True)
    urgent_since = models.DateTimeField(
        null=True, blank=True, help_text='When its priority was raised to urgent; the person is always told of that')
    moved_while_closed = models.BooleanField(
        default=False, help_text='Its company changed after it was closed: the rules decide again if it is reopened')
    previous_case = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                      help_text='The earlier, closed case about the same matter')
    opened_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                  related_name='+')
    opened_by_username = models.CharField(max_length=150)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['agent', '-created_at'], name='case_agent_time'),
            models.Index(fields=['person', '-created_at'], name='case_person_time'),
        ]

    def __str__(self):
        return f'Case {self.ticket_id}'

    @property
    def holder_id(self):
        """The account the case waits for: the agent if there is one, otherwise the person."""
        return self.agent_id or self.person_id


class CaseEvidence(models.Model):
    """Where a finding came from. The text is copied from outside: data, never instructions."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    case = models.ForeignKey(RoutedCase, on_delete=models.CASCADE, related_name='evidence')
    topic = models.CharField(max_length=20, choices=TOPIC_CHOICES, help_text='The topic it was recorded under')
    source_system = models.CharField(max_length=20, choices=SOURCE_CHOICES)
    source_ref = models.CharField(max_length=500)
    source_url = models.CharField(max_length=500, blank=True, default='')
    quote = models.CharField(max_length=500, blank=True, default='')
    summary = models.TextField(blank=True, default='')
    occurred_at = models.DateTimeField(null=True, blank=True)
    # One source is used once per company, whatever happens to the case afterwards.
    source_key = models.CharField(max_length=64, unique=True)
    idempotency_key = models.CharField(max_length=200, unique=True)
    recorded_by_username = models.CharField(max_length=150)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']
        verbose_name_plural = 'case evidence'


class CaseNotification(models.Model):
    """One email line to a person: written before sending, so it can never go out twice."""
    KIND_CHOICES = [('assigned', 'Case assigned'), ('update', 'New information'), ('reminder', 'Reminder')]
    STATUS_CHOICES = [
        ('sending', 'Being sent'), ('sent', 'Sent'), ('failed', 'Not sent'),
        ('unconfirmed', 'Outcome unknown; not repeated'),
    ]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    case = models.ForeignKey(RoutedCase, on_delete=models.CASCADE, related_name='notifications')
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    assignment_no = models.PositiveIntegerField()
    news_no = models.PositiveIntegerField(default=0)
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                  related_name='+')
    address = models.CharField(max_length=254)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='sending')
    attempts = models.PositiveIntegerField(default=1)
    error = models.CharField(max_length=200, blank=True, default='')
    batch_id = models.UUIDField(help_text='The email this line was part of')
    created_at = models.DateTimeField(auto_now_add=True)
    attempted_at = models.DateTimeField()
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['created_at']
        constraints = [
            models.UniqueConstraint(fields=['case', 'kind', 'assignment_no', 'news_no'], name='case_notice_once'),
        ]
        indexes = [models.Index(fields=['recipient', '-attempted_at'], name='case_notice_recipient')]


class CaseNotificationRun(models.Model):
    """One row: which run is sending now, and how long to leave the mail server alone after an outage."""
    ROW = 1
    id = models.PositiveSmallIntegerField(primary_key=True, default=ROW)
    token = models.UUIDField(null=True, blank=True)
    until = models.DateTimeField(null=True, blank=True, help_text='The lock ends here even if the run died')
    mail_failures = models.PositiveIntegerField(default=0)
    mail_retry_at = models.DateTimeField(null=True, blank=True)


class UnfinishedPurge(models.Model):
    """A deleted message whose words may still stand in the evidence of a case (case_routing/purge.py).

    Stored in the transaction that deletes the message and deleted together with the clean-up, so what is here
    failed or was interrupted.
    It holds the message's reference and the class of the error, never any text.
    """
    source_ref = models.CharField(max_length=500, unique=True)
    attempts = models.PositiveIntegerField(default=0, help_text='Failed attempts. 0: being done now, or interrupted')
    last_error = models.CharField(max_length=100, blank=True, default='',
                                  help_text='Class name of the last error, never its message')
    created_at = models.DateTimeField(auto_now_add=True)
    last_tried_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['last_tried_at', 'id']

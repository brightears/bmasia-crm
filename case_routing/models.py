"""Routing rules, and what a ticket needs to be a case: owner, reason, evidence, delivery.

The case itself is an ordinary support ticket (crm_app.Ticket): number, status, priority,
company, conversation and pages are the ticket's. RoutedCase adds the rest, one-to-one.
"""
import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q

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
                                'the person hears only when the case stays unanswered.')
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
    matter_key = models.CharField(max_length=200)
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
    KIND_CHOICES = [('assigned', 'Case assigned'), ('reminder', 'Reminder')]
    STATUS_CHOICES = [
        ('sending', 'Being sent'), ('sent', 'Sent'), ('failed', 'Not sent'),
        ('unconfirmed', 'Outcome unknown; not repeated'),
    ]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    case = models.ForeignKey(RoutedCase, on_delete=models.CASCADE, related_name='notifications')
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    assignment_no = models.PositiveIntegerField()
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                  related_name='+')
    address = models.CharField(max_length=254)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='sending')
    attempts = models.PositiveIntegerField(default=1)
    error = models.CharField(max_length=200, blank=True, default='')
    batch_id = models.UUIDField(help_text='The email this line was part of')
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['created_at']
        constraints = [
            models.UniqueConstraint(fields=['case', 'kind', 'assignment_no'], name='case_notice_once'),
        ]
        indexes = [models.Index(fields=['recipient', '-sent_at'], name='case_notice_recipient')]

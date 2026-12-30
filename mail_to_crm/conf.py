"""Every setting of the mail reader, and the list of reasons why it may not run.

Read at call time, never cached. Everything is off or empty by default, and a value that is
missing or cannot be read stops the reader: there is no fallback for the model, the key, the
place where the mail is processed or any limit.
"""
from __future__ import annotations

import os
import re
import uuid
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib.auth import get_user_model

from agent_inbox import policy as inbox_policy
from case_routing import policy as case_policy
from case_routing.models import CaseRoutingRule
from case_routing.routing import fallback_rule
from crm_app.agent_policy import principal_for_username
from crm_app.models import Company
from mail_capture import conf as capture_conf
from mail_capture.credentials import never_mailboxes
from mail_capture.models import MailMessage
from mail_to_crm.claude_model import PRICES, REGIONS

DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_MAX_AGE_DAYS = 14
DEFAULT_UNKNOWN_PER_SENDER = 3
DEFAULT_UNKNOWN_PER_COMPANY = 10


@dataclass(frozen=True)
class Limits:
    daily_messages: int
    daily_usd: Decimal
    per_run: int
    timeout: int


def _text(name) -> str:
    return str(getattr(settings, name, '') or '').strip()


def _whole(name, default=0) -> int:
    """The setting as a whole number above 0, or ``default``."""
    value = _text(name)
    return int(value) if value.isascii() and value.isdigit() and int(value) > 0 else default


def _money(name) -> Decimal:
    try:
        value = Decimal(_text(name))
    except InvalidOperation:
        return Decimal(0)
    return value if value.is_finite() and value > 0 else Decimal(0)


def enabled() -> bool:
    """MAIL_TO_CRM_ENABLED; anything but a real True is off."""
    return getattr(settings, 'MAIL_TO_CRM_ENABLED', False) is True


def all_changes_wait() -> bool:
    """MAIL_TO_CRM_ALL_CHANGES_WAIT: every change read in a mail waits for a click. Anything but a real False is on."""
    return getattr(settings, 'MAIL_TO_CRM_ALL_CHANGES_WAIT', True) is not False


def mailboxes() -> frozenset:
    """The mailboxes that may be read (MAIL_TO_CRM_MAILBOXES), without those on capture's never-list."""
    listed = {str(value).strip().lower() for value in getattr(settings, 'MAIL_TO_CRM_MAILBOXES', ()) or ()}
    return frozenset(listed - {''} - never_mailboxes())


def allowed_mail():
    """Stored messages in a mailbox that may be read, with or without text, of any age. Can hold a message twice."""
    return MailMessage.objects.filter(
        copies__mailbox__email__in=mailboxes(), copies__mailbox__enabled=True, copies__mailbox__body_mode='body')


def summary_company():
    """Our own company record, which carries the daily summary case, or None."""
    try:
        return Company.objects.filter(pk=uuid.UUID(_text('MAIL_TO_CRM_SUMMARY_COMPANY_ID'))).first()
    except ValueError:
        return None


def unknown_per_sender() -> int:
    """How many mails of one sender who is not both known and proven may cause a case in 24 hours."""
    return _whole('MAIL_TO_CRM_UNKNOWN_PER_SENDER', DEFAULT_UNKNOWN_PER_SENDER)


def unknown_per_company() -> int:
    """The same for all such senders at one company together."""
    return _whole('MAIL_TO_CRM_UNKNOWN_PER_COMPANY', DEFAULT_UNKNOWN_PER_COMPANY)


def model_name() -> str:
    return _text('MAIL_TO_CRM_MODEL')


def region() -> str:
    return _text('MAIL_TO_CRM_INFERENCE_GEO')


def limits() -> Limits:
    return Limits(_whole('MAIL_TO_CRM_DAILY_MESSAGES'), _money('MAIL_TO_CRM_DAILY_USD'),
                  _whole('MAIL_TO_CRM_PER_RUN'), _whole('MAIL_TO_CRM_TIMEOUT_SECONDS'))


def max_attempts() -> int:
    return _whole('MAIL_TO_CRM_MAX_ATTEMPTS', DEFAULT_MAX_ATTEMPTS)


def max_age_days() -> int:
    return _whole('MAIL_TO_CRM_MAX_AGE_DAYS', DEFAULT_MAX_AGE_DAYS)


def api_key() -> str:
    """The key itself, from the environment variable whose name is in MAIL_TO_CRM_API_KEY_ENV."""
    name = _text('MAIL_TO_CRM_API_KEY_ENV')
    return os.environ.get(name, '').strip() if re.fullmatch(r'[A-Z][A-Z0-9_]*', name) else ''


def reader_account():
    """The service account named in MAIL_TO_CRM_USERNAME, or None."""
    name = _text('MAIL_TO_CRM_USERNAME')
    return get_user_model().objects.filter(username__iexact=name).first() if name else None


def account_problems(user=None) -> list:
    """Why the service account may not be used. Asked again before every message is passed on.

    One account of its own both stores a message and submits the changes read in it. It has to be an
    agent by name, or submit_change refuses it, and that also keeps the text of the mail away from
    every other agent account: they cannot read or cite a message stored by another agent
    (``activity_not_usable``). That is wanted. An agent gets what it has to do as a case; people read
    everything. With one account for storing and another for submitting, the messages would have to be
    open to all agents, because the submitting one must be able to read what it cites.
    """
    if not _text('MAIL_TO_CRM_USERNAME'):
        return ['MAIL_TO_CRM_USERNAME is empty: no service account is named.']
    user = user or reader_account()
    if user is None:
        return ['The service account does not exist. A person creates it; the reader never does.']
    problems = []
    if not user.is_active:
        problems.append('The service account is not active.')
    if inbox_policy.holds_api_token(user):
        problems.append('The service account has an API token. It must have none.')
    if user.is_staff or user.is_superuser:
        problems.append('The service account is staff or superuser. It must be neither.')
    if user.has_usable_password():
        problems.append('The service account has a password, so somebody could sign in as it. It must have none.')
    if not inbox_policy.is_agent_by_name(user):
        problems.append('The service account is not in AGENT_INBOX_AGENT_USERNAMES. The same account stores the '
                        'messages and submits the changes, so it must be there.')
    if user.username.strip().casefold() not in inbox_policy.trusted_recorder_names():
        problems.append('The service account is not in AGENT_INBOX_TRUSTED_RECORDER_USERNAMES.')
    if principal_for_username(user.username) or CaseRoutingRule.objects.filter(agent_id=user.pk).exists():
        problems.append('The service account is a working agent. The reader needs an account of its own.')
    if CaseRoutingRule.objects.filter(person_id=user.pk).exists():
        problems.append('The service account is the person in a routing rule. The reader needs an account of its own.')
    return problems


def notices() -> list:
    """What somebody should know although the reader may run."""
    found, kept = [], capture_conf.body_retention_days()
    if kept and kept < max_age_days():
        found.append(f'The text of an email is deleted after {kept} days, but mail is read until it is {max_age_days()} '
                     'days old. What is not read in time is only named in the daily summary.')
    name = _text('MAIL_TO_CRM_USERNAME').casefold()
    listed = {str(value).strip().casefold() for value in getattr(settings, 'AGENT_AUTO_APPLY_USERNAMES', ()) or ()}
    if name and name not in listed:
        found.append('The service account is not in AGENT_AUTO_APPLY_USERNAMES, so every change it finds waits for a person.')
    return found


def problems() -> list:
    """Every reason why the reader may not run now, in plain English. Empty when it may."""
    found = []
    if not enabled():
        found.append('MAIL_TO_CRM_ENABLED is off.')
    capture = capture_conf.capture_state()
    if not capture.enabled:  # with capture off, new never-rules and private labels do not reach stored mail
        found.append(f'Mail capture is off or not set up: {capture.reason}.')
    if capture_conf.body_retention_problem():
        found.append(capture_conf.body_retention_problem())
    if not mailboxes():
        found.append('MAIL_TO_CRM_MAILBOXES names no mailbox that may be read.')
    if model_name() not in PRICES:
        found.append(f'MAIL_TO_CRM_MODEL must be one of: {", ".join(PRICES)}.')
    if region() not in REGIONS:
        found.append(f'MAIL_TO_CRM_INFERENCE_GEO must say where mail is processed: {" or ".join(REGIONS)}.')
    if not api_key():
        found.append('MAIL_TO_CRM_API_KEY_ENV does not name an environment variable that holds a key.')
    limit = limits()
    found += [f'{name} is missing or not a number above 0.' for name, value in (
        ('MAIL_TO_CRM_DAILY_MESSAGES', limit.daily_messages), ('MAIL_TO_CRM_DAILY_USD', limit.daily_usd),
        ('MAIL_TO_CRM_PER_RUN', limit.per_run), ('MAIL_TO_CRM_TIMEOUT_SECONDS', limit.timeout),
    ) if not value]
    found += account_problems()
    if not inbox_policy.own_phone_numbers_known():
        found.append('AGENT_INBOX_OWN_PHONE_NUMBERS is empty or holds no whole number. Without it a number from our own '
                     'signature could be taken for the customer\'s.')
    if not inbox_policy.activity_writes_enabled():
        found.append('AGENT_ACTIVITY_WRITES_ENABLED is off.')
    if not inbox_policy.proposals_enabled():
        found.append('CHANGE_PROPOSALS_ENABLED is off.')
    if not case_policy.routing_enabled():
        found.append('CASE_ROUTING_ENABLED is off.')
    elif fallback_rule() is None:
        found.append('Case routing has no active rule for unclear matters, so a case could be left without an owner.')
    if summary_company() is None:
        found.append('MAIL_TO_CRM_SUMMARY_COMPANY_ID does not name our own company in the CRM. The daily summary of the '
                     'mail nobody could place needs it.')
    return found

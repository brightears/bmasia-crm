"""Switch state and settings for mail capture, read at call time (never cached).

Every entry point asks ``capture_state()`` first. While capture is off it
returns a reason and the caller must stop before creating any Gmail client.
"""
import re
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.utils import timezone


DISABLED_FLAG = 'GOOGLE_CAPTURE_ENABLED is off'
DISABLED_NO_DOMAINS = 'CAPTURE_INTERNAL_DOMAINS is empty'
DISABLED_BAD_DOMAINS = 'CAPTURE_INTERNAL_DOMAINS holds a public suffix or a freemail domain'
DISABLED_NO_MAILBOX = 'no mailbox is enabled'
DISABLED_MAILBOX = 'this mailbox is not enabled'

DEFAULT_RUN_RETENTION_DAYS = 90
DEFAULT_ACCESS_LOG_RETENTION_DAYS = 365


@dataclass(frozen=True)
class CaptureState:
    enabled: bool
    reason: str = ''


def _clean_list(values):
    out = []
    for value in values or ():
        value = str(value).strip().lower().lstrip('@').rstrip('.')
        if value and value not in out:
            out.append(value)
    return tuple(out)


def internal_domains():
    """The company's own mail domains, lower-case, from settings."""
    return _clean_list(getattr(settings, 'CAPTURE_INTERNAL_DOMAINS', ()))


def internal_addresses():
    """Single internal sending addresses outside the internal domains."""
    return _clean_list(getattr(settings, 'CAPTURE_INTERNAL_ADDRESSES', ()))


def flag_enabled():
    return bool(getattr(settings, 'GOOGLE_CAPTURE_ENABLED', False))


def _days(name, default):
    try:
        value = int(getattr(settings, name, default))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def run_retention_days():
    return _days('CAPTURE_RUN_RETENTION_DAYS', DEFAULT_RUN_RETENTION_DAYS)


def access_log_retention_days():
    return _days('CAPTURE_ACCESS_LOG_RETENTION_DAYS', DEFAULT_ACCESS_LOG_RETENTION_DAYS)


MAX_BODY_RETENTION_DAYS = 3650
BODY_RETENTION_PROBLEM = (f'CAPTURE_BODY_RETENTION_DAYS is not a whole number from 0 to {MAX_BODY_RETENTION_DAYS}: '
                          'no email text is deleted by age.')


def _body_retention():
    """(days, problem). 0 days: keep the text."""
    value = getattr(settings, 'CAPTURE_BODY_RETENTION_DAYS', '')
    value = '' if value is None else str(value).strip()
    if not value:
        return 0, ''
    if not re.fullmatch(r'[0-9]{1,4}', value) or int(value) > MAX_BODY_RETENTION_DAYS:
        return 0, BODY_RETENTION_PROBLEM
    return int(value), ''


def body_retention_days():
    """How many days the text of a message is kept; 0 (also for a value that cannot be read): for good."""
    return _body_retention()[0]


def body_retention_problem():
    """Why the setting cannot be used, or ''."""
    return _body_retention()[1]


def body_cutoff(now=None):
    """The text of messages from before this time goes; None while text is kept."""
    days = body_retention_days()
    return (now or timezone.now()) - timedelta(days=days) if days else None


DEFAULT_ATTENTION_AFTER_ERRORS = 3


def attention_after_errors():
    """Failed runs in a row after which a mailbox needs a person."""
    return _days('CAPTURE_ATTENTION_AFTER_ERRORS', DEFAULT_ATTENTION_AFTER_ERRORS)


DEFAULT_TRANSIENT_ATTENTION_HOURS = 24


def transient_attention_hours():
    """Hours of nothing but temporary failures after which a mailbox needs a person."""
    return _days('CAPTURE_TRANSIENT_ATTENTION_HOURS', DEFAULT_TRANSIENT_ATTENTION_HOURS)


def domains_state():
    """Our own domains must be known, and none may be a public suffix or a
    freemail domain (that would make every customer there look internal)."""
    from .rules import internal_domain_problem
    domains = internal_domains()
    if not domains:
        return CaptureState(False, DISABLED_NO_DOMAINS)
    if any(internal_domain_problem(d) for d in domains):
        return CaptureState(False, DISABLED_BAD_DOMAINS)
    return CaptureState(True)


def capture_state():
    """Global switch: the flag must be on and our own domains must be sound."""
    if not flag_enabled():
        return CaptureState(False, DISABLED_FLAG)
    return domains_state()

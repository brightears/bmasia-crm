"""Switches, topics, limits and how an agent account is told from a person.

A case is a support ticket that was opened from a finding. Its topic decides who gets
it, through the rules an administrator keeps in the database (CaseRoutingRule). No
person, agent or address is named in code.
"""
from __future__ import annotations

from datetime import timedelta
from email.utils import parseaddr

from django.conf import settings

# ------------------------------------------------------------------ switches


def routing_enabled() -> bool:
    """CASE_ROUTING_ENABLED; anything but a real True is off."""
    return getattr(settings, 'CASE_ROUTING_ENABLED', False) is True


def notifications_enabled() -> bool:
    """CASE_NOTIFICATIONS_ENABLED; anything but a real True is off."""
    return getattr(settings, 'CASE_NOTIFICATIONS_ENABLED', False) is True


ROUTING_DISABLED_DETAIL = 'Case routing is switched off on this server (CASE_ROUTING_ENABLED).'

# ------------------------------------------------------------------ topics

UNCLEAR = 'unclear'
TOPIC_CHOICES = [
    ('technical', 'Technical'),
    ('music_design', 'Music design'),
    ('soundtrack', 'Soundtrack'),
    ('beat_breeze', 'Beat Breeze'),
    ('renewal', 'Renewal'),
    ('sales', 'Sales'),
    ('finance', 'Finance'),
    (UNCLEAR, 'Unclear'),
]
TOPICS = frozenset(value for value, _ in TOPIC_CHOICES)

# Topic -> the ticket category and team it is filed under.
TOPIC_TICKET = {
    'technical': ('technical', 'Tech'),
    'music_design': ('zone_config', 'Music'),
    'soundtrack': ('zone_config', 'Music'),
    'beat_breeze': ('zone_config', 'Music'),
    'renewal': ('account', 'Sales'),
    'sales': ('account', 'Sales'),
    'finance': ('billing', 'Finance'),
    UNCLEAR: ('general', 'Admin'),
}

CLOSED_STATUSES = ('resolved', 'closed')

# ------------------------------------------------------------------ limits


def _whole_number(name, default):
    """The setting as a whole number of at least 0; the default for anything else."""
    value = str(getattr(settings, name, default)).strip()
    return int(value) if value.isdigit() else default


def reminder_after() -> timedelta:
    """How long a case may stay unanswered; quiet days do not count (CASE_REMINDER_AFTER_HOURS)."""
    return timedelta(hours=_whole_number('CASE_REMINDER_AFTER_HOURS', 48) or 48)


def minimum_gap() -> timedelta:
    """Shortest time between two non-urgent emails to one person (CASE_NOTIFICATION_MIN_GAP_MINUTES)."""
    return timedelta(minutes=_whole_number('CASE_NOTIFICATION_MIN_GAP_MINUTES', 60))


def address_allowed(address) -> bool:
    """One plain address on a domain of CASE_NOTIFICATION_ALLOWED_DOMAINS (exact, no sub-domains)."""
    address = str(address or '')
    if not address or any(char in address for char in '\r\n,;<> ') or address.count('@') != 1:
        return False
    if parseaddr(address)[1] != address:
        return False
    allowed = {str(domain).strip().lower() for domain in
               getattr(settings, 'CASE_NOTIFICATION_ALLOWED_DOMAINS', ()) if str(domain).strip()}
    local, domain = address.rsplit('@', 1)
    return bool(local) and domain.lower() in allowed


def case_link(ticket_id) -> str:
    base = str(getattr(settings, 'CASE_LINK_BASE_URL', '') or '').rstrip('/')
    return f'{base}/tickets/{ticket_id}'


# ------------------------------------------------------------------ agents and people
#
# Agent accounts have the Admin role today, so the role says nothing. An account is an
# agent here when it is an agent by name (agent_inbox.policy) or the agent of a rule.


def is_agent_user(user) -> bool:
    if user is None or not getattr(user, 'pk', None):
        return False
    from agent_inbox.policy import is_agent_by_name
    if is_agent_by_name(user):
        return True
    from case_routing.models import CaseRoutingRule
    return CaseRoutingRule.objects.filter(agent_id=user.pk).exists()


def acts_as_agent(request) -> bool:
    """The caller is an agent account, or anything that signs in with an API token."""
    from crm_app.auth_observability import JWT, SESSION, auth_method
    user = getattr(request, 'user', None)
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    if getattr(request, 'auth', None) is not None and auth_method(request) not in (JWT, SESSION):
        return True
    return is_agent_user(user)

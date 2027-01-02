"""Switches, topics, limits and how an agent account is told from a person.

A case is a support ticket that was opened from a finding. Its topic decides who gets
it, through the rules an administrator keeps in the database (CaseRoutingRule). No
person, agent or address is named in code.
"""
from __future__ import annotations

from datetime import timedelta
from email.utils import parseaddr
from urllib.parse import urlsplit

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
# What a client asked for by email, until its holder passes it on by topic. Until then the case also takes everything
# else found in the same matter, whatever its topic (services._open_case).
CLIENT_REQUEST = 'client_request'
SELF_SIGNUP = 'self_signup'  # a new online customer of Beat Breeze; only beat_breeze_link opens these
TOPIC_CHOICES = [
    ('technical', 'Technical'),
    ('music_design', 'Music design'),
    ('soundtrack', 'Soundtrack'),
    ('beat_breeze', 'Beat Breeze'),
    ('renewal', 'Renewal'),
    ('sales', 'Sales'),
    (SELF_SIGNUP, 'Self sign-up'),
    ('finance', 'Finance'),
    (CLIENT_REQUEST, 'Client request'),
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
    SELF_SIGNUP: ('account', 'Sales'),
    'finance': ('billing', 'Finance'),
    CLIENT_REQUEST: ('general', 'Admin'),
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


def mail_timeout() -> int:
    """Seconds to wait for the mail server at each step (CASE_NOTIFICATION_MAIL_TIMEOUT_SECONDS, at most 60)."""
    return min(_whole_number('CASE_NOTIFICATION_MAIL_TIMEOUT_SECONDS', 20) or 20, 60)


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


def link_base() -> str:
    """The website's address from CASE_LINK_BASE_URL, or '' when it is missing or no web address."""
    base = str(getattr(settings, 'CASE_LINK_BASE_URL', '') or '').strip().rstrip('/')
    try:
        parts = urlsplit(base)
        return base if parts.scheme in ('http', 'https') and parts.hostname else ''
    except ValueError:
        return ''


NO_LINK_DETAIL = 'The address of the CRM website is not set (CASE_LINK_BASE_URL), so no email can be sent.'


def case_link(ticket_id) -> str:
    return f'{link_base()}/tickets/{ticket_id}'


# ------------------------------------------------------------------ agents and people
#
# Agent accounts have the Admin role today, so the role says nothing. An account is an
# agent here when it is an agent by name (agent_inbox.policy) or the agent of an active rule.
# Rules accept agents by name only, so a person cannot become one by a wrong choice.


def is_agent_account(user) -> bool:
    """An account that may be the agent of a rule."""
    from agent_inbox.policy import is_agent_by_name
    return is_agent_by_name(user)


def agent_accounts() -> list:
    from django.contrib.auth import get_user_model
    users = get_user_model().objects.filter(is_active=True).order_by('username')
    return [user for user in users if is_agent_account(user)]


def is_agent_user(user) -> bool:
    if user is None or not getattr(user, 'pk', None):
        return False
    if is_agent_account(user):
        return True
    from case_routing.models import CaseRoutingRule
    return CaseRoutingRule.objects.filter(agent_id=user.pk, is_active=True).exists()


def is_agent_for_access(user) -> bool:
    """``is_agent_user``, and also the agent of a rule that is off: switching a rule off must not open
    the cases of others to its agent. Only agent accounts can be chosen as the agent of a rule."""
    if user is None or not getattr(user, 'pk', None):
        return False
    from case_routing.models import CaseRoutingRule
    return is_agent_account(user) or CaseRoutingRule.objects.filter(agent_id=user.pk).exists()


def surely_agent(request) -> bool:
    """An agent by its name, or anything that signs in with an API token. Needs no query, and says
    nothing about an account that is an agent only because a rule names it (``acts_as_agent``)."""
    from crm_app.auth_observability import JWT, SESSION, auth_method
    user = getattr(request, 'user', None)
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    # A request put together by hand (the company timeline does that) was never signed in; asking
    # how it was would sign its user out.
    if '_auth' in vars(request) and request.auth is not None and auth_method(request) not in (JWT, SESSION):
        return True
    return is_agent_account(user)


def acts_as_agent(request) -> bool:
    """The caller is an agent account, or anything that signs in with an API token."""
    return surely_agent(request) or is_agent_for_access(getattr(request, 'user', None))

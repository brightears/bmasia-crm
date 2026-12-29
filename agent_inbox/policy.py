"""Switches, limits, the proposal allowlist and how agent accounts are recognised.

Everything a reviewer of this app needs to approve sits in this one file.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from django.conf import settings

# ------------------------------------------------------------------ switches


def activity_writes_enabled() -> bool:
    """AGENT_ACTIVITY_WRITES_ENABLED; anything but a real True is off."""
    return getattr(settings, 'AGENT_ACTIVITY_WRITES_ENABLED', False) is True


def proposals_enabled() -> bool:
    """CHANGE_PROPOSALS_ENABLED; anything but a real True is off."""
    return getattr(settings, 'CHANGE_PROPOSALS_ENABLED', False) is True


def auto_apply_enabled() -> bool:
    """AGENT_AUTO_APPLY_ENABLED; anything but a real True is off.

    This is the stop: while it is off every proposal waits for a person. Undoing a
    change that was applied automatically keeps working.
    """
    return getattr(settings, 'AGENT_AUTO_APPLY_ENABLED', False) is True


ACTIVITY_DISABLED_DETAIL = 'Agent activity writes are not enabled on this server (AGENT_ACTIVITY_WRITES_ENABLED is off).'
PROPOSALS_DISABLED_DETAIL = 'Change proposals are not enabled on this server (CHANGE_PROPOSALS_ENABLED is off).'

# ------------------------------------------------------------------ limits


def _positive_int(name, default):
    """The setting as a positive int; the default for anything else (e.g. '30d')."""
    value = getattr(settings, name, default)
    if isinstance(value, bool):
        return default
    if isinstance(value, str):
        value = value.strip()
        if not value.isdigit():
            return default
        value = int(value)
    return value if isinstance(value, int) and value > 0 else default


def proposal_expiry_days() -> int:
    """Days a proposal stays open before it expires (CHANGE_PROPOSAL_EXPIRY_DAYS, default 30)."""
    return _positive_int('CHANGE_PROPOSAL_EXPIRY_DAYS', 30)


def proposal_daily_cap() -> int:
    """Proposals one proposer may store in any rolling 24 hours (CHANGE_PROPOSALS_DAILY_CAP, default 200)."""
    return _positive_int('CHANGE_PROPOSALS_DAILY_CAP', 200)


def activity_daily_cap() -> int:
    """Activities one user may record in any rolling 24 hours (AGENT_ACTIVITY_DAILY_CAP, default 2000)."""
    return _positive_int('AGENT_ACTIVITY_DAILY_CAP', 2000)


def auto_apply_daily_cap() -> int:
    """Changes applied automatically per agent in any rolling 24 hours (AGENT_AUTO_APPLY_DAILY_CAP, default 100).

    Changes over the cap wait for a person. 0 means none.
    """
    value = getattr(settings, 'AGENT_AUTO_APPLY_DAILY_CAP', 100)
    if value == 0 and not isinstance(value, bool) or (isinstance(value, str) and value.strip() == '0'):
        return 0
    return _positive_int('AGENT_AUTO_APPLY_DAILY_CAP', 100)


# ------------------------------------------------------------------ the allowlist
#
# CHANGE_CLASSES is the only list of what a ChangeProposal may change, and of who
# decides: kind -> target collection -> field -> class.
#
#   AUTOMATIC  applied at once when AGENT_AUTO_APPLY_ENABLED is on and every check
#              in agent_inbox/auto_apply.py passes; otherwise it waits.
#   CLICK      always waits for a listed reviewer.
#   (absent)   refused when the proposal is made and again when it is accepted.
#
# The line was drawn by Norbert on 27 December 2026: "All but money: agents may
# update the CRM on their own except amounts, contracts, cancellations, merges and
# deletions, which wait for a click." One CLICK field makes the whole proposal wait.
# A company's address, phone and email count as money: the address prints on
# contracts and invoices, the country steers currency and VAT, and a reviewer is
# told to confirm a doubtful change by phone. Some fields depend on the
# record as well: see _click_reason.
#
# Refused altogether, by any route through this app: every contract, quote and
# invoice field, cancelling, merging, deleting, a company's name, branch and
# parent, contact email preferences, contact type and is_primary, marking a deal
# as a duplicate, a deal's kind, probability and owner, and changes to an existing
# task. Widening the list is a reviewed code change.
#
# kind 'note' appends its text to the record's notes (never replaces them).
# kind 'new_contact' and 'task' create a record on the proposal's company.
#
# An automatic change rests on a quote found in a stored message (evidence_problem).
# For the QUOTED_FIELDS below the new value itself has to stand in that quote, the
# message has to be inbound, and the value may not be one of our own (is_own_value).
# For the rest an outbound message will do: our own offer moves a deal.
# NOT CHECKED that way: preferred contact method, deal stage, follow-up date, notes and
# tasks. People seldom write those word for word ("the offer looks good" for a stage), so
# there the server only knows that the quote is real, not that it supports the change.
# The agent's reading of it can be wrong. The quote is stored with the change and shown
# next to it, so that a person can judge it and undo the change.
AUTOMATIC = 'automatic'
CLICK = 'click'
REFUSED = 'refused'


def _all(change_class, *fields):
    return {field: change_class for field in fields}


_CONTACT_DETAILS = ('name', 'email', 'phone', 'mobile', 'title', 'department',
                    'preferred_contact_method', 'linkedin_url')
CHANGE_CLASSES = {
    'field_update': {
        'contact': _all(AUTOMATIC, *_CONTACT_DETAILS),  # who they are and how to reach them: see _click_reason
        'company': {
            **_all(AUTOMATIC, 'website'),
            **_all(CLICK, 'phone', 'email', 'address_line1', 'address_line2', 'city', 'state', 'postal_code',
                   'country', 'legal_entity_name', 'tax_id', 'billing_entity'),
        },
        'opportunity': {
            **_all(AUTOMATIC, 'stage', 'follow_up_date'),  # stage: see _click_reason
            **_all(CLICK, 'expected_value', 'currency', 'actual_close_date', 'lost_reason'),
        },
    },
    'note': {
        'contact': _all(AUTOMATIC, 'notes'),
        'company': _all(AUTOMATIC, 'notes'),
    },
    'new_contact': {
        'contact': _all(AUTOMATIC, *_CONTACT_DETAILS, 'notes'),
    },
    'task': {
        'task': _all(AUTOMATIC, 'title', 'description', 'priority', 'task_type', 'due_date',
                     'related_contact', 'related_contract', 'related_opportunity'),
    },
}
# The same list without the classes: what may be proposed at all.
PROPOSAL_ALLOWLIST = {
    kind: {collection: frozenset(fields) for collection, fields in targets.items()}
    for kind, targets in CHANGE_CLASSES.items()
}

# On an existing record or a new contact: applied automatically only when the quote says the value.
QUOTED_FIELDS = frozenset({'name', 'email', 'phone', 'mobile', 'title', 'department', 'linkedin_url', 'website'})

# A contact with any of these receives contracts, quotes, renewals, invoices or payment emails.
DOCUMENT_EMAIL_FLAGS = ('receives_contract_emails', 'receives_quote_emails', 'receives_renewal_emails',
                        'receives_invoice_emails', 'receives_payment_emails')
_DOCUMENT_WORDS = ('contract', 'quote', 'renewal', 'invoice', 'payment')
_DECIDING_CONTACT_TYPES = frozenset({'Primary', 'Billing', 'Decision Maker'})
# What says who such a contact is and how to reach them: each needs a click.
_IDENTITY_TEXT = {'name': 'the name', 'email': 'the email address', 'phone': 'the phone number',
                  'mobile': 'the mobile number'}
# Replacing one of these on any contact waits for a click; filling an empty one does not.
# A real quote can say the opposite ("please stop using +66 2 111 2222"), and the server
# cannot tell. Norbert has yet to decide; take a field out here to make it automatic again.
REPLACING_NEEDS_CLICK = frozenset({'name', 'email', 'phone', 'mobile'})
CLOSED_DEAL_STAGES = frozenset({'Won', 'Lost'})
OPEN_DEAL_STAGES = ('Contacted', 'Quotation Sent', 'Contract Sent')  # in order


def steers_money(contact) -> bool:
    """Whether documents or payment emails go to this contact, or a person would ask them about money."""
    wanted = contact.notification_types or []
    if not isinstance(wanted, list):
        return True  # cannot be read, so be careful
    return (any(getattr(contact, flag, False) for flag in DOCUMENT_EMAIL_FLAGS)
            or bool(contact.is_primary) or contact.contact_type in _DECIDING_CONTACT_TYPES
            or any(word in str(value).casefold() for value in wanted for word in _DOCUMENT_WORDS))


def _in_a_sequence(contact) -> bool:
    """Whether an email sequence is running for this contact, or is paused and could go on."""
    return (contact.prospect_enrollments.filter(status__in=('active', 'paused')).exists()
            or contact.sequence_enrollments.filter(status__in=('active', 'paused')).exists())


def _stage_reason(value, instance):
    if value in CLOSED_DEAL_STAGES:
        return 'moving a deal to Won or Lost'
    if instance is None or instance.stage in CLOSED_DEAL_STAGES:
        return 'reopening a deal that is Won or Lost'
    if value not in OPEN_DEAL_STAGES or instance.stage not in OPEN_DEAL_STAGES:
        return 'a deal stage that is not one of the usual ones'
    if OPEN_DEAL_STAGES.index(value) < OPEN_DEAL_STAGES.index(instance.stage):
        return 'moving a deal back to an earlier stage'
    return ''


def _click_reason(kind, collection, field, value, instance):
    """Why an AUTOMATIC field needs a click on this record after all, or ''."""
    if kind != 'field_update':
        return ''
    if value in (None, '') and (instance is None or getattr(instance, field, None) not in (None, '')):
        return f'emptying a field that is filled in ({field.replace("_", " ")})'
    if collection == 'contact' and field in _IDENTITY_TEXT:
        if instance is None or steers_money(instance):
            return (f'{_IDENTITY_TEXT[field]} of a contact who is the primary or billing contact, a decision maker, '
                    'or receives contracts, quotes, renewals, invoices or payment emails')
        if field == 'email' and _in_a_sequence(instance):
            return 'the email address of a contact who is in an email sequence'
        if field in REPLACING_NEEDS_CLICK and getattr(instance, field, None) not in (None, ''):
            return f'replacing {_IDENTITY_TEXT[field]} of a contact'
    if collection == 'opportunity' and field == 'stage':
        return _stage_reason(value, instance)
    return ''


_ADDRESS_FIELDS = ('address_line1', 'address_line2', 'city', 'state', 'postal_code', 'country')
_CLICK_FIELD_TEXT = {
    **dict.fromkeys(_ADDRESS_FIELDS, 'the address of a company, which prints on contracts and invoices'),
    'phone': 'the phone number of a company', 'email': 'the email address of a company',
    'legal_entity_name': 'the legal name', 'tax_id': 'the tax ID', 'billing_entity': 'the billing entity',
    'expected_value': 'the value of a deal', 'currency': 'the currency of a deal',
    'actual_close_date': 'the closing date of a deal', 'lost_reason': 'why a deal was lost',
}


def click_reasons(kind, collection, patch, instance=None) -> tuple:
    """Why this change needs a person, in plain English; empty when it does not.

    ``instance`` is the record as it is now; without it a field that depends on the
    record needs a click. Fields that may not be changed at all are left out.
    """
    classes = CHANGE_CLASSES.get(kind, {}).get(collection, {})
    reasons = []
    for field in sorted(set(patch) & set(classes)):
        if classes[field] == AUTOMATIC:
            reason = _click_reason(kind, collection, field, patch[field], instance)
        else:
            reason = _CLICK_FIELD_TEXT.get(field, field)
        if reason:
            reasons.append(reason)
    return tuple(dict.fromkeys(reasons))


# A caller may ask for a person's click on a change the rules would let through (the key
# ``click_because`` of a change). It can only make a change wait, never let one through.
CLICK_REQUESTED = 'click_requested'
CLICK_BECAUSE_MAX = 200


def click_detail(reasons) -> str:
    return f'Always decided by a person: {"; ".join(reasons)}.'


@dataclass(frozen=True)
class ChangeClass:
    """The answer of ``classify``: the class of the whole change, and what decided it."""

    name: str
    click: tuple = ()    # plain-English reasons (click_reasons)
    refused: tuple = ()  # the fields that may not be changed at all


def classify(kind, collection, patch, instance=None) -> ChangeClass:
    """Sort one change into automatic, click or refused. The strictest field decides for all."""
    classes = CHANGE_CLASSES.get(kind, {}).get(collection, {})
    refused = tuple(sorted(set(patch) - set(classes)))
    if refused or not patch:
        return ChangeClass(REFUSED, refused=refused)
    reasons = click_reasons(kind, collection, patch, instance)
    return ChangeClass(CLICK if reasons else AUTOMATIC, click=reasons)


# Fields a creating proposal must carry.
PROPOSAL_REQUIRED_FIELDS = {
    'new_contact': frozenset({'name', 'email'}),
    'task': frozenset({'title'}),
}

# Kinds that update an existing record, and kinds that create one.
UPDATE_KINDS = frozenset({'field_update', 'note'})
CREATE_KINDS = frozenset({'new_contact', 'task'})
# 'link' and 'other' exist in the model for later use; they are refused tonight.
APPLICABLE_KINDS = UPDATE_KINDS | CREATE_KINDS

NOTE_SEPARATOR = '\n\n'
# What a note proposal stores instead of the record's notes. They can quote a message that is purged later.
NOTES_NOT_KEPT = '(Not kept here. See the record for its notes.)'


def allowed_fields(kind: str, collection: str) -> frozenset:
    return PROPOSAL_ALLOWLIST.get(kind, {}).get(collection, frozenset())


def collections_for(kind: str) -> tuple:
    return tuple(sorted(PROPOSAL_ALLOWLIST.get(kind, {})))


# ------------------------------------------------------------------ agent accounts and reviewers
#
# An account is an agent account when any of these holds:
#   - its username is a principal in crm_app.agent_policy (the agent gate's map) or
#     is listed in AGENT_INBOX_AGENT_USERNAMES ("an agent by name");
#   - it holds a DRF API token and is not a listed reviewer. Every agent and the
#     shared headless account authenticate with one; people use the website sign-in.
# Usernames are compared case-insensitively. An agent account proposes as agent or
# ai (never human or job), must give evidence and sees only its own proposals.
#
# A reviewer is a person on CHANGE_PROPOSAL_REVIEWER_USERNAMES (default empty, so
# nobody can review until it is set). An agent by name is never a reviewer, even if
# listed (system check agent_inbox.W001). For a listed reviewer, holding an API
# token does not count against them, but every decision must still be made from a
# website sign-in (JWT or session). Research note 08 replaces the name rules with
# AgentPrincipal rows; is_agent_by_name() is the one place to switch over.

AGENT_PROPOSER_KINDS = frozenset({'agent', 'ai'})
EVIDENCE_REQUIRED_KINDS = frozenset({'agent', 'ai'})
REVIEW_AUTH_METHODS = frozenset({'jwt', 'session'})
# Source systems that say a person or the CRM itself wrote the text.
PERSON_SOURCE_SYSTEMS = frozenset({'manual', 'crm'})

NOT_CONFIGURED_DETAIL = ('Reviewing is not configured on this server: no reviewer is listed in '
                         'CHANGE_PROPOSAL_REVIEWER_USERNAMES.')
NOT_LISTED_DETAIL = 'Your account is not on the reviewer list (CHANGE_PROPOSAL_REVIEWER_USERNAMES).'
# What a caller who is not staff is told instead (no setting names).
NOT_SET_UP_DETAIL = 'Reviewing is not set up yet.'
NOT_ON_LIST_DETAIL = 'Your account is not on the list of reviewers.'
_PLAIN_REFUSALS = {NOT_CONFIGURED_DETAIL: NOT_SET_UP_DETAIL, NOT_LISTED_DETAIL: NOT_ON_LIST_DETAIL}


def refusal_text(request, refusal):
    """The refusal as shown to this caller: setting names only for staff."""
    user = getattr(request, 'user', None)
    if refusal in _PLAIN_REFUSALS and not getattr(user, 'is_staff', False):
        return _PLAIN_REFUSALS[refusal]
    return refusal


def _name(value) -> str:
    return str(value or '').strip().casefold()


def _names(setting) -> frozenset:
    raw = getattr(settings, setting, ()) or ()
    if isinstance(raw, str):
        raw = raw.split(',')
    return frozenset(_name(name) for name in raw if _name(name))


def extra_agent_usernames() -> frozenset:
    return _names('AGENT_INBOX_AGENT_USERNAMES')


def _agent_name(username) -> bool:
    from crm_app import agent_policy
    name = _name(username)
    return agent_policy.principal_for_username(name) is not None or name in extra_agent_usernames()


def listed_reviewer_names() -> frozenset:
    """CHANGE_PROPOSAL_REVIEWER_USERNAMES without agent names (those are never reviewers)."""
    return frozenset(name for name in _names('CHANGE_PROPOSAL_REVIEWER_USERNAMES') if not _agent_name(name))


def ignored_reviewer_names() -> frozenset:
    return frozenset(name for name in _names('CHANGE_PROPOSAL_REVIEWER_USERNAMES') if _agent_name(name))


def is_agent_by_name(user) -> bool:
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    return _agent_name(getattr(user, 'username', ''))


def may_apply_automatically(user) -> bool:
    """Whether this account's changes may be applied without a person.

    Nobody's, until an account is named in AGENT_AUTO_APPLY_USERNAMES (default
    empty). The account must also be an active agent by name and not a retired one,
    so naming a person or a shared API account there does nothing. The role is
    never looked at.
    """
    from crm_app import agent_policy

    if not is_agent_by_name(user) or not getattr(user, 'is_active', False):
        return False
    name = _name(user.username)
    if name not in _names('AGENT_AUTO_APPLY_USERNAMES'):
        return False
    principal = agent_policy.principal_for_username(name)
    return principal is None or not principal.retired


# ------------------------------------------------------------------ evidence that is enough on its own
#
# A person can judge a doubtful source; an automatic change cannot. It rests only on
# a message the server itself read from the source and stored. This is the one place
# where that reader (Part C, the email reader) is named: the username its activities
# are recorded under goes into AGENT_INBOX_TRUSTED_RECORDER_USERNAMES. Default empty,
# so until then every change waits. An agent's own record proves only that the agent
# wrote it, so an activity that arrived over REST, MCP or the website never counts,
# whoever recorded it: 'job' is set by server code calling record_activity itself.
#
# The reader's account must have NO API TOKEN. With one, the same account could be used
# from outside the server, to void its messages or to propose from them. While it has a
# token nothing it recorded counts (recorder_has_token).

TRUSTED_RECORDER_ROUTE = 'job'
# Text that a person, an agent or the CRM wrote: no source outside the CRM to check it against.
UNTRUSTED_SOURCE_SYSTEMS = frozenset({'manual', 'crm', 'agent'})


def trusted_recorder_names() -> frozenset:
    return _names('AGENT_INBOX_TRUSTED_RECORDER_USERNAMES')


def evidence_problem(activity) -> str:
    """Why this stored message may not carry an automatic change, or ''."""
    recorder = activity.recorded_by if activity is not None else None
    if (recorder is None or activity.is_void or activity.is_redacted or not activity.body
            or not activity.source_ref or activity.source_system in ('', *UNTRUSTED_SOURCE_SYSTEMS)
            or activity.recorded_via != TRUSTED_RECORDER_ROUTE or not recorder.is_active
            or _name(recorder.username) not in trusted_recorder_names()):
        return 'untrusted_evidence'
    return 'recorder_has_token' if holds_api_token(recorder) else ''


# Our own signature stands in the text a client replies to. Its details are never the client's.
# The domains and addresses are the ones mail capture uses. The numbers have a setting of
# their own; list every number that stands in a signature, direct lines and mobiles too.
_PHONE_COMPARED = 7  # the last digits: +66 2 999 0000 and 02 999 0000 are the same line


def _own_domains() -> frozenset:
    return frozenset(name.lstrip('@.') for name in _names('CAPTURE_INTERNAL_DOMAINS')) - {''}


def _own_phone_ends() -> frozenset:
    numbers = (re.sub(r'[^0-9]', '', number) for number in _names('AGENT_INBOX_OWN_PHONE_NUMBERS'))
    return frozenset(number[-_PHONE_COMPARED:] for number in numbers if len(number) >= _PHONE_COMPARED)


def own_phone_numbers_known() -> bool:
    """Whether AGENT_INBOX_OWN_PHONE_NUMBERS holds at least one whole number."""
    return bool(_own_phone_ends())


def _host(field, value) -> str:
    if field == 'email':
        return value.rpartition('@')[2]
    host = re.split(r'[/?#\\]', value.partition('://')[2] or value, maxsplit=1)[0]
    return host.rpartition('@')[2].partition(':')[0]


_LINKEDIN_PERSON = re.compile(r'(?:https?://)?(?:[a-z0-9-]+\.)*linkedin\.com/(?:in|pub)/')


def own_value_problem(field, value) -> str:
    """'own_value' when this is our own detail, 'own_details_unknown' when that cannot be told, or ''."""
    value = str(value).strip().casefold()
    if field in ('phone', 'mobile'):
        ours = _own_phone_ends()
        found = re.sub(r'[^0-9]', '', value)[-_PHONE_COMPARED:] in ours
    elif field in ('email', 'website', 'linkedin_url'):
        ours, host = _own_domains(), _host(field, value).rstrip('.')
        found = (any(host == domain or host.endswith(f'.{domain}') for domain in ours)
                 or value in _names('CAPTURE_INTERNAL_ADDRESSES'))
        # Our own signature links to our company page, which has no address of ours in it.
        if field == 'linkedin_url' and not found and not _LINKEDIN_PERSON.match(value):
            return 'own_details_unknown'
    else:
        return ''
    if found:
        return 'own_value'
    return '' if ours else 'own_details_unknown'


def is_listed_reviewer(user) -> bool:
    if user is None or not getattr(user, 'is_authenticated', False) or is_agent_by_name(user):
        return False
    return _name(getattr(user, 'username', '')) in listed_reviewer_names()


def holds_api_token(user) -> bool:
    from rest_framework.authtoken.models import Token
    return Token.objects.filter(user_id=user.pk).exists()


def is_agent_account(user) -> bool:
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    if is_agent_by_name(user):
        return True
    return holds_api_token(user) and not is_listed_reviewer(user)


def is_agent_accounts(users) -> dict:
    """``{user.pk: is_agent_account(user)}`` for any number of accounts, in at most one query.

    The same answer as is_agent_account for each account; only the token lookup
    goes to the database, once for all the accounts that need it.
    """
    from rest_framework.authtoken.models import Token

    accounts = [user for user in users if user is not None]
    signed_in = [user for user in accounts if getattr(user, 'is_authenticated', False)]
    need_token = [user.pk for user in signed_in if not is_agent_by_name(user) and not is_listed_reviewer(user)]
    with_token = (set(Token.objects.filter(user_id__in=need_token).values_list('user_id', flat=True))
                  if need_token else set())
    answers = {user.pk: False for user in accounts}
    for user in signed_in:
        answers[user.pk] = is_agent_by_name(user) or user.pk in with_token
    return answers


def agent_account_ids(user_ids) -> set:
    """The ids among ``user_ids`` that are agent accounts, in two queries."""
    from django.contrib.auth import get_user_model
    from rest_framework.authtoken.models import Token

    ids = {pk for pk in user_ids if pk is not None}
    if not ids:
        return set()
    users = {user.pk: user for user in get_user_model().objects.filter(pk__in=ids).only('pk', 'username')}
    with_token = set(Token.objects.filter(user_id__in=ids).values_list('user_id', flat=True))
    reviewers = listed_reviewer_names()
    return {
        pk for pk, user in users.items()
        if _agent_name(user.username) or (pk in with_token and _name(user.username) not in reviewers)
    }


def can_read_activity_body(user, activity, recorder_is_agent=None) -> bool:
    """Whether ``user`` may read this activity's body.

    People read every body. An agent account reads the bodies it recorded, and
    the bodies recorded by a capture job or a person unless the recorder marked
    the activity ``restricted``. Bodies recorded by other agents stay hidden.
    """
    if not is_agent_account(user):
        return True
    if activity.recorded_by_id == getattr(user, 'pk', None):
        return True
    if activity.restricted or activity.recorded_by_id is None:
        return False
    if recorder_is_agent is None:
        recorder_is_agent = is_agent_account(activity.recorded_by)
    return not recorder_is_agent


def recorded_via_for(request) -> str:
    """'ui' for a person signed in to the website, otherwise 'rest'. Never taken from the body."""
    from crm_app.auth_observability import auth_method
    if auth_method(request) in REVIEW_AUTH_METHODS and not is_agent_account(getattr(request, 'user', None)):
        return 'ui'
    return 'rest'


def review_refusal(request, proposal=None) -> str | None:
    """Why this request may not decide on a proposal, or None.

    A reviewer is on the reviewer list, is not an agent by name, decides from a
    website sign-in (JWT or session), did not make the proposal and did not record
    its evidence.
    """
    user = getattr(request, 'user', None)
    if user is None or not getattr(user, 'is_authenticated', False):
        return 'Sign in to review proposals.'
    if is_agent_by_name(user):
        return 'Agent accounts cannot decide on proposals; a person reviews them on the website.'
    from crm_app.auth_observability import auth_method
    if auth_method(request) not in REVIEW_AUTH_METHODS:
        return 'Proposal decisions need a website sign-in (JWT or session), not an API token.'
    if not listed_reviewer_names():
        return NOT_CONFIGURED_DETAIL
    if not is_listed_reviewer(user):
        return NOT_LISTED_DETAIL
    if proposal is not None:
        if proposal.proposer_id is not None and proposal.proposer_id == user.pk:
            return 'A reviewer must be a different person from the proposer.'
        activity = proposal.activity
        if activity is not None and activity.recorded_by_id == user.pk:
            return 'A reviewer must be a different person from the one who recorded the evidence.'
    return None


def account_status(request) -> dict:
    """What the calling account may do here, for the review page."""
    user = getattr(request, 'user', None)
    refusal = review_refusal(request)
    agent = is_agent_account(user)
    reason = None
    if agent:
        reason = 'agent name' if is_agent_by_name(user) else 'holds an API token and is not a listed reviewer'
    return {
        'you_can_review': refusal is None,
        'review_refusal': refusal_text(request, refusal),
        'treated_as_agent': agent,
        'treated_as_agent_because': reason,
        'reviewing_configured': bool(listed_reviewer_names()),
    }



"""Follow-up dates and the one-line remark of a term that ends (``RenewalTracking``).

One write path for both callers: a person on the Renewals page (``RenewalTrackingView``) and the
renewals agent (``record_renewal_progress`` in ``renewal_mcp_tools.py``). Both must name the
``version`` they read, so neither overwrites what the other noted in between. It changes no
contract, price, status or contract date, and sends nothing.

The agent is held to ``agent_policy``: only the fields listed there, only while
``settings.RENEWAL_TRACKING_AGENT_WRITES_ENABLED`` is on. It can't empty a field or change a date
that is already there, and a date it notes is at most AGENT_DAYS_BACK days old: it writes right
after sending. Older dates and corrections are a person's.
"""
from __future__ import annotations

from datetime import date, timedelta

from django.conf import settings
from django.db import transaction
from django.utils.dateparse import parse_date

from agent_inbox.validation import ServiceError, bad, text_field
from crm_app import agent_policy
from crm_app.dates import business_today
from crm_app.models import Contract, RenewalTracking

COLLECTION = 'renewaltracking'
REMARK_MAX = RenewalTracking._meta.get_field('remark').max_length
FOLLOWUPS = ('followup_1_on', 'followup_2_on', 'followup_3_on', 'followup_4_on')
CONTACT_DATES = ('reminder_sent_on', *FOLLOWUPS)
DATE_FIELDS = (*CONTACT_DATES, 'music_off_on')
FIELDS = (*DATE_FIELDS, 'remark')
EARLIEST = date(2020, 1, 1)
AGENT_DAYS_BACK = 14  # a holiday week plus a weekend; nobody, agent or person, notes a future contact
LABELS = {
    'reminder_sent_on': 'Reminder', 'followup_1_on': 'Follow-up 1', 'followup_2_on': 'Follow-up 2',
    'followup_3_on': 'Follow-up 3', 'followup_4_on': 'Follow-up 4', 'music_off_on': 'Music off',
}


def agent_writes_enabled() -> bool:
    """RENEWAL_TRACKING_AGENT_WRITES_ENABLED; anything but a real True is off."""
    return getattr(settings, 'RENEWAL_TRACKING_AGENT_WRITES_ENABLED', False) is True


def version_of(tracking):
    return tracking.updated_at.isoformat() if tracking is not None else 'new'


def _stored(contract):
    return getattr(contract, 'renewal_tracking', None)  # DoesNotExist is an AttributeError here


def _dict(tracking):
    values = {name: getattr(tracking, name, None) for name in DATE_FIELDS}
    return {
        **{name: value.isoformat() if value else None for name, value in values.items()},
        'remark': tracking.remark if tracking is not None else '',
        'updated_at': tracking.updated_at.isoformat() if tracking is not None else None,
        'updated_by': tracking.updated_by_username if tracking is not None else '',
        'version': version_of(tracking),
    }


def tracking_of(contract):
    """What is noted for the term; every key is there when nothing is. ``version`` goes back with a write."""
    return _dict(_stored(contract))


def _agent_refusal(user, fields):
    if not agent_writes_enabled():
        return ServiceError(403, 'not_enabled', 'Renewal notes by the agent are switched off on this server '
                                                '(RENEWAL_TRACKING_AGENT_WRITES_ENABLED).')
    principal = agent_policy.principal_for_username(getattr(user, 'username', ''))
    reasons = (['this account is not the renewals agent'] if principal is None
               else agent_policy.evaluate(principal, agent_policy.UPDATE, COLLECTION, fields)[0])
    return ServiceError(403, 'not_allowed', '; '.join(reasons)) if reasons else None


def clean(body, today):
    """{field: date, None or text} for the fields in ``body``.

    A refused date also names its ``field`` and ``problem``: the page words them for people, next to the field.
    """
    values = {}
    for name in DATE_FIELDS:
        if name not in body:
            continue
        raw = body[name]
        if raw in (None, ''):
            values[name] = None
            continue
        try:
            value = parse_date(raw) if isinstance(raw, str) and len(raw) == 10 else None
        except ValueError:
            value = None
        if value is None:
            raise bad(f'{name} must be a date like 2027-01-31', field=name, problem='not_a_date')
        if value < EARLIEST:
            raise bad(f'{name} is too long ago', field=name, problem='too_early')
        if name in CONTACT_DATES and value > today:
            raise bad(f'{name} is in the future; only what was sent is noted', field=name, problem='future')
        values[name] = value
    if 'remark' in body:
        values['remark'] = text_field(body, 'remark', REMARK_MAX)
    return values


def waits_to_start(contract, today):
    """A renewal that isn't running yet: its follow-ups belong to the term before it."""
    return contract.renewed_from_id is not None and (
        contract.status == 'Sent' or bool(contract.start_date and contract.start_date > today))


def _agent_date_refusal(changes, before, today):
    for name in changes:
        if name not in DATE_FIELDS:
            continue
        if before[name] is not None:
            return ServiceError(403, 'date_noted', f'{LABELS[name]} is already noted as {before[name].isoformat()}. '
                                                   'Only a person can change it, on the Renewals page')
        if changes[name]['new'] < today - timedelta(days=AGENT_DAYS_BACK):
            return ServiceError(403, 'too_old', f'{LABELS[name]} is more than {AGENT_DAYS_BACK} days ago. '
                                                'Only a person can note it, on the Renewals page')
    return None


def check_order(result):
    """Follow-ups come one after the other, as the renewals rule counts them."""
    previous = None
    for index, name in enumerate(FOLLOWUPS):
        value = result[name]
        if value is None:
            continue
        if index and result[FOLLOWUPS[index - 1]] is None:
            raise ServiceError(422, 'gap', f'{LABELS[name]} needs the date of {LABELS[FOLLOWUPS[index - 1]]} first',
                               field=name)
        if previous and value < previous:
            raise ServiceError(422, 'order', f'{LABELS[name]} is before {LABELS[FOLLOWUPS[index - 1]]}', field=name)
        previous = value


def save_tracking(user, contract_id, body, *, by_agent, audit, today=None):
    """Store the given fields for one term; returns (what is noted now, changed).

    ``body``: ``version`` as last read, plus any of ``FIELDS``; fields left out stay. Values that
    are already stored are a repeat, not a conflict. ``audit(changes, created)`` writes the audit
    row inside the same transaction.
    """
    today = today or business_today()
    unknown = sorted(str(key) for key in set(body) - set(FIELDS) - {'version'})
    if unknown:
        raise bad('Unknown keys: ' + ', '.join(unknown))
    fields = [name for name in FIELDS if name in body]
    if not fields:
        raise bad('Nothing to note: give at least one date or the remark')
    if by_agent:
        refusal = _agent_refusal(user, fields)
        if refusal:
            raise refusal
    values = clean(body, today)
    if by_agent and any(value in (None, '') for value in values.values()):
        raise ServiceError(403, 'not_allowed', 'Only a person can empty a field, on the Renewals page')

    with transaction.atomic():
        # Locks the contract row, so two first notes for one term wait for each other.
        contract = Contract.objects.select_for_update().only(
            'pk', 'status', 'start_date', 'renewed_from_id').filter(pk=contract_id).first()
        if contract is None:
            raise ServiceError(404, 'not_found', 'There is no contract with this id')
        if contract.status == 'Draft':
            raise ServiceError(422, 'not_a_term', 'This contract is a draft. Note follow-ups on the term that ends, '
                                                  'not on its renewal')
        if waits_to_start(contract, today) and any(values.get(name) for name in CONTACT_DATES):
            raise ServiceError(422, 'not_a_term', 'This contract is a renewal that has not started. Note reminders and '
                                                  'follow-ups on the term that ends, not on its renewal')
        tracking = RenewalTracking.objects.filter(pk=contract.pk).first()
        before = {name: getattr(tracking, name, '' if name == 'remark' else None) for name in FIELDS}
        changes = {name: {'old': before[name], 'new': value} for name, value in values.items() if before[name] != value}
        if not changes:
            return _dict(tracking), False
        if body.get('version') != version_of(tracking):
            raise ServiceError(409, 'changed', 'This was changed since you read it. Read it again, then decide',
                               current=_dict(tracking))
        if by_agent:
            refusal = _agent_date_refusal(changes, before, today)
            if refusal:
                raise refusal
        if set(changes) & set(FOLLOWUPS):
            check_order({**before, **values})
        created = tracking is None
        if created:
            tracking = RenewalTracking(contract_id=contract.pk)
        for name in changes:
            setattr(tracking, name, values[name])
        tracking.updated_by_username = str(getattr(user, 'username', ''))[:150]
        tracking.save()
        audit({name: {side: value.isoformat() if isinstance(value, date) else value for side, value in pair.items()}
               for name, pair in changes.items()}, created)
    return _dict(tracking), True

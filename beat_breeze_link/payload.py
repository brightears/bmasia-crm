"""Reads one request of Beat Breeze. Anything unexpected refuses the whole request."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

from beat_breeze_link import conf
from beat_breeze_link.models import ORIGIN_CHOICES

ORIGINS = frozenset(value for value, _ in ORIGIN_CHOICES)
PLANS = frozenset({'contract', 'trial', 'subscription', 'partner', 'legacy_trial', 'none'})
STATES = frozenset({'not_live', 'pre_opening', 'trial', 'live', 'past_due', 'ending', 'ended'})
ACCOUNT_KEYS = frozenset({
    'id', 'name', 'origin', 'country', 'owner_name', 'owner_email', 'signed_up_at', 'state', 'plan', 'starts_on',
    'ends_on', 'music_stops_on', 'renews', 'zones_allowed', 'zones'})
# Control characters, line separators, and marks that hide text or turn its direction around.
_HIDDEN = re.compile(r'[\x00-\x1f\x7f-\x9f\u200b\u200e\u200f\u2028-\u202e\u2060-\u2069\ufeff]')


class PayloadError(ValueError):
    pass


@dataclass(frozen=True)
class Run:
    id: UUID
    part: int
    parts: int
    generated_at: datetime


def line(value, limit) -> str:
    """Customer text as one plain line that fits."""
    text = ' '.join(_HIDDEN.sub(' ', value).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


def _keys(value, expected, where):
    if not isinstance(value, dict) or set(value) != set(expected):
        raise PayloadError(f'{where} must have exactly these fields: {", ".join(sorted(expected))}')


def _yes_or_no(value, where):
    if not isinstance(value, bool):
        raise PayloadError(f'{where} must be true or false')
    return value


def _uuid(value, where):
    try:
        return UUID(value)
    except (TypeError, ValueError, AttributeError):
        raise PayloadError(f'{where} must be an id') from None


def _text(value, limit, where, required=False):
    if not isinstance(value, str):
        raise PayloadError(f'{where} must be text')
    try:
        value.encode('utf-8')
    except UnicodeEncodeError:
        raise PayloadError(f'{where} is not valid text') from None
    text = line(value, limit)
    if required and not text:
        raise PayloadError(f'{where} is empty')
    return text


def _number(value, where, low, high):
    if type(value) is not int or not low <= value <= high:
        raise PayloadError(f'{where} must be a whole number from {low} to {high}')
    return value


def _time(value, where):
    try:
        found = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        found = None
    if found is None or found.tzinfo is None:
        raise PayloadError(f'{where} must be a time with a zone')
    return found


def _day(value, where):
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise PayloadError(f'{where} must be a date or null') from None


def _one_of(value, allowed, where):
    if not isinstance(value, str) or value not in allowed:
        raise PayloadError(f'{where} is not known here')
    return value


def _zones(value, where):
    if not isinstance(value, list) or len(value) > conf.MAX_ZONES:
        raise PayloadError(f'{where} must be a list of at most {conf.MAX_ZONES}')
    rows = []
    for zone in value:
        _keys(zone, ('id', 'name', 'location'), where)
        rows.append({'id': str(_uuid(zone['id'], f'{where}.id')),
                     'name': _text(zone['name'], 100, f'{where}.name') or 'Unnamed zone',
                     'location': _text(zone['location'], 100, f'{where}.location')})
    if len({row['id'] for row in rows}) != len(rows):
        raise PayloadError(f'{where} names a zone twice')
    return sorted(rows, key=lambda row: row['id'])


def read(body) -> tuple[Run, list[dict]]:
    _keys(body, ('schema', 'run', 'accounts'), 'The request')
    if body['schema'] != conf.SCHEMA:
        raise PayloadError(f'The schema must be {conf.SCHEMA}')
    _keys(body['run'], ('id', 'part', 'parts', 'generated_at'), 'run')
    parts = _number(body['run']['parts'], 'run.parts', 1, conf.MAX_PARTS)
    run = Run(_uuid(body['run']['id'], 'run.id'), _number(body['run']['part'], 'run.part', 1, parts), parts,
              _time(body['run']['generated_at'], 'run.generated_at'))
    accounts = body['accounts']
    if not isinstance(accounts, list) or not 1 <= len(accounts) <= conf.MAX_ACCOUNTS:
        raise PayloadError(f'accounts must be a list of 1 to {conf.MAX_ACCOUNTS}')
    rows = []
    for account in accounts:
        _keys(account, ACCOUNT_KEYS, 'An account')
        allowed = account['zones_allowed']
        rows.append({
            'id': _uuid(account['id'], 'account.id'),
            'name': _text(account['name'], 255, 'account.name') or 'Unnamed account',
            'origin': _one_of(account['origin'], ORIGINS, 'account.origin'),
            'country': _text(account['country'], 100, 'account.country'),
            'owner_name': _text(account['owner_name'], 100, 'account.owner_name'),
            'owner_email': _text(account['owner_email'], 254, 'account.owner_email'),
            'signed_up_at': _time(account['signed_up_at'], 'account.signed_up_at'),
            'state': _one_of(account['state'], STATES, 'account.state'),
            'plan': _one_of(account['plan'], PLANS, 'account.plan'),
            'starts_on': _day(account['starts_on'], 'account.starts_on'),
            'ends_on': _day(account['ends_on'], 'account.ends_on'),
            'music_stops_on': _day(account['music_stops_on'], 'account.music_stops_on'),
            'renews': _yes_or_no(account['renews'], 'account.renews'),
            'zones_allowed': None if allowed is None else _number(allowed, 'account.zones_allowed', 0, 1_000_000),
            'zones': _zones(account['zones'], 'account.zones'),
        })
    if len({row['id'] for row in rows}) != len(rows):
        raise PayloadError('An account is listed twice')
    return run, rows

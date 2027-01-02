"""Hands differences and new sign-ups over as cases. Who gets them is decided by the rules under Case routing:

- a difference goes to the topic "Renewal", at the client;
- a new sign-up goes to the topic "Self sign-up", at our own company record, because it is no client yet.

A difference is handed over once. It comes back only when a date or number changes, when it becomes more
urgent, or when it was solved and returns. A case is closed by itself when both systems agree or the sign-up has been linked to a client.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.utils import timezone

from beat_breeze_link import compare, conf
from beat_breeze_link.changes import day, plan_words
from beat_breeze_link.models import BeatBreezeAccount
from case_routing import policy
from case_routing.models import RoutedCase
from case_routing.services import CaseError, CaseSource, open_or_update_case, resolve_case

logger = logging.getLogger(__name__)
DIFFERENCE, SIGN_UP = 'beat-breeze-difference:', 'beat-breeze-signup:'
PRIORITY = {compare.HIGH: 'high', compare.MEDIUM: 'medium', compare.LOW: 'low'}
SIGN_UP_DAYS = 14
ADVICE = ('Check which side is right. To keep the music playing, the date has to be changed in Beat Breeze too; '
          'nothing changes by itself.')


def page_link() -> str:
    return f'{policy.link_base()}/beat-breeze' if policy.link_base() else ''


def _hand_over_difference(actor, account, side, found) -> bool:
    company = side.main.company if side.main else side.companies[0]
    opened = False
    for row in found:
        result = open_or_update_case(
            actor=actor, company=company, topic='renewal', subject='Beat Breeze and the CRM do not agree',
            summary=f'{row.text}\n\nBeat Breeze account: {account.name}\n{ADVICE}',
            source=CaseSource('beat_breeze', f'{account.pk}:{account.differs_since[row.kind]}:{row.kind}:{row.level}:'
                              f'{row.crm}:{row.beat_breeze}'[:500], page_link()),
            matter_key=f'{DIFFERENCE}{account.pk}', priority=PRIORITY[row.level], different_topic='same_matter')
        opened |= result.outcome in ('opened', 'updated')
    return opened


def _hand_over_sign_up(actor, company, account) -> None:
    row = {'plan': account.plan, 'state': account.state}
    contact = ', '.join(part for part in (account.owner_name, account.owner_email) if part) or 'not given'
    open_or_update_case(
        actor=actor, company=company, topic=policy.SELF_SIGNUP, subject=f'New self sign-up in Beat Breeze: {account.name}'[:200],
        summary=f'{account.name} signed up online on {day(timezone.localdate(account.signed_up_at))}.\n'
                f'Plan: {plan_words(row)}\nZones: {len(account.zones)}\nContact: {contact}\n\n'
                'On the Beat Breeze page, link the account to a client or create one. That closes this case.',
        source=CaseSource('beat_breeze', f'{account.pk}:signed_up', page_link()),
        matter_key=f'{SIGN_UP}{account.pk}', priority='low')


def _note_since(found) -> None:
    """Remembers when each difference began and forgets the solved ones."""
    now = timezone.now().isoformat(timespec='seconds')
    for account, _, diffs in found:
        since = {row.kind: account.differs_since.get(row.kind, now) for row in diffs}
        if since != account.differs_since:
            account.differs_since = since
            account.save(update_fields=['differs_since'])
    BeatBreezeAccount.objects.exclude(pk__in=[account.pk for account, _, _ in found]).exclude(
        differs_since={}).update(differs_since={})


def _close_settled(actor, prefix, still_open, note) -> None:
    rows = RoutedCase.objects.filter(matter_key__startswith=prefix).exclude(
        ticket__status__in=policy.CLOSED_STATUSES).select_related('ticket')
    for case in rows:
        if case.matter_key.removeprefix(prefix).partition('~')[0] not in still_open:
            resolve_case(case, actor=actor, note=note)


def update() -> None:
    """After a complete run. An error here never fails the sync; the next run tries again."""
    if not conf.cases_enabled() or not policy.routing_enabled():
        return
    actor = conf.case_account()
    if actor is None:
        logger.warning('beat_breeze_link: BEAT_BREEZE_CASE_USERNAME names no active account; no cases are opened')
        return
    linked = list(BeatBreezeAccount.objects.filter(gone_at=None, links__isnull=False).distinct())
    sides = compare.crm_sides(linked)
    found = [(row, sides[row.pk], diffs) for row in linked if (diffs := compare.differences(row, sides[row.pk]))]
    found.sort(key=lambda item: (compare.LEVELS.index(item[2][0].level), item[0].ends_on is None, item[0].ends_on))
    _note_since(found)
    _close_settled(actor, DIFFERENCE, {str(row.pk) for row, _, _ in found},
                   'Beat Breeze and the CRM agree now, or the account is no longer linked.')
    opened = 0
    for account, side, diffs in found:
        if opened == conf.CASES_PER_RUN:
            break
        try:
            opened += _hand_over_difference(actor, account, side, diffs)
        except CaseError as error:
            logger.warning('beat_breeze_link: difference of account %s not handed over: %s', account.pk, error.code)

    waiting = list(BeatBreezeAccount.objects.filter(
        gone_at=None, links__isnull=True, events__kind='signed_up').distinct())
    _close_settled(actor, SIGN_UP, {str(row.pk) for row in waiting}, 'Linked to a client, or closed in Beat Breeze.')
    company = conf.own_company()
    if company is None:
        logger.warning('beat_breeze_link: BEAT_BREEZE_OWN_COMPANY_ID names no company; sign-ups open no cases')
        return
    since = timezone.now() - timedelta(days=SIGN_UP_DAYS)
    for account in waiting:
        if account.first_seen_at < since:
            continue
        try:
            _hand_over_sign_up(actor, company, account)
        except CaseError as error:
            logger.warning('beat_breeze_link: sign-up %s not handed over: %s', account.pk, error.code)

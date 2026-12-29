"""One case a day about the mail the reader did not pass on, for the owner of unclear matters.

It says why, when the mail was sent, in which of our mailboxes it is and how to find it: never its text,
subject or sender. When a message is deleted, its line goes (case_routing.purge). The case stands at our
own company record (MAIL_TO_CRM_SUMMARY_COMPANY_ID), because every case needs a company and nobody
knows the right one for this mail. Later runs of the day add to the same case. Each message is listed once; what does not fit is in the next summary.
"""
from __future__ import annotations

from collections import Counter

from django.utils import timezone

from agent_inbox.message_ids import canonical_message_id
from case_routing.models import RoutedCase
from case_routing.policy import UNCLEAR
from case_routing.purge import MAIL_SUMMARY
from case_routing.services import CaseSource, open_or_update_case
from mail_capture.models import MailMessage
from mail_to_crm import conf
from mail_to_crm.handover import mail_link
from mail_to_crm.models import MailReadState
from mail_to_crm.reading import MONEY_OR_CONTRACT

LISTED = 50
LENGTH = 15000  # of all lines together; a case takes 20,000 characters
OPEN_STATUSES = ('for_person', 'gave_up', 'too_old')
LIMIT = 'limit_'  # how the reason codes of mail over a limit begin
_OVER = 'From an unknown sender over the daily limit'
# Held back by a limit, and somebody has to know at once what it is about. These come first.
IMPORTANT = {
    'limit_contract': f'{_OVER}, about CANCELLING, RENEWING OR CHANGING A CONTRACT OR SERVICE',
    'limit_contract_and_money': f'{_OVER}, about CANCELLING, RENEWING OR CHANGING A CONTRACT OR SERVICE, AND ABOUT PRICES, '
                                'AN INVOICE OR A PAYMENT',
    'limit_not_sure': f'{_OVER}, and it is NOT CLEAR WHETHER IT IS ABOUT CANCELLING, PRICES OR CONTRACT TERMS',
    'limit_money': f'{_OVER}, about PRICES, NEW BUSINESS, AN INVOICE OR A PAYMENT',
}
WORDS = {
    **IMPORTANT,
    'limit_other': f'{_OVER}, about something else',
    'no_company': 'No company in the CRM fits',
    'several_companies': 'More than one company fits',
    'company_not_certain': 'The company is not certain',
    'sender_not_certain': 'The sender claims to be one of us, without proof',
    'forwarded': 'Forwarded mail',
    'too_long': 'Too long to be read',
    'no_message_id': 'Has no usable Message-ID',
    'dearer_than_daily_limit': 'Reading it would cost more than the daily limit',
}


def limit_code(cases) -> str:
    """The reason code for findings that a limit holds back. It keeps what must never be lost silently."""
    topics = {case.topic for case in cases}
    money = bool(topics & {'sales', 'finance'})
    if 'renewal' in topics:
        return 'limit_contract_and_money' if money else 'limit_contract'
    if any(case.summary.startswith(MONEY_OR_CONTRACT['unsure'][1]) for case in cases):
        return 'limit_not_sure'
    return 'limit_money' if money else 'limit_other'


def words_for(status, reason) -> str:
    if status == 'gave_up':
        return 'Reading it failed too often'
    if status == 'too_old':
        return f'Not read within {conf.max_age_days()} days'
    return WORDS.get(reason, 'Needs a person')


def _line(state) -> str:
    message = state.message
    sent = timezone.localtime(message.sent_at)
    boxes = sorted({copy.mailbox.email for copy in message.copies.all()} & conf.mailboxes())
    ref = '' if message.message_id_synthetic else canonical_message_id(message.rfc_message_id)
    where = f'in {", ".join(boxes)}' if boxes else 'in no mailbox that is still read'
    return (f'- {words_for(state.status, state.reason)}. Sent {sent.day} {sent:%b %Y, %H:%M}, {where}. '
            f'Message {message.pk}. {mail_link(ref) if ref else ""}').strip()


def _chosen(waiting) -> list:
    """(state, line) of the messages that fit into one summary, the important ones first."""
    states = list(waiting.filter(reason__in=IMPORTANT)[:LISTED])
    states += waiting.exclude(reason__in=IMPORTANT)[:LISTED - len(states)]
    # A deletion at this moment waits until the case is stored, so that it finds the line in there.
    there = set(MailMessage.objects.select_for_update().filter(pk__in=[state.pk for state in states])
                .order_by('pk').values_list('pk', flat=True))
    chosen, length = [], 0
    for state in states:
        if state.pk not in there:
            continue
        line = _line(state)
        length += len(line) + 1
        if length > LENGTH:
            break
        chosen.append((state, line))
    return chosen


def write_summary(user, run) -> bool:
    """Open or add to today's case when there is something to tell. Call it inside a transaction."""
    company = conf.summary_company()
    if company is None:
        return False
    # The filter on the message leaves out rows whose message is gone.
    waiting = MailReadState.objects.filter(
        status__in=OPEN_STATUSES, reported_at__isnull=True, message__sent_at__isnull=False,
    ).select_related('message').prefetch_related('message__copies__mailbox').order_by('checked_at', 'pk')
    important = waiting.filter(reason__in=IMPORTANT).exists()
    today = timezone.localdate()
    matter = f'{MAIL_SUMMARY}{today.isoformat()}'
    cases = RoutedCase.objects.filter(company_ref=company.pk, matter_key=matter)
    if not important and cases.exists() and not cases.filter(open_key__isnull=False).exists():
        return False  # today's case is closed already; the rest can wait until tomorrow
    chosen = _chosen(waiting)
    if not chosen:
        return False
    more = waiting.count() - len(chosen)
    counts = Counter(words_for(state.status, state.reason) for state, _ in chosen)
    parts = [
        'The mail reader did not pass on these emails. What they say is not in the CRM. Please open each one and do '
        'what it needs.',
        '\n'.join(f'{count} x {why}' for why, count in counts.items()),
        f'{more} more did not fit and follow in the next summary.' if more > 0 else '',
        '\n'.join(line for _, line in chosen),
        'A link finds the email only for somebody who is signed in to that mailbox.',
    ]
    result = open_or_update_case(
        actor=user, company=company, topic=UNCLEAR,
        subject=f'Emails the mail reader did not pass on, {today.day} {today:%b %Y}',
        summary='\n\n'.join(part for part in parts if part), source=CaseSource('agent', f'{matter}:{run.pk}'),
        matter_key=matter, priority='high' if important else 'medium', different_topic='same_matter')
    if result.outcome not in ('opened', 'updated'):
        return False
    MailReadState.objects.filter(pk__in=[state.pk for state, _ in chosen]).update(reported_at=timezone.now())
    return True

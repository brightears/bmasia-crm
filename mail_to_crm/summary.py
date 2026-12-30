"""One case a day about the mail the reader did not pass on, for the owner of unclear matters.

It says why, when the mail was sent, in which of our mailboxes it is and how to find it: never its text,
subject or sender. When a message is deleted, its line goes (case_routing.purge). The case stands at our
own company record (MAIL_TO_CRM_SUMMARY_COMPANY_ID), because every case needs a company and nobody
knows the right one for this mail. Later runs of the day add to the same case. Each message is listed once, and
again only when its reason becomes more important; what does not fit is in the next summary.

Mail without text that fits no company can be private or spam, so it is counted per mailbox. Of mail from
unknown addresses capture stores no message at all, only an entry per address with up to three subjects
(mail_capture.UnmatchedSender). These are counted once a day. An entry has a line of its own when a subject
is about cancelling, a contract, a price or an invoice, or when several companies share its domain.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta

from django.utils import timezone

from agent_inbox.message_ids import canonical_message_id
from case_routing.models import RoutedCase
from case_routing.policy import UNCLEAR
from case_routing.purge import MAIL_SUMMARY
from case_routing.services import CaseSource, open_or_update_case
from mail_capture.models import MailMessage, UnmatchedSender
from mail_to_crm import conf
from mail_to_crm.handover import mail_link
from mail_to_crm.models import MailReadRun, MailReadState
from mail_to_crm.reading import MONEY_OR_CONTRACT, NOT_ALL_READ
from mail_to_crm.screening import subject_code

LISTED = 50
LENGTH = 15000  # of all lines together; a case takes 20,000 characters
OPEN_STATUSES = ('for_person', 'gave_up', 'too_old')
LIMIT = 'limit_'  # how the reason codes of mail over a limit begin
COUNTED = 'no_text_no_company'  # mail with this reason is counted, not listed
SENDERS_LISTED = 20
SENDERS_CODE = 'unknown_senders_counted'  # on the run that counted them last
_STORED_ANYWAY = ('ambiguous', 'domain_match')  # the mail of these entries is stored as a message
_SENDER_WORDS = (
    'A subject about CANCELLING, RENEWING OR CHANGING A CONTRACT OR SERVICE, from an address that fits no company for certain',
    'A subject about PRICES, NEW BUSINESS, AN INVOICE OR A PAYMENT, from an address that fits no company for certain',
    'From an address whose domain several companies share',
)
_OVER = 'From a sender who is not known or not proven, over the daily limit'
# Somebody has to know at once what these are about. They come first.
IMPORTANT = {
    'no_text_contract': 'No text stored, and the subject is about CANCELLING, RENEWING OR CHANGING A CONTRACT OR SERVICE',
    'no_text_money': 'No text stored, and the subject is about PRICES, NEW BUSINESS, AN INVOICE OR A PAYMENT',
    'limit_contract': f'{_OVER}, about CANCELLING, RENEWING OR CHANGING A CONTRACT OR SERVICE',
    'limit_contract_and_money': f'{_OVER}, about CANCELLING, RENEWING OR CHANGING A CONTRACT OR SERVICE, AND ABOUT PRICES, '
                                'AN INVOICE OR A PAYMENT',
    'limit_not_sure': f'{_OVER}, and it is NOT CLEAR WHETHER IT IS ABOUT CANCELLING, PRICES OR CONTRACT TERMS',
    'limit_money': f'{_OVER}, about PRICES, NEW BUSINESS, AN INVOICE OR A PAYMENT',
}
WORDS = {
    **IMPORTANT,
    'limit_other': f'{_OVER}, about something else',
    'no_text': 'No text stored: an empty email, only an attachment, or its text was not kept',
    'no_text_several': 'No text stored. More than one company fits',
    'no_text_not_certain': 'No text stored. The company is not certain',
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
    doubts = (MONEY_OR_CONTRACT['unsure'][1], NOT_ALL_READ)
    if 'unclear' in topics or any(case.summary.startswith(doubts) for case in cases):
        return 'limit_not_sure'
    return 'limit_money' if money else 'limit_other'


def weight_of(reason) -> int:
    """How much a reason matters. A mail that was listed is listed again only when this grows."""
    return 2 if reason in IMPORTANT else 0 if reason == COUNTED else 1


def words_for(status, reason) -> str:
    if status == 'gave_up':
        return 'Reading it failed too often'
    if status == 'too_old' and not reason.startswith('no_text'):
        return f'Not read within {conf.max_age_days()} days'
    return WORDS.get(reason, 'Needs a person')


def _boxes(message) -> list:
    return sorted({copy.mailbox.email for copy in message.copies.all()} & conf.mailboxes())


def _line(state) -> str:
    message = state.message
    sent = timezone.localtime(message.sent_at)
    boxes = _boxes(message)
    ref = '' if message.message_id_synthetic else canonical_message_id(message.rfc_message_id)
    where = f'in {", ".join(boxes)}' if boxes else 'in no mailbox that is still read'
    return (f'- {words_for(state.status, state.reason)}. Sent {sent.day} {sent:%b %Y, %H:%M}, {where}. '
            f'Message {message.pk}. {mail_link(ref) if ref else ""}').strip()


def _chosen(waiting, room) -> list:
    """(state, line) of the messages that fit into ``room`` characters, the important ones first."""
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
        if length > room:
            break
        chosen.append((state, line))
    return chosen


@dataclass
class _Senders:
    """What there is to say about addresses that fit no company."""
    addresses: int = 0
    boxes: Counter = field(default_factory=Counter)  # mailbox -> how many addresses are only counted
    urgent: bool = False
    first: list = field(default_factory=list)  # lines about contracts and money
    last: list = field(default_factory=list)   # lines about shared domains
    left_out: int = 0


def _unknown_senders(run) -> _Senders:
    """The entries with new mail since they were last counted. Empty when that was today already.

    A line names the mailbox and the entry, never the address, the name or the subject."""
    found = _Senders()
    last = MailReadRun.objects.exclude(pk=run.pk).filter(codes__has_key=SENDERS_CODE).order_by('-started_at').first()
    if last is not None and timezone.localtime(last.started_at).date() == timezone.localdate():
        return found
    since = last.started_at if last is not None else timezone.now() - timedelta(days=conf.max_age_days())
    allowed, lines = conf.mailboxes(), []
    rows = UnmatchedSender.objects.filter(status='open', updated_at__gte=since).exclude(reason__in=_STORED_ANYWAY)
    for row in rows.order_by('first_seen', 'pk'):
        boxes = sorted(allowed & set(row.mailboxes or ()))
        if not boxes:
            continue
        found.addresses += 1
        shared = row.reason == 'shared_domain'
        if not shared:
            found.boxes.update(boxes)
        about = {subject_code(sample.get('s'), row.address) for sample in row.samples or ()
                 if isinstance(sample, dict) and sample.get('m') in allowed}
        place = 0 if 'contract' in about else 1 if 'money' in about else 2 if shared else None
        if place is not None:
            lines.append((place, f'- {_SENDER_WORDS[place]}. In {", ".join(boxes)}. '
                                 f'Entry {row.pk} in the list of unmatched senders.'))
    lines.sort(key=lambda one: one[0])
    found.urgent = any(place == 0 for place, _ in lines)
    found.left_out = max(0, len(lines) - SENDERS_LISTED)
    found.first = [line for place, line in lines[:SENDERS_LISTED] if place < 2]
    found.last = [line for place, line in lines[:SENDERS_LISTED] if place == 2]
    return found


def _count_lines(counts, one, many) -> str:
    return '\n'.join(f'{box}: {count} {one if count == 1 else many}' for box, count in sorted(counts.items()))


def write_summary(user, run) -> Counter:
    """Open or add to today's case when there is something to tell. Call it inside a transaction.

    Returns the codes for the run, or an empty Counter when nothing was written."""
    company = conf.summary_company()
    if company is None:
        return Counter()
    # The filter on the message leaves out rows whose message is gone.
    unreported = MailReadState.objects.filter(
        status__in=OPEN_STATUSES, reported_at__isnull=True, message__sent_at__isnull=False,
    ).select_related('message').prefetch_related('message__copies__mailbox').order_by('checked_at', 'pk')
    waiting, counted = unreported.exclude(reason=COUNTED), list(unreported.filter(reason=COUNTED))
    senders = _unknown_senders(run)
    important = senders.urgent or waiting.filter(reason__in=IMPORTANT).exists()
    today = timezone.localdate()
    matter = f'{MAIL_SUMMARY}{today.isoformat()}'
    cases = RoutedCase.objects.filter(company_ref=company.pk, matter_key=matter)
    if not important and cases.exists() and not cases.filter(open_key__isnull=False).exists():
        return Counter()  # today's case is closed already; the rest can wait until tomorrow
    chosen = _chosen(waiting, LENGTH - sum(len(line) + 1 for line in [*senders.first, *senders.last]))
    if not (chosen or counted or senders.addresses):
        return Counter()
    more = waiting.count() - len(chosen)
    lines = [*(line for state, line in chosen if state.reason in IMPORTANT), *senders.first,
             *(line for state, line in chosen if state.reason not in IMPORTANT), *senders.last]
    only_counted = Counter(box for state in counted for box in _boxes(state.message) or ['A mailbox that is no longer read'])
    counts = Counter(words_for(state.status, state.reason) for state, _ in chosen)
    parts = [
        'The mail reader did not pass on these emails. What they say is not in the CRM. Please open each one and do '
        'what it needs.' if lines else 'The mail reader has only the counts below to report.',
        '\n'.join(f'{count} x {why}' for why, count in counts.items()),
        f'{more} more did not fit and follow in the next summary.' if more > 0 else '',
        f'{senders.left_out} more entries in the list of unmatched senders need a look and are not named here.'
        if senders.left_out else '',
        '\n'.join(lines),
        'A link finds the email only for somebody who is signed in to that mailbox.' if chosen else '',
        'Emails without text that fit no company in the CRM. They can be private or spam, so they are only counted:\n'
        + _count_lines(only_counted, 'email', 'emails') if only_counted else '',
        'Addresses that fit no company in the CRM and have new mail since the last count. Their emails are not stored:\n'
        + _count_lines(senders.boxes, 'address', 'addresses') if senders.boxes else '',
    ]
    result = open_or_update_case(
        actor=user, company=company, topic=UNCLEAR,
        subject=f'Emails the mail reader did not pass on, {today.day} {today:%b %Y}',
        summary='\n\n'.join(part for part in parts if part), source=CaseSource('agent', f'{matter}:{run.pk}'),
        matter_key=matter, priority='high' if important else 'medium', different_topic='same_matter')
    if result.outcome not in ('opened', 'updated'):
        return Counter()
    told = {}
    for state in [*(state for state, _ in chosen), *counted]:
        told.setdefault(weight_of(state.reason), []).append(state.pk)
    for weight, pks in told.items():
        MailReadState.objects.filter(pk__in=pks).update(reported_at=timezone.now(), reported_weight=weight)
    codes = Counter({'daily_summary': 1})
    if senders.addresses:
        codes[SENDERS_CODE] = senders.addresses
    return codes

"""One case a day about the mail the reader did not pass on, for the owner of unclear matters.

It says why, when the mail was sent, in which of our mailboxes it is and how to find it: never its text,
subject or sender. When a message is deleted, its line goes (case_routing.purge). The case stands at our
own company record (MAIL_TO_CRM_SUMMARY_COMPANY_ID), because every case needs a company and nobody
knows the right one for this mail. Later runs of the day add to the same case. Each message is listed once, and
again only when its reason becomes more important; what does not fit is in the next summary.

Mail without text that fits no company can be private or spam, so it is counted per mailbox. Of mail from
unknown addresses capture stores no message at all, only an entry per address with up to three subjects
(mail_capture.UnmatchedSender). These are counted once a day. An entry has a line of its own when a subject
is about cancelling, a contract, a price or an invoice, or when several companies share its domain. A subject about
a contract is named in the next run, the others with the count. Each is named once.
"""
from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta

from django.db import transaction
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

logger = logging.getLogger(__name__)

LISTED = 50
LENGTH = 15000  # of all lines together; a case takes 20,000 characters
OPEN_STATUSES = ('for_person', 'gave_up', 'too_old')
LIMIT = 'limit_'  # how the reason codes of mail over a limit begin
ATTACHMENT = 'attachment'  # how the reason codes of mail with a letter in an attachment begin (screening.attachment_code)
COUNTED = 'no_text_no_company'  # mail with this reason is counted, not listed
SENDERS_LISTED = 20
SENDERS_OLDEST = 5  # one place in so many goes to the oldest entries of each kind, or steady spam would hide them for good
SENDERS_CODE = 'unknown_senders_counted'  # on the run that counted them last
FORGOTTEN_CODE = 'too_old_failed_named'  # on the run that named the messages in runner._too_old it cannot remember
FORGOTTEN_LISTED = 20
_STORED_ANYWAY = ('ambiguous', 'domain_match')  # the mail of these entries is stored as a message
_SENDER_WORDS = (
    'A subject about CANCELLING, RENEWING OR CHANGING A CONTRACT OR SERVICE, from an address that fits no company for certain',
    'A subject about PRICES, NEW BUSINESS, AN INVOICE OR A PAYMENT, from an address that fits no company for certain',
    'From an address whose domain several companies share',
)
_OVER = 'From a sender who is not known or not proven, over the daily limit'
_IN_ATTACHMENT = 'What it says is probably in an attachment, which nobody has read'
# Somebody has to know at once what these are about. They come first, and before all others those about a contract.
IMPORTANT = {
    'no_text_contract': 'No text stored, and the subject is about CANCELLING, RENEWING OR CHANGING A CONTRACT OR SERVICE',
    'no_text_money': 'No text stored, and the subject is about PRICES, NEW BUSINESS, AN INVOICE OR A PAYMENT',
    'limit_contract': f'{_OVER}, about CANCELLING, RENEWING OR CHANGING A CONTRACT OR SERVICE',
    'limit_contract_and_money': f'{_OVER}, about CANCELLING, RENEWING OR CHANGING A CONTRACT OR SERVICE, AND ABOUT PRICES, '
                                'AN INVOICE OR A PAYMENT',
    'attachment_contract': f'{_IN_ATTACHMENT}; its name is about CANCELLING, RENEWING OR CHANGING A CONTRACT OR SERVICE',
    'attachment_money': f'{_IN_ATTACHMENT}; its name is about PRICES, NEW BUSINESS, AN INVOICE OR A PAYMENT',
    'limit_attachment_contract': f'{_OVER}, and the name of an attachment, which nobody has read, is about CANCELLING, '
                                 'RENEWING OR CHANGING A CONTRACT OR SERVICE',
    'limit_not_sure': f'{_OVER}, and it is NOT CLEAR WHETHER IT IS ABOUT CANCELLING, PRICES OR CONTRACT TERMS',
    'limit_money': f'{_OVER}, about PRICES, NEW BUSINESS, AN INVOICE OR A PAYMENT',
}
CONTRACT = [reason for reason in IMPORTANT if 'contract' in reason]
WORDS = {
    **IMPORTANT,
    ATTACHMENT: _IN_ATTACHMENT,
    'limit_other': f'{_OVER}, about something else',
    'no_text': 'No text stored: an empty email, only an attachment, or its text was not kept',
    'no_text_several': 'No text stored. More than one company fits',
    'no_text_not_certain': 'No text stored. The company is not certain',
    'text_expired': 'Its text was deleted because of its age before the mail reader read it',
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
    return 3 if reason in CONTRACT else 2 if reason in IMPORTANT else 0 if reason == COUNTED else 1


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


def _safe_line(state) -> tuple:
    """(line, whether it had to do without the details), so that one message never costs the others their summary."""
    try:
        return _line(state), False
    except Exception as error:
        logger.error('mail_to_crm: the line for message %s failed with %s', state.pk, type(error).__name__)
        return f'- {WORDS.get(state.reason, "Needs a person")}. Its details could not be shown. Message {state.pk}.', True


def _chosen(waiting, room, codes) -> list:
    """(state, line) of the messages that fit into ``room`` characters: contracts, other important ones, the rest."""
    states = list(waiting.filter(reason__in=CONTRACT)[:LISTED])
    states += waiting.filter(reason__in=IMPORTANT).exclude(reason__in=CONTRACT)[:LISTED - len(states)]
    states += waiting.exclude(reason__in=IMPORTANT)[:LISTED - len(states)]
    # A deletion at this moment waits until the case is stored, so that it finds the line in there.
    there = set(MailMessage.objects.select_for_update().filter(pk__in=[state.pk for state in states])
                .order_by('pk').values_list('pk', flat=True))
    chosen, length = [], 0
    for state in states:
        if state.pk not in there:
            continue
        line, failed = _safe_line(state)
        length += len(line) + 1
        if length > room:
            break
        chosen.append((state, line))
        if failed:
            codes['summary_line_failed'] += 1
    return chosen


@dataclass
class _Senders:
    """What there is to say about addresses that fit no company."""
    counting: bool = False  # whether this is the count of the day
    addresses: int = 0
    boxes: Counter = field(default_factory=Counter)  # mailbox -> how many addresses are only counted
    urgent: bool = False
    first: list = field(default_factory=list)  # lines about contracts and money
    last: list = field(default_factory=list)   # lines about shared domains
    named: list = field(default_factory=list)  # (entry, message keys) behind those lines
    left_out: int = 0


def _pairs(row) -> list:
    """(message key, mailbox) of the mail this entry stands for, the last one captured at the end."""
    return [pair for pair in row.message_keys or () if isinstance(pair, list) and len(pair) == 2]


def _not_named_yet(row, allowed) -> tuple:
    """(kinds of subjects no summary has named, whether the newest mail came after the last time, the keys of all that)."""
    samples = [one for one in row.samples or () if isinstance(one, dict)]
    told = {one.get('k') for one in samples if one.get('told')}
    new = [one for one in samples if not one.get('told') and one.get('m') in allowed]
    keys = [key for key, box in _pairs(row) if box in allowed]
    later = keys[max((place + 1 for place, key in enumerate(keys) if key in told), default=0):]
    return ({subject_code(one.get('s'), row.address) for one in new}, bool(later),
            {one.get('k') for one in new} | set(later[-1:]))


def _unknown_senders(run) -> _Senders:
    """The entries whose mail no summary has named yet: contracts in every run, the rest and the counts once a day.

    What does not fit stays unnamed and is there again next time. A line names the mailbox and the entry, never the
    address, the name or the subject."""
    last = MailReadRun.objects.exclude(pk=run.pk).filter(codes__has_key=SENDERS_CODE).order_by('-started_at').first()
    found = _Senders(counting=last is None or timezone.localtime(last.started_at).date() != timezone.localdate())
    since = last.started_at if last is not None else timezone.now() - timedelta(days=conf.max_age_days())
    allowed, lines = conf.mailboxes(), []
    # The newest first; the sort below keeps that order within each kind.
    for row in UnmatchedSender.objects.filter(status='open').exclude(reason__in=_STORED_ANYWAY).order_by('-last_seen', 'pk'):
        boxes = sorted(allowed & set(row.mailboxes or ()))
        if not boxes:
            continue
        shared = row.reason == 'shared_domain'
        if found.counting and row.updated_at >= since:
            found.addresses += 1
            if not shared:
                found.boxes.update(boxes)
        about, later, keys = _not_named_yet(row, allowed)
        place = 0 if 'contract' in about else 1 if 'money' in about else 2 if shared and later else None
        if place == 0 or place is not None and found.counting:
            lines.append((place, f'- {_SENDER_WORDS[place]}. In {", ".join(boxes)}. '
                                 f'Entry {row.pk} in the list of unmatched senders.', (row.pk, keys)))
    lines.sort(key=lambda one: one[0])
    found.left_out = max(0, len(lines) - SENDERS_LISTED)
    if found.left_out:
        kinds = [[line for line in lines if line[0] == place] for place in range(3)]
        oldest = [line for kind in kinds for line in kind[::-1][:SENDERS_LISTED // SENDERS_OLDEST]]
        newest = [line for line in lines if line not in oldest][:SENDERS_LISTED - len(oldest)]
        lines = [line for line in lines if line in oldest or line in newest]
    found.urgent = any(place == 0 for place, *_ in lines)
    found.first = [line for place, line, _ in lines if place < 2]
    found.last = [line for place, line, _ in lines if place == 2]
    found.named = [named for *_, named in lines]
    return found


def remember_named(named) -> int:
    """Mark in the entries which mail a summary has named. Returns how many could not be marked.

    Call it when the summary is stored, outside its transaction. Capture and purge lock messages and entries in either
    order, so nothing here may hold a lock on both, nor on two entries. An entry without its mark is named once more."""
    failed = 0
    for pk, keys in named:
        try:
            with transaction.atomic():
                _mark(pk, keys)
        except Exception as error:
            logger.error('mail_to_crm: entry %s could not be marked as named: %s', pk, type(error).__name__)
            failed += 1
    return failed


def _mark(pk, keys):
    """``update`` leaves updated_at alone: this is no new mail. Mail that came meanwhile is not in ``keys``."""
    for row in UnmatchedSender.objects.select_for_update().filter(pk=pk):
        samples = [{**one, 'told': True} if one.get('k') in keys else one for one in row.samples or () if isinstance(one, dict)]
        # Mail whose subject is not kept gets a mark without a subject; an older one of these is not needed any more.
        there = {one.get('k') for one in samples}
        bare = [{'k': key, 'm': box, 'told': True} for key, box in _pairs(row) if key in keys - there]
        if bare:
            samples = [one for one in samples if 's' in one] + bare[-1:]
        UnmatchedSender.objects.filter(pk=row.pk).update(samples=samples)


def _count_lines(counts, one, many) -> str:
    return '\n'.join(f'{box}: {count} {one if count == 1 else many}' for box, count in sorted(counts.items()))


def _forgotten_lines(run, forgotten) -> list:
    """Lines for the messages that are tried again in every run without success. Once a day."""
    last = MailReadRun.objects.exclude(pk=run.pk).filter(codes__has_key=FORGOTTEN_CODE).order_by('-started_at').first()
    if not forgotten or last is not None and timezone.localtime(last.started_at).date() == timezone.localdate():
        return []
    more = len(forgotten) - FORGOTTEN_LISTED
    return [f'- Not read in time, and the CRM could not store that. Message {pk}.' for pk in forgotten[:FORGOTTEN_LISTED]] + (
        [f'- {more} more like these.'] if more > 0 else [])


def write_summary(user, run, forgotten=()) -> tuple:
    """Open or add to today's case when there is something to tell. Call it inside a transaction.

    ``forgotten``: IDs of messages that grew too old and could not be remembered (runner._too_old).
    Returns the codes for the run and what remember_named has to mark; both are empty when nothing was written."""
    company = conf.summary_company()
    if company is None:
        return Counter(), []
    # The filter on the message leaves out rows whose message is gone.
    unreported = MailReadState.objects.filter(
        status__in=OPEN_STATUSES, reported_at__isnull=True, message__sent_at__isnull=False,
    ).select_related('message').prefetch_related('message__copies__mailbox').order_by('checked_at', 'pk')
    waiting, counted = unreported.exclude(reason=COUNTED), list(unreported.filter(reason=COUNTED))
    senders, forgotten, codes = _unknown_senders(run), _forgotten_lines(run, forgotten), Counter()
    important = senders.urgent or waiting.filter(reason__in=IMPORTANT).exists()
    today = timezone.localdate()
    matter = f'{MAIL_SUMMARY}{today.isoformat()}'
    cases = RoutedCase.objects.filter(company_ref=company.pk, matter_key=matter)
    if not important and cases.exists() and not cases.filter(open_key__isnull=False).exists():
        return Counter(), []  # today's case is closed already; the rest can wait until tomorrow
    chosen = _chosen(waiting, LENGTH - sum(len(line) + 1 for line in [*senders.first, *senders.last, *forgotten]), codes)
    if not (chosen or counted or senders.addresses or senders.named or forgotten):
        return Counter(), []
    more = waiting.count() - len(chosen)
    lines = [*(line for state, line in chosen if state.reason in IMPORTANT), *senders.first,
             *(line for state, line in chosen if state.reason not in IMPORTANT), *senders.last, *forgotten]
    only_counted = Counter(box for state in counted for box in _boxes(state.message) or ['A mailbox that is no longer read'])
    counts = Counter(words_for(state.status, state.reason) for state, _ in chosen)
    parts = [
        'The mail reader did not pass on these emails. What they say is not in the CRM. Please open each one and do '
        'what it needs.' if lines else 'The mail reader has only the counts below to report.',
        '\n'.join(f'{count} x {why}' for why, count in counts.items()),
        f'{more} more did not fit and follow in the next summary.' if more > 0 else '',
        f'{senders.left_out} more entries in the list of unmatched senders need a look. They follow in the next summary.'
        if senders.left_out else '',
        '\n'.join(lines),
        'A link finds the email only for somebody who is signed in to that mailbox.' if chosen else '',
        "An entry is in the CRM's admin pages, for superusers: /admin/mail_capture/unmatchedsender/ and then its ID."
        if senders.named else '',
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
        return Counter(), []
    told = {}
    for state in [*(state for state, _ in chosen), *counted]:
        told.setdefault(weight_of(state.reason), []).append(state.pk)
    for weight, pks in told.items():
        MailReadState.objects.filter(pk__in=pks).update(reported_at=timezone.now(), reported_weight=weight)
    codes['daily_summary'] = 1
    if senders.counting and (senders.addresses or senders.named):
        codes[SENDERS_CODE] = senders.addresses
    if forgotten:
        codes[FORGOTTEN_CODE] = 1
    return codes, senders.named

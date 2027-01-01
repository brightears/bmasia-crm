"""Passes the checked findings of one message on: changes to agent_inbox, work to case_routing.

Nothing is decided or applied here. ``hand_over`` runs inside the caller's transaction, one per
message, so a message is passed on completely or not at all.
"""
from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass, field
from urllib.parse import quote as url_quote

from django.db.models import Q
from django.utils import timezone

from agent_inbox.activities import record_activity
from agent_inbox.message_ids import canonical_message_id
from agent_inbox.models import PARTICIPANTS_MAX
from agent_inbox.submit import APPLIED, WAITING, submit_change
from agent_inbox.validation import ServiceError
from case_routing.models import CaseEvidence, RoutedCase
from case_routing.policy import CLIENT_REQUEST, UNCLEAR
from case_routing.purge import second_ref
from case_routing.services import CaseError, CaseSource, lock_company, open_or_update_case, source_hash
from mail_capture.models import MailboxCopy, MailMessage
from mail_capture.parse import match_key
from mail_to_crm.reading import PROMPT_VERSION, URGENCIES, clean

# What every CRM account can read about the case; what the mail says stands in the case itself.
SUBJECTS = {
    'technical': 'Email about a technical problem',
    'music_design': 'Email about the music',
    'soundtrack': 'Email about Soundtrack',
    'beat_breeze': 'Email about Beat Breeze',
    'renewal': 'Email about the contract or renewal',
    'sales': 'Email about new business or prices',
    'finance': 'Email about an invoice or payment',
    'unclear': 'Email that needs somebody to look at it',
}
_WEIGHT = ('renewal', 'finance', 'sales', 'technical', 'soundtrack', 'beat_breeze', 'music_design', 'unclear')
_SWITCHED_OFF_OR_FULL = frozenset({'daily_cap', 'not_enabled', 'not_an_agent_account', 'not_authenticated'})


class HandoverStopped(Exception):
    """Nothing of this message may stay stored. ``kind`` says what happens to it.

    'stop'   the next message would fail as well: the run ends, no attempt is counted
    'retry'  this message is tried again later, up to the maximum number of attempts
    'final'  this message is never read again
    """

    def __init__(self, kind, code):
        super().__init__(code)
        self.kind, self.code = kind, code


@dataclass
class Passed:
    counts: Counter = field(default_factory=Counter)  # names of the counters on MailReadRun
    codes: Counter = field(default_factory=Counter)
    reason: str = ''


def mail_link(message_id) -> str:
    """Finds the message in the reader's own mailbox; it opens nothing for somebody who does not have it."""
    link = f'https://mail.google.com/mail/#search/rfc822msgid%3A{url_quote(message_id, safe="")}'
    return link if len(link) <= 500 else ''


# ------------------------------------------------------------------ one matter for both who read client mail
#
# The client-care agent (crm_app/cara_cases.py) names a matter by mailbox and Gmail thread, because its email may not be
# captured yet; the reader names it by conversation. Each also gives the names the other one would have used.


def thread_matter(mailbox, thread_id) -> str:
    """A Gmail thread ID counts only within its mailbox. Hashed, so that no address stands in the key."""
    return 'gmail-thread:' + hashlib.sha256(f'{mailbox.lower()}\x1f{thread_id}'.encode()).hexdigest()


def conversation_matter(conversation_id) -> str:
    return f'mail:{conversation_id}'


def matters_of_thread(company_id, mailbox, thread_id, ref) -> list:
    """What the reader calls this thread, as far as its mail is captured, and what the agent called other threads
    of the same conversation: Gmail can split one."""
    rows = MailMessage.objects.filter(
        Q(copies__mailbox__email=mailbox.lower(), copies__gmail_thread_id=thread_id) | Q(rfc_message_id=ref))
    return [name for pk in rows.order_by('conversation_id').values_list('conversation_id', flat=True).distinct()
            for name in (conversation_matter(pk), *matters_of_requests(company_id, pk))]


def matters_of_requests(company_id, conversation_id) -> list:
    """What the client-care agent calls this conversation: its threads, and the cases its emails stand on as a request."""
    copies = MailboxCopy.objects.filter(message__conversation=conversation_id).exclude(gmail_thread_id='')
    threads = {thread_matter(*row) for row in copies.values_list('mailbox__email', 'gmail_thread_id')}
    refs = [canonical_message_id(ref) for ref in
            MailMessage.objects.filter(conversation=conversation_id).values_list('rfc_message_id', flat=True)]
    keys = [source_hash(company_id, 'gmail', name) for ref in refs if ref
            for name in (ref, second_ref(ref, CLIENT_REQUEST))]
    cases = RoutedCase.objects.filter(evidence__source_key__in=keys, evidence__topic=CLIENT_REQUEST)
    return sorted(threads | set(cases.values_list('matter_key', flat=True)))


def _sender_contact(message, company):
    if message.direction != 'inbound':
        return None
    key = match_key(message.from_address)
    return next((row for row in company.contacts.order_by('pk') if match_key(row.email) == key), None)


def _record(user, message, company, contact, screened, ref):
    people = [{'name': clean(row.display_name, 200), 'address': row.address,
               'role': row.role if row.role in ('from', 'to', 'cc') else 'other'} for row in message.participants.all()]
    activity, _ = record_activity(user, {
        'idempotency_key': f'mail_to_crm:{message.pk}',
        'company_id': str(company.pk),
        'contact_id': str(contact.pk) if contact else None,
        'kind': 'email',
        'direction': message.direction,
        'occurred_at': message.sent_at.isoformat(),
        'summary': clean(message.subject, 300) or 'Email without a subject',
        'body': screened.text,
        'participants': people[:PARTICIPANTS_MAX],
        'source_system': 'gmail',
        'source_ref': ref,
        'source_url': mail_link(ref),
        'restricted': True,  # people read it; agent accounts do not
    }, via='job')
    return activity


def _pass_changes(user, company, activity, changes, model, passed):
    for change in changes:
        body = {
            'kind': change.kind, 'target_collection': change.collection, 'company_id': str(company.pk),
            'patch': dict(change.patch), 'evidence_quote': change.quote, 'activity_id': str(activity.pk),
            'proposer_kind': 'ai', 'model': model, 'prompt_version': PROMPT_VERSION, 'rationale': 'Read in an email by AI.',
        }
        if change.click_because:
            body['click_because'] = change.click_because
        if change.target_id:
            body['target_id'] = change.target_id
        outcome = submit_change(user, body)
        if outcome.code == 'source_redacted':
            raise HandoverStopped('final', outcome.code)
        if outcome.code in _SWITCHED_OFF_OR_FULL:
            raise HandoverStopped('stop', outcome.code)
        passed.counts[{APPLIED: 'changes_applied', WAITING: 'changes_waiting'}.get(outcome.outcome, 'changes_refused')] += 1
        if outcome.code:
            passed.codes[outcome.code] += 1


def _by_topic(cases):
    topics = {}
    for case in cases:
        topics.setdefault(case.topic, []).append(case)
    return sorted(topics.items())


def _as_one(cases):
    """Everything in one case, under the topic that weighs most. For senders who are not both known and proven."""
    cases = sorted(cases, key=lambda case: _WEIGHT.index(case.topic))
    return [(cases[0].topic, cases)]


def _topic_before(company, ref):
    """The topic under which this email itself stands on a case, or None."""
    return CaseEvidence.objects.filter(
        source_key=source_hash(company.pk, 'gmail', ref)).values_list('topic', flat=True).first()


def _pass_cases(user, message, company, contact, screened, cases, ref, passed):
    if not cases:
        return
    try:
        lock_company(company.pk)  # the client-care agent may be storing the same mail
    except CaseError as error:
        raise HandoverStopped('retry', f'case_{error.code}') from None
    sent = timezone.localtime(message.sent_at)
    intro = f'Read by AI in an email of {sent.day} {sent:%b %Y}. Check the email before you act on it.'
    if not screened.known_sender:
        intro += ' The sender is not known in the CRM at this company.'
    if not screened.proven:
        intro += ' It is not proven that the email comes from the address it names as its sender.'
    groups = _by_topic(cases) if screened.known_sender and screened.proven else _as_one(cases)
    before, others = _topic_before(company, ref), matters_of_requests(company.pk, message.conversation_id)
    for place, (topic, found) in enumerate(groups):
        def open_with(source_ref):
            return open_or_update_case(
                actor=user, company=company, topic=topic, subject=SUBJECTS[topic],
                summary='\n\n'.join([intro, *(case.summary for case in found)]),
                source=CaseSource('gmail', source_ref, mail_link(ref), next((case.quote for case in found if case.quote), ''),
                                  message.sent_at),
                matter_key=conversation_matter(message.conversation_id), also_known_as=others, contact=contact,
                priority=max((case.urgency for case in found), key=URGENCIES.index), different_topic='new_case')

        try:
            try:
                result = open_with(second_ref(ref, topic) if place else ref)
            except CaseError as error:
                if error.code != 'source_used_for_other_matter' or place:
                    raise
                result = open_with(second_ref(ref, topic))
            else:
                if (not place and before != topic and before in (UNCLEAR, CLIENT_REQUEST)
                        and result.outcome in ('replayed', 'already_resolved')):
                    # The mail stood on a case when nobody knew yet what it is about, or as a request. Now it is read.
                    result = open_with(second_ref(ref, topic))
        except CaseError as error:
            raise HandoverStopped('retry', f'case_{error.code}') from None
        if result.outcome == 'disabled':
            raise HandoverStopped('stop', 'cases_not_enabled')
        if result.outcome in ('opened', 'updated'):
            passed.counts[f'cases_{result.outcome}'] += 1
        else:
            passed.codes[f'case_{result.outcome}'] += 1


def hand_over(user, message, company, screened, findings, model) -> Passed:
    """Store the message as evidence and pass its findings on. Raises HandoverStopped."""
    passed = Passed()
    if not findings.changes and not findings.cases:
        return Passed(reason='no_findings')
    ref = canonical_message_id(message.rfc_message_id)
    contact = _sender_contact(message, company)
    activity = None
    try:
        activity = _record(user, message, company, contact, screened, ref)
    except ServiceError as error:
        if error.code == 'source_redacted':
            raise HandoverStopped('final', error.code) from None
        if error.code in _SWITCHED_OFF_OR_FULL:
            raise HandoverStopped('stop', error.code) from None
        if error.code != 'source_already_recorded':
            raise HandoverStopped('retry', f'record_{error.code}') from None
        # Somebody else's copy of the mail is no evidence for a change; the work in it still counts.
        passed.codes[error.code] += 1
        if findings.changes:
            passed.reason = 'changes_not_passed_on'
    if activity is not None:
        _pass_changes(user, company, activity, findings.changes, model, passed)
    _pass_cases(user, message, company, contact, screened, findings.cases, ref, passed)
    return passed

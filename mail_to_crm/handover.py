"""Passes the checked findings of one message on: changes to agent_inbox, work to case_routing.

Nothing is decided or applied here. ``hand_over`` runs inside the caller's transaction, one per
message, so a message is passed on completely or not at all.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from urllib.parse import quote as url_quote

from django.utils import timezone

from agent_inbox.activities import record_activity
from agent_inbox.message_ids import canonical_message_id
from agent_inbox.models import PARTICIPANTS_MAX
from agent_inbox.submit import APPLIED, WAITING, submit_change
from agent_inbox.validation import ServiceError
from case_routing.models import CaseEvidence
from case_routing.policy import UNCLEAR
from case_routing.services import CaseError, CaseSource, open_or_update_case, source_hash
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


def _was_unclear(company, ref):
    return CaseEvidence.objects.filter(source_key=source_hash(company.pk, 'gmail', ref), topic=UNCLEAR).exists()


def _pass_cases(user, message, company, contact, screened, cases, ref, passed):
    sent = timezone.localtime(message.sent_at)
    intro = f'Read by AI in an email of {sent.day} {sent:%b %Y}. Check the email before you act on it.'
    if not screened.known_sender:
        intro += ' The sender is not known in the CRM at this company.'
    if not screened.proven:
        intro += ' It is not proven that the email comes from the address it names as its sender.'
    groups = _by_topic(cases) if (screened.known_sender and screened.proven) or not cases else _as_one(cases)
    for place, (topic, found) in enumerate(groups):
        def open_with(source_ref):
            return open_or_update_case(
                actor=user, company=company, topic=topic, subject=SUBJECTS[topic],
                summary='\n\n'.join([intro, *(case.summary for case in found)]),
                source=CaseSource('gmail', source_ref, mail_link(ref), next((case.quote for case in found if case.quote), ''),
                                  message.sent_at),
                matter_key=f'mail:{message.conversation_id}', contact=contact,
                priority=max((case.urgency for case in found), key=URGENCIES.index), different_topic='new_case')

        try:
            try:
                result = open_with(f'{ref}#{topic}' if place else ref)
            except CaseError as error:
                if error.code != 'source_used_for_other_matter' or place:
                    raise
                result = open_with(f'{ref}#{topic}')
            else:
                if (not place and topic != UNCLEAR and result.outcome in ('replayed', 'already_resolved')
                        and _was_unclear(company, ref)):
                    # The mail stood on a case when nobody knew yet what it is about. Now somebody does.
                    result = open_with(f'{ref}#{topic}')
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

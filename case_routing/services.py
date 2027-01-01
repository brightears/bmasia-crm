"""The stable interface for server code: open, update, note, hand over and resolve cases.

These functions trust their caller and do not ask who holds the case; the MCP tools do
(case_routing/mcp_tools.py). Nothing here sends a message. While CASE_ROUTING_ENABLED is
off every function changes nothing and answers with the outcome 'disabled'.

A case may describe a cancellation or a price question; it never changes a contract, an
amount or any record other than its own ticket.
"""
from __future__ import annotations

import hashlib
import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from case_routing import policy
from case_routing.models import SOURCE_CHOICES, CaseEvidence, RoutedCase
from case_routing.notifications import is_answered
from case_routing.routing import NoOwner, fallback_rule, route
from crm_app.models import AuditLog, Company, Contact, Ticket, TicketComment, Zone

logger = logging.getLogger(__name__)

PRIORITIES = ('low', 'medium', 'high', 'urgent')
SOURCES = frozenset(value for value, _ in SOURCE_CHOICES)
_CONTROL = re.compile(r'[\x00-\x08\x0b-\x1f\x7f\u2028\u2029]')
_ATTEMPTS = 6  # a ticket number or a matter taken by another writer in the same moment


# What the plain ticket says. Every CRM account can read a ticket, agents included, so the finding
# itself is kept with the case, where only people and the holder read it.
DESCRIPTION = ('<p>This ticket was opened from a finding. What was found and where it comes from is under '
               '“Case” on this page.</p>')
DIFFERENT_TOPIC = ('', 'same_matter', 'new_case')
_KIN = '~'  # joins a matter and a topic when one thread holds several cases
SAME_MATTER = 'If this is the same matter, nothing more is needed'


class CaseError(ValueError):
    """A refused request: ``code`` for programs, ``detail`` in plain words, ``case`` if one is meant."""

    def __init__(self, code, detail, case=None):
        super().__init__(detail)
        self.code, self.detail, self.case = code, detail, case


@dataclass(frozen=True)
class CaseSource:
    """Where a finding was seen. ``ref`` identifies it in its system, for email the Message-ID.

    One source belongs to one matter per company. When one email holds two separate matters, open
    a case for each and add ``#`` and a word to the ref of the second: ``<message-id>#renewal``.
    A Message-ID may come with or without its angle brackets.
    """
    system: str
    ref: str
    url: str = ''
    quote: str = ''
    occurred_at: datetime | None = None


@dataclass(frozen=True)
class CaseResult:
    """``outcome``: opened, updated, replayed, already_resolved, topic_differs, noted, handed_over,
    resolved, disabled. After topic_differs and disabled nothing was stored."""
    outcome: str
    case: RoutedCase | None = None

    @property
    def ticket(self):
        return self.case.ticket if self.case else None


DISABLED = CaseResult('disabled')


# ------------------------------------------------------------------ input


def _line(value, limit):
    text = ' '.join(_CONTROL.sub(' ', str(value or '')).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


def _text(value, limit=20000):
    return _CONTROL.sub('', str(value or '').replace('\r\n', '\n').replace('\r', '\n')).strip()[:limit]


def _hash(*parts):
    return hashlib.sha256('\x1f'.join(str(part) for part in parts).encode('utf-8')).hexdigest()


def matter_hash(company_id, matter_key):
    return _hash('matter', company_id, matter_key)


_MESSAGE_ID = re.compile(r'(?P<open><)?(?P<local>[^<>\s@]+)@(?P<domain>[^<>\s@#]+)(?(open)>)(?P<part>#.*)?')


def source_identity(system, ref):
    """The ref as it is compared. For email, two spellings of one Message-ID are the same: with or
    without angle brackets, and the domain in any case. The part before the @ is compared exactly."""
    ref = str(ref).strip()
    found = _MESSAGE_ID.fullmatch(ref) if system == 'gmail' else None
    return f"{found['local']}@{found['domain'].lower()}{found['part'] or ''}" if found else ref


def source_hash(company_id, system, ref):
    return _hash('source', company_id, system, source_identity(system, ref))


def _matter_of(key):
    """The matter as its caller named it, without the topic added for a second case in one thread."""
    matter, joined, topic = key.rpartition(_KIN)
    return matter if joined and topic in policy.TOPICS else key


def _checked_source(source):
    if not isinstance(source, CaseSource):
        raise CaseError('invalid', 'source must be a CaseSource.')
    ref = str(source.ref or '').strip()
    if source.system not in SOURCES:
        raise CaseError('invalid', f'The source system must be one of: {", ".join(sorted(SOURCES))}.')
    if not ref or len(ref) > 500 or _CONTROL.search(ref):
        raise CaseError('invalid', 'A case needs a source reference of 1 to 500 characters.')
    url = str(source.url or '').strip()
    if url:
        try:
            parts = urlsplit(url)
            usable = parts.scheme in ('http', 'https') and bool(parts.hostname) and not parts.username
        except ValueError:
            usable = False
        if not usable or len(url) > 500 or re.search(r'[\s\x00-\x1f]', url):
            raise CaseError('invalid', 'The source link must be a plain http(s) address of at most 500 characters.')
    if source.occurred_at is not None and (
            not isinstance(source.occurred_at, datetime) or timezone.is_naive(source.occurred_at)):
        raise CaseError('invalid', 'occurred_at must be a date and time with a timezone.')
    return CaseSource(source.system, ref, url, _line(source.quote, 500), source.occurred_at)


def _checked_actor(actor):
    if actor is None or not getattr(actor, 'pk', None) or not actor.is_active:
        raise CaseError('invalid', 'An active account is needed to work on cases.')
    return actor


def get_case(case) -> RoutedCase:
    """A RoutedCase from itself, its id, its ticket, the ticket's id or the ticket number."""
    if isinstance(case, RoutedCase):
        return case
    rows = RoutedCase.objects.select_related('ticket', 'ticket__company', 'agent', 'person')
    found = None
    if isinstance(case, Ticket):
        found = rows.filter(ticket=case).first()
    else:
        try:
            key = uuid.UUID(str(case))
        except ValueError:
            found = rows.filter(ticket__ticket_number=str(case).strip()).first()
        else:
            found = rows.filter(pk=key).first() or rows.filter(ticket_id=key).first()
    if found is None:
        raise CaseError('not_found', 'There is no such case.')
    return found


def _audit(actor, action, case, what, **extra):
    AuditLog.objects.create(
        user=actor, action=action, model_name='Ticket', record_id=str(case.ticket_id),
        additional_data={'timestamp': timezone.now().isoformat(), 'via': 'case_routing', 'case': what, **extra},
    )


def lock_company(company_id):
    """One writer at a time per company. PostgreSQL only; SQLite has a single writer anyway."""
    if not Company.objects.select_for_update(no_key=True, of=('self',)).filter(pk=company_id).exists():
        raise CaseError('not_found', 'There is no such company.')


def _locked(case):
    """The case, read again with its ticket while nobody else can change it."""
    ticket = Ticket.objects.select_for_update(no_key=True, of=('self',)).get(pk=case.ticket_id)
    fresh = RoutedCase.objects.select_for_update(of=('self',)).get(pk=case.pk)
    fresh.ticket = ticket
    return fresh


def is_open(case) -> bool:
    return case.ticket.status not in policy.CLOSED_STATUSES


# ------------------------------------------------------------------ open or update


def open_or_update_case(*, actor, company, topic, subject, summary, source, matter_key='', also_known_as=(),
                        idempotency_key='', priority='medium', contact=None, zone=None,
                        different_topic='') -> CaseResult:
    """Record a finding: a new open case, or one more piece of evidence on the open one.

    actor            the account recording it (a service or agent account).
    company          Company or its id; required.
    topic            one of policy.TOPICS. Use 'unclear' when in doubt.
    subject          one line, at most 200 characters. Every CRM account can read it.
    summary          plain text: what was found and what is needed. People and the holder read it.
    source           CaseSource.
    matter_key       names the matter, for example the email thread; two findings with the same
                     key belong to one case while it is open. Default: the source itself.
    also_known_as    other keys the same matter may have; an open case under one of them counts as well.
    idempotency_key  the same key always answers with the same case. Default: company and source.
    priority         low, medium, high or urgent. An update can raise it, never lower it.
    contact, zone    optional, of the same company.
    different_topic  what to do when the matter has an open case about another topic:
                     '' asks (outcome 'topic_differs'), 'same_matter' adds to that case,
                     'new_case' opens a second one. Ignored when there is no such case, and
                     when it is a client request (its topic now): that case takes every topic.
                     'same_matter' also confirms that a source recorded before is this matter.

    Outcomes: 'opened', 'updated', 'replayed' (this source is already on the case),
    'already_resolved' (this source belongs to a closed case; nothing is opened again) and
    'topic_differs' (nothing was stored; ``case`` is the open one: call again with
    different_topic). A new source for a matter whose case is closed opens a new case that points
    to the earlier one.

    Reading a source twice is safe: another matter name, or a clearer topic than 'unclear', is
    still the same finding.

    Raises CaseError. Codes: 'no_owner' when no rule names an active account;
    'source_used_for_other_matter' when this source was recorded under another topic (nothing more
    is needed if it is the same matter; add '#word' to its ref for a second one); 'busy' when too
    many writers got in the way (try again).
    """
    if not policy.routing_enabled():
        return DISABLED
    actor = _checked_actor(actor)
    if topic not in policy.TOPICS:
        raise CaseError('invalid', f'The topic must be one of: {", ".join(sorted(policy.TOPICS))}.')
    if priority not in PRIORITIES:
        raise CaseError('invalid', f'The priority must be one of: {", ".join(PRIORITIES)}.')
    if different_topic not in DIFFERENT_TOPIC:
        raise CaseError('invalid', 'different_topic can be same_matter or new_case, or left empty.')
    subject, summary = _line(subject, 200), _text(summary)
    if not subject or not summary:
        raise CaseError('invalid', 'A case needs a subject and a summary.')
    source = _checked_source(source)
    company_id = _record_id(company, Company, 'company')
    contact_id = _of_company(contact, Contact, company_id, 'contact')
    zone_id = _of_company(zone, Zone, company_id, 'zone')
    matter_key = str(matter_key or '').strip() or f'{source.system}:{_hash(source_identity(source.system, source.ref))}'
    if len(matter_key) > 200:
        raise CaseError('invalid', 'matter_key may have at most 200 characters.')
    source_key = source_hash(company_id, source.system, source.ref)
    idempotency_key = str(idempotency_key or '').strip() or f'source:{source_key}'
    if len(idempotency_key) > 200:
        raise CaseError('invalid', 'idempotency_key may have at most 200 characters.')
    finding = _Finding(actor, topic, summary, source, source_key, idempotency_key, priority)

    for _ in range(_ATTEMPTS):
        try:
            with transaction.atomic():
                lock_company(company_id)
                known = _by_source(finding, different_topic)
                if known:
                    return known
                case, same_topic = _open_case(company_id, [matter_key, *also_known_as], topic)
                if case is not None:
                    case = _locked(case)
                    if not is_open(case):  # closed while we waited, or without a signal
                        _refresh_keys(case)
                        continue
                if case is not None and not same_topic:
                    if not different_topic:
                        return CaseResult('topic_differs', get_case(case.pk))
                    if different_topic == 'new_case':
                        case, matter_key = None, f'{_matter_of(matter_key)}{_KIN}{topic}'
                if case is None:
                    return _create(company_id, contact_id, zone_id, subject, matter_key, also_known_as, finding)
                return _update(case, finding)
        except IntegrityError:  # another writer took the ticket number or the matter first
            logger.info('case_routing: a finding for company %s is tried again', company_id)
    raise CaseError('busy', 'Too many cases were being opened at the same moment. Nothing was stored; '
                            'try again.')


@dataclass(frozen=True)
class _Finding:
    actor: object
    topic: str
    summary: str
    source: CaseSource
    source_key: str
    idempotency_key: str
    priority: str


def _record_id(value, model, name):
    try:
        return uuid.UUID(str(getattr(value, 'pk', value)))
    except ValueError:
        raise CaseError('invalid', f'A valid {name} is needed.') from None


def _of_company(value, model, company_id, name):
    if value in (None, ''):
        return None
    pk = _record_id(value, model, name)
    if not model.objects.filter(pk=pk, company_id=company_id).exists():
        raise CaseError('invalid', f'The {name} does not belong to this company.')
    return pk


def _by_source(finding, different_topic):
    rows = CaseEvidence.objects.select_related('case__ticket__company', 'case__agent', 'case__person')
    row = rows.filter(idempotency_key=finding.idempotency_key).first()
    if row is not None and row.source_key != finding.source_key:
        # never lose a finding behind someone else's key
        raise CaseError('idempotency_conflict', 'This idempotency key was used for another source or company.')
    row = row or rows.filter(source_key=finding.source_key).first()
    if row is None:
        return None
    case = row.case
    # A second look at a source often names the matter differently, or knows the topic by now. Only
    # two definite topics can mean two matters; to refuse more would talk the caller into a duplicate.
    if (different_topic != 'same_matter' and row.topic != policy.UNCLEAR
            and finding.topic not in (row.topic, case.topic, policy.UNCLEAR)):
        raise CaseError(
            'source_used_for_other_matter',
            f'{SAME_MATTER}: this source is already recorded on case {case.ticket.ticket_number}, under '
            'another topic. Nothing was stored now. Only if the source holds a second, separate matter, add # '
            'and a word to its reference, for example <message-id>#invoice, and open the case again.', case)
    return CaseResult('replayed' if is_open(case) else 'already_resolved', case)


def _open_case(company_id, matter_keys, topic):
    """(open case of the matter, whether it is about this topic). A thread can hold one case per topic.

    A case also counts as being about every topic its evidence was recorded under: after a handover
    by topic the next email of the thread still finds it under the old topic and under the new one.
    While the topic of a case is a client request, it counts as being about every topic. What it took in
    that way does not count after a handover: then only its new topic does, and further requests.
    """
    keys = [name for key in matter_keys for name in (key, *(f'{key}{_KIN}{kin}' for kin in sorted(policy.TOPICS)))]
    _pass_key_on(company_id, keys)
    hashes = [matter_hash(company_id, key) for key in keys]
    found = RoutedCase.objects.filter(open_key__in=hashes).prefetch_related('evidence')
    cases = sorted(found, key=lambda case: hashes.index(case.open_key))
    if not cases:
        return None, False
    if topic == policy.UNCLEAR:  # no other topic is claimed, so it stays with the matter
        return cases[0], True
    for case in cases:
        recorded = {row.topic for row in case.evidence.all()}
        if topic in recorded and (topic == policy.CLIENT_REQUEST or policy.CLIENT_REQUEST not in recorded):
            return case, True
    for case in cases:
        if topic == case.topic:
            return case, True
    for case in cases:
        if case.topic == policy.CLIENT_REQUEST:
            return case, True
    return cases[0], False


def _add_evidence(case, finding):
    source = finding.source
    CaseEvidence.objects.create(
        case=case, topic=finding.topic, source_system=source.system, source_ref=source.ref,
        source_url=source.url, quote=source.quote, summary=finding.summary, occurred_at=source.occurred_at,
        source_key=finding.source_key, idempotency_key=finding.idempotency_key,
        recorded_by_username=finding.actor.username,
    )


def _update(case, finding):
    _add_evidence(case, finding)
    ticket = case.ticket
    raised = PRIORITIES.index(finding.priority) > PRIORITIES.index(ticket.priority)
    now_urgent = raised and finding.priority == 'urgent'
    # Whoever worked on the case may think it is dealt with, so this has to be announced and answered
    # again. News nobody has answered yet covers what comes after it, unless the case becomes urgent.
    news = (now_urgent or is_answered(case)
            or case.news_at is None and (raised or ticket.status in ('in_progress', 'pending')))
    if raised:
        ticket.priority = finding.priority
    ticket.save(update_fields=['priority', 'updated_at'])
    if news:
        case.news_no, case.news_at = case.news_no + 1, timezone.now()
        case.status_when_assigned = ticket.status
        if now_urgent:
            case.urgent_since = case.news_at
        case.save(update_fields=['news_no', 'news_at', 'urgent_since', 'status_when_assigned', 'updated_at'])
    _audit(finding.actor, 'UPDATE', case, 'evidence added', source=finding.source.system, priority_raised=raised)
    return CaseResult('updated', case)


def _create(company_id, contact_id, zone_id, subject, matter_key, also_known_as, finding):
    actor, topic = finding.actor, finding.topic
    company = Company.objects.select_related('parent_company').get(pk=company_id)
    try:
        placed = route(company, topic)
    except NoOwner as exc:
        raise CaseError('no_owner', str(exc)) from None
    previous = (RoutedCase.objects.filter(ticket__company_id=company_id, ticket__status__in=policy.CLOSED_STATUSES,
                                          matter_key__in=[matter_key, _matter_of(matter_key), *also_known_as])
                .order_by('-created_at').first())
    ticket = Ticket.objects.create(
        subject=subject, description=DESCRIPTION, status='assigned', priority=finding.priority,
        category=policy.TOPIC_TICKET[topic][0], company=company, contact_id=contact_id, zone_id=zone_id,
        assigned_to=placed.holder, assigned_team=placed.team, created_by=actor,
    )
    case = RoutedCase.objects.create(
        ticket=ticket, topic=topic, matter_key=matter_key, open_key=matter_hash(company_id, matter_key),
        company_ref=company_id, rule=placed.rule, agent=placed.agent, person=placed.person,
        tell_person=placed.tell_person, reason=placed.reason, assigned_at=timezone.now(), previous_case=previous,
        opened_by=actor, opened_by_username=actor.username,
    )
    _add_evidence(case, finding)
    _audit(actor, 'CREATE', case, 'opened', topic=topic, holder=placed.holder.username, source=finding.source.system)
    return CaseResult('opened', case)


# ------------------------------------------------------------------ work on a case


def add_case_note(case, *, actor, note, status='') -> CaseResult:
    """Add what was done, as an internal note. ``status`` may be 'in_progress' or 'pending'."""
    if not policy.routing_enabled():
        return DISABLED
    actor, note = _checked_actor(actor), _text(note)
    if not note:
        raise CaseError('invalid', 'The note is empty.')
    if status not in ('', 'in_progress', 'pending'):
        raise CaseError('invalid', 'The status can be in_progress or pending. Use resolve_case to finish a case.')
    with transaction.atomic():
        case = _locked(get_case(case))
        if not is_open(case):
            raise CaseError('closed', 'This case is already closed.')
        TicketComment.objects.create(ticket=case.ticket, author=actor, text=note, is_internal=True)
        if not status and case.ticket.status in ('new', 'assigned') and actor.pk == case.holder_id:
            status = 'in_progress'
        if status and status != case.ticket.status:
            case.ticket.status = status
            case.ticket.save(update_fields=['status', 'updated_at'])
        _audit(actor, 'UPDATE', case, 'note added', status=case.ticket.status)
    return CaseResult('noted', case)


def resolve_case(case, *, actor, note) -> CaseResult:
    """Finish a case. Its matter is free again: a later source about it opens a new case."""
    if not policy.routing_enabled():
        return DISABLED
    actor, note = _checked_actor(actor), _text(note)
    if not note:
        raise CaseError('invalid', 'Say in the note how the case was resolved.')
    with transaction.atomic():
        case = _locked(get_case(case))
        if not is_open(case):
            return CaseResult('already_resolved', case)
        TicketComment.objects.create(ticket=case.ticket, author=actor, text=note, is_internal=True)
        case.ticket.status = 'resolved'
        case.ticket.resolved_at = None  # a reopened case gets the time of this resolution
        case.ticket.save(update_fields=['status', 'resolved_at', 'updated_at'])
        _audit(actor, 'UPDATE', case, 'resolved')
    return CaseResult('resolved', get_case(case.pk))


def hand_over_case(case, *, actor, reason, topic='', to_person=False) -> CaseResult:
    """Pass a case on: to the person behind it, or to whoever the rules name for another topic."""
    if not policy.routing_enabled():
        return DISABLED
    actor, reason = _checked_actor(actor), _text(reason, 1000)
    if not reason:
        raise CaseError('invalid', 'Say why the case is handed over.')
    if bool(topic) == bool(to_person):
        raise CaseError('invalid', 'Choose one: another topic, or the person behind the case.')
    if topic and topic not in policy.TOPICS:
        raise CaseError('invalid', f'The topic must be one of: {", ".join(sorted(policy.TOPICS))}.')
    with transaction.atomic():
        case = _locked(get_case(case))
        if not is_open(case):
            raise CaseError('closed', 'This case is already closed.')
        ticket = case.ticket
        if to_person:
            person = case.person if case.person and case.person.is_active else None
            team, rule, why = ticket.assigned_team, case.rule, f'Handed over by {actor.username}.'
            if person is None:
                placed = _route_or_error(ticket.company, policy.UNCLEAR)
                person, team, rule = placed.person, placed.team, placed.rule
            if person is None or person.pk == case.holder_id:
                raise CaseError('same_holder', 'There is no other person behind this case.')
            changes = dict(agent=None, person=person, rule=rule, tell_person=True)
        else:
            placed = _route_or_error(ticket.company, topic)
            if placed.holder.pk == case.holder_id:
                raise CaseError('same_holder', 'The rules give that topic to the same holder. Hand the case to '
                                               'the person behind it instead.')
            team, why = placed.team, f'Handed over by {actor.username}. {placed.reason}'
            changes = dict(agent=placed.agent, person=placed.person, rule=placed.rule,
                           tell_person=placed.tell_person, topic=topic)
            ticket.category = policy.TOPIC_TICKET[topic][0]
        # First the note, then the handover: a note after it would count as the new holder's answer.
        TicketComment.objects.create(ticket=ticket, author=actor, text=f'Handed over: {reason}', is_internal=True)
        give_to(case, reason=why, team=team, **changes)
        _audit(actor, 'UPDATE', case, 'handed over', topic=case.topic, holder=ticket.assigned_to.username)
    return CaseResult('handed_over', case)


def _route_or_error(company, topic):
    try:
        return route(company, topic)
    except NoOwner as exc:
        raise CaseError('no_owner', str(exc)) from None


SAVE = 'save'          # change the case and save its ticket
IN_SIGNAL = 'signal'   # the same from inside Ticket.save(), which must not be entered again
CASE_ONLY = 'case'     # the ticket already names the holder
PREVIEW = 'preview'    # in memory only, for a dry run


def give_to(case, *, reason, team='', assigned_by_person=False, how=SAVE, **changes):
    """Change who holds the case, on the case and on its ticket. The new holder starts afresh."""
    for name, value in changes.items():
        setattr(case, name, value)
    case.reason = reason[:300]
    case.assigned_by_person = assigned_by_person
    case.assignment_no += 1
    case.assigned_at = timezone.now()
    case.news_no, case.news_at, case.urgent_since = 0, None, None
    ticket = case.ticket
    back_to_start = {CASE_ONLY: (), IN_SIGNAL: ('new',)}.get(how, ('new', 'in_progress', 'pending'))
    if ticket.status in back_to_start:
        ticket.status = 'assigned'
    case.status_when_assigned = ticket.status
    if how != PREVIEW:
        case.save()
    if how == CASE_ONLY:
        return
    ticket.assigned_to = case.agent or case.person
    ticket.assigned_team = team or ticket.assigned_team
    if how == SAVE:
        ticket.save()
    elif how == IN_SIGNAL:
        _write_holder(ticket)


def _write_holder(ticket):
    ticket.updated_at = timezone.now()
    Ticket.objects.filter(pk=ticket.pk).update(
        assigned_to=ticket.assigned_to, assigned_team=ticket.assigned_team, status=ticket.status,
        updated_at=ticket.updated_at)


# ------------------------------------------------------------------ keeping case and ticket in step


def follow_ticket(ticket):
    """Bring the case in line with its ticket after a save, wherever it was made.

    People work on the ticket page, so the ticket leads: closing it frees the matter, a new
    assignee becomes the holder, and another company sends the case through the rules again unless
    a person chose its holder, at once or when it is reopened. An open case that loses its assignee,
    or is given to a closed account, goes to the person for unclear cases, or stays where it was
    when there is none. A case reopened after its holder's account was closed is passed on: an open
    case always has an active owner, as long as the rules name one.
    """
    case = RoutedCase.objects.select_related('agent', 'person').filter(ticket_id=ticket.pk).first()
    if case is None:
        return
    case.ticket = ticket
    moved = _refresh_keys(case)
    if is_open(case) and case.moved_while_closed:
        moved, case.moved_while_closed = True, False
        case.save(update_fields=['moved_while_closed', 'updated_at'])
    given_away = ticket.assigned_to_id is None or ticket.assigned_to_id != case.holder_id
    if given_away and ticket.assigned_to_id and (ticket.assigned_to.is_active or not is_open(case)):
        _taken_over(case, CASE_ONLY)
        return
    if not is_open(case):
        return
    if given_away:
        why = 'The account the case was given to is closed' if ticket.assigned_to_id else 'The case had no assignee'
        if _to_unclear(case, why, IN_SIGNAL):
            return
        if case.holder_id:
            ticket.assigned_to = case.agent or case.person
            _write_holder(ticket)
    elif moved and not case.assigned_by_person and _route_again(case):
        return
    if any(account and not account.is_active for account in (case.agent, case.person)):
        _settle(case, IN_SIGNAL)


def _taken_over(case, how):
    """The ticket names someone else than the case: a colleague gave it to them."""
    holder = case.ticket.assigned_to
    if policy.is_agent_user(holder):
        changes = dict(agent=holder, person=None if case.person_id == holder.pk else case.person)
    else:
        changes = dict(agent=None, person=holder, tell_person=True)
    name = holder.get_full_name() or holder.username
    give_to(case, reason=f'A colleague gave this case to {name}.', assigned_by_person=True, how=how, **changes)


def _to_unclear(case, why, how) -> bool:
    try:
        placed = route(case.ticket.company, policy.UNCLEAR)
    except NoOwner:
        return False
    if how == IN_SIGNAL and placed.holder.pk == case.holder_id:
        return False  # it stays with its holder
    give_to(case, reason=f'{why}. {placed.reason}', team=placed.team, how=how, agent=placed.agent,
            person=placed.person, rule=placed.rule, tell_person=placed.tell_person)
    return True


def _route_again(case) -> bool:
    try:
        placed = route(case.ticket.company, case.topic)
    except NoOwner:
        return False
    changes = dict(agent=placed.agent, person=placed.person, rule=placed.rule, tell_person=placed.tell_person)
    reason = f'The ticket moved to {case.ticket.company.name}. {placed.reason}'
    if placed.holder.pk != case.holder_id:
        give_to(case, reason=reason, team=placed.team, how=IN_SIGNAL, **changes)
        return True
    for name, value in changes.items():
        setattr(case, name, value)
    case.reason = reason[:300]
    case.save()
    return True


def _refresh_keys(case) -> bool:
    """Work out the case's keys for its ticket's company and status. True if the company changed."""
    company_id = case.ticket.company_id
    moved = case.company_ref != company_id
    wanted = matter_hash(company_id, case.matter_key) if is_open(case) else None
    if wanted and wanted != case.open_key and RoutedCase.objects.filter(open_key=wanted).exclude(pk=case.pk).exists():
        wanted = None  # another case about the matter is open; that one collects what is new
    if moved:
        for row in case.evidence.all():
            key = source_hash(company_id, row.source_system, row.source_ref)
            if key == row.source_key or CaseEvidence.objects.filter(source_key=key).exists():
                continue  # the company already has this source on another case, which answers for it
            if row.idempotency_key == f'source:{row.source_key}':
                row.idempotency_key = f'source:{key}'
            row.source_key = key
            row.save(update_fields=['source_key', 'idempotency_key'])
    if moved or wanted != case.open_key:
        given_up = case.open_key and (case.company_ref, [case.matter_key])
        case.open_key, case.company_ref = wanted, company_id
        case.moved_while_closed = case.moved_while_closed or moved and not is_open(case)
        RoutedCase.objects.filter(pk=case.pk).update(
            open_key=wanted, company_ref=company_id, moved_while_closed=case.moved_while_closed,
            updated_at=timezone.now())
        if given_up:
            _pass_key_on(*given_up)
    return moved


def _pass_key_on(company_id, matter_keys):
    """Two open cases can share a matter after a move or a merge; only one has its key. Once that one
    is closed, moved or deleted, the other takes over, so that the next finding opens no third case."""
    waiting = (RoutedCase.objects.filter(open_key=None, company_ref=company_id, ticket__company_id=company_id,
                                         matter_key__in=matter_keys)
               .exclude(ticket__status__in=policy.CLOSED_STATUSES).order_by('created_at'))
    for case in waiting:
        key = matter_hash(company_id, case.matter_key)
        if RoutedCase.objects.filter(open_key=key).exists():
            continue
        try:
            with transaction.atomic():
                case = _locked(case)  # ticket before case, as everywhere, so that two writers never wait in a circle
                if is_open(case) and case.open_key is None:
                    RoutedCase.objects.filter(pk=case.pk).update(open_key=key, updated_at=timezone.now())
        except IntegrityError:  # another writer was faster; that case collects what is new
            logger.info('case_routing: the matter of case %s was taken in the same moment', case.pk)


def rekey_moved_cases(company) -> dict:
    """For a company merge, after its tickets were moved with ``.update()``: make their cases known
    under ``company``, so that the next finding or a repeated source finds them.

    Keys only. Nobody new gets a case and nobody is told; a closed case goes through the rules
    again only if it is reopened. Move the routing rules first (CaseRoutingRule.company). Safe to
    repeat. ``conflicts`` lists ticket numbers whose matter already has an open case at this
    company: both stay open, a person decides which one goes, and the other takes the matter over.
    """
    report = {'cases': 0, 'conflicts': []}
    with transaction.atomic():
        company_id = _record_id(company, Company, 'company')
        lock_company(company_id)
        for case in RoutedCase.objects.filter(ticket__company_id=company_id).exclude(
                company_ref=company_id).order_by('created_at'):
            case = _locked(case)
            _refresh_keys(case)
            report['cases'] += 1
            if is_open(case) and case.open_key is None:
                report['conflicts'].append(case.ticket.ticket_number)
    return report


# ------------------------------------------------------------------ closed accounts

GONE = 'The earlier holder no longer has an active account'


def repair_owners(*, account=None, orphaned=False, write=True) -> dict:
    """Give every open case an active owner again. Independent of both switches; sends nothing.

    Runs by itself when an account is closed or deleted, and through ``manage.py
    repair_case_owners`` for changes made past the signals. One failing case does not stop the rest.
    """
    rows = (RoutedCase.objects.exclude(ticket__status__in=policy.CLOSED_STATUSES)
            .select_related('ticket__company', 'ticket__assigned_to', 'agent', 'person').order_by('assigned_at'))
    if account is not None:
        rows = rows.filter(Q(agent=account) | Q(person=account) | Q(ticket__assigned_to=account))
    if orphaned:
        rows = rows.filter(Q(ticket__assigned_to=None) | Q(person=None))
    report = {'repaired': [], 'errors': []}
    for case in list(rows):
        before = (case.agent_id, case.person_id, case.ticket.assigned_to_id)
        try:
            after = repair_owner(case, write=write)
        except Exception as exc:
            logger.exception('case_routing: the owner of case %s could not be repaired', case.pk)
            report['errors'].append({'number': case.ticket.ticket_number, 'case_id': case.pk,
                                     'error': type(exc).__name__})
            continue
        if before != (after.agent_id, after.person_id, after.ticket.assigned_to_id):
            holder = after.agent or after.person
            report['repaired'].append({'number': after.ticket.ticket_number,
                                       'holder': holder.username if holder else ''})
    return report


def repair_owner(case, *, write=True):
    """The case with an active owner. With ``write`` off only the object in memory changes."""
    if not write:
        _settle(case, PREVIEW)
        return case
    with transaction.atomic():
        case = _locked(case)
        if is_open(case):
            _refresh_keys(case)
            _settle(case, SAVE)
        return case


def _settle(case, how):
    ticket = case.ticket
    if ticket.assigned_to_id and ticket.assigned_to_id != case.holder_id and ticket.assigned_to.is_active:
        _taken_over(case, PREVIEW if how == PREVIEW else CASE_ONLY)
    agent = case.agent if case.agent and case.agent.is_active else None
    person = case.person if case.person and case.person.is_active else None
    if agent is None and person is None:
        _to_unclear(case, GONE, how)
        return
    if (agent or person).pk != ticket.assigned_to_id:
        give_to(case, reason=f'{GONE}.', how=how, agent=agent, person=person,
                tell_person=case.tell_person or agent is None)
    if person is None:  # someone has to hear when the agent does not answer
        fallback = fallback_rule()
        behind = fallback.person if fallback and fallback.person and fallback.person.is_active else None
        if behind is not None and behind.pk != agent.pk:
            case.person, case.tell_person = behind, False
            if how != PREVIEW:
                case.save(update_fields=['person', 'tell_person', 'updated_at'])

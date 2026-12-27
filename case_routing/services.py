"""The stable interface for server code: open, update, note, hand over and resolve cases.

These functions trust their caller and do not ask who holds the case; the MCP tools do
(case_routing/mcp_tools.py). Nothing here sends a message. While CASE_ROUTING_ENABLED is
off every function changes nothing and answers with the outcome 'disabled'.

A case may describe a cancellation or a price question; it never changes a contract, an
amount or any record other than its own ticket.
"""
from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.html import escape

from case_routing import policy
from case_routing.models import SOURCE_CHOICES, CaseEvidence, RoutedCase
from case_routing.routing import NoOwner, route
from crm_app.models import AuditLog, Company, Contact, Ticket, TicketComment, Zone

PRIORITIES = ('low', 'medium', 'high', 'urgent')
SOURCES = frozenset(value for value, _ in SOURCE_CHOICES)
_CONTROL = re.compile(r'[\x00-\x08\x0b-\x1f\x7f\u2028\u2029]')
_ATTEMPTS = 6  # a ticket number or a matter taken by another writer in the same moment


class CaseError(ValueError):
    """A refused request: ``code`` for programs, ``detail`` in plain words."""

    def __init__(self, code, detail):
        super().__init__(detail)
        self.code, self.detail = code, detail


@dataclass(frozen=True)
class CaseSource:
    """Where a finding was seen. ``ref`` identifies it in its system, for email the Message-ID.

    One source belongs to one case per company. When one email holds two separate matters,
    give each its own ref, for example ``<message-id>#renewal``.
    """
    system: str
    ref: str
    url: str = ''
    quote: str = ''
    occurred_at: datetime | None = None


@dataclass(frozen=True)
class CaseResult:
    """``outcome``: opened, updated, replayed, already_resolved, noted, handed_over, resolved, disabled."""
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


def _description(text):
    """Plain text as the ticket page expects it. Markup in the text stays visible text."""
    return ''.join('<p>' + escape(part).replace('\n', '<br>') + '</p>'
                   for part in re.split(r'\n{2,}', text) if part.strip())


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


def _lock_company(company_id):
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


def open_or_update_case(*, actor, company, topic, subject, summary, source, matter_key='',
                        idempotency_key='', priority='medium', contact=None, zone=None) -> CaseResult:
    """Record a finding: a new open case, or one more piece of evidence on the open one.

    actor            the account recording it (a service or agent account).
    company          Company or its id; required.
    topic            one of policy.TOPICS. Use 'unclear' when in doubt.
    subject          one line, at most 200 characters.
    summary          plain text: what was found and what is needed.
    source           CaseSource.
    matter_key       names the matter, for example the email thread; two findings with the same
                     key belong to one case while it is open. Default: the source itself.
    idempotency_key  the same key always answers with the same case. Default: company and source.
    priority         low, medium, high or urgent. An update can raise it, never lower it.
    contact, zone    optional, of the same company.

    Outcomes: 'opened', 'updated', 'replayed' (this source is already on the case) and
    'already_resolved' (this source belongs to a closed case; nothing is opened again). A new
    source for a matter whose case is closed opens a new case that points to the earlier one.
    Raises CaseError, with the code 'no_owner' when no rule names an active account.
    """
    if not policy.routing_enabled():
        return DISABLED
    actor = _checked_actor(actor)
    if topic not in policy.TOPICS:
        raise CaseError('invalid', f'The topic must be one of: {", ".join(sorted(policy.TOPICS))}.')
    if priority not in PRIORITIES:
        raise CaseError('invalid', f'The priority must be one of: {", ".join(PRIORITIES)}.')
    subject, summary = _line(subject, 200), _text(summary)
    if not subject or not summary:
        raise CaseError('invalid', 'A case needs a subject and a summary.')
    source = _checked_source(source)
    company_id = _record_id(company, Company, 'company')
    contact_id = _of_company(contact, Contact, company_id, 'contact')
    zone_id = _of_company(zone, Zone, company_id, 'zone')
    matter_key = str(matter_key or '').strip() or f'{source.system}:{_hash(source.ref)}'
    if len(matter_key) > 200:
        raise CaseError('invalid', 'matter_key may have at most 200 characters.')
    source_key = _hash('source', company_id, source.system, source.ref)
    idempotency_key = str(idempotency_key or '').strip() or f'source:{source_key}'
    if len(idempotency_key) > 200:
        raise CaseError('invalid', 'idempotency_key may have at most 200 characters.')

    for attempt in range(_ATTEMPTS):
        try:
            with transaction.atomic():
                _lock_company(company_id)
                known = _by_source(source_key, idempotency_key)
                if known:
                    return known
                case = _open_case(company_id, matter_key)
                if case is not None:
                    case = _locked(case)
                    if is_open(case):  # it may have been closed while we waited for it
                        return _update(case, actor, summary, source, source_key, idempotency_key, priority)
                return _create(company_id, contact_id, zone_id, actor, topic, subject, summary, source,
                               matter_key, source_key, idempotency_key, priority)
        except IntegrityError:  # another writer took the ticket number or the matter first
            if attempt == _ATTEMPTS - 1:
                raise
    raise AssertionError('unreachable')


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


def _by_source(source_key, idempotency_key):
    rows = CaseEvidence.objects.select_related('case__ticket__company', 'case__agent', 'case__person')
    row = rows.filter(idempotency_key=idempotency_key).first()
    if row is not None and row.source_key != source_key:  # never lose a finding behind someone else's key
        raise CaseError('idempotency_conflict', 'This idempotency key was used for another source or company.')
    row = row or rows.filter(source_key=source_key).first()
    if row is None:
        return None
    return CaseResult('replayed' if is_open(row.case) else 'already_resolved', row.case)


def _open_case(company_id, matter_key):
    return RoutedCase.objects.filter(open_key=matter_hash(company_id, matter_key)).first()


def _add_evidence(case, actor, summary, source, source_key, idempotency_key):
    CaseEvidence.objects.create(
        case=case, source_system=source.system, source_ref=source.ref, source_url=source.url, quote=source.quote,
        summary=summary, occurred_at=source.occurred_at, source_key=source_key, idempotency_key=idempotency_key,
        recorded_by_username=actor.username,
    )


def _update(case, actor, summary, source, source_key, idempotency_key, priority):
    _add_evidence(case, actor, summary, source, source_key, idempotency_key)
    ticket = case.ticket
    raised = PRIORITIES.index(priority) > PRIORITIES.index(ticket.priority)
    if raised:
        ticket.priority = priority
    ticket.save(update_fields=['priority', 'updated_at'])
    _audit(actor, 'UPDATE', case, 'evidence added', source=source.system, priority_raised=raised)
    return CaseResult('updated', case)


def _create(company_id, contact_id, zone_id, actor, topic, subject, summary, source, matter_key, source_key,
            idempotency_key, priority):
    company = Company.objects.select_related('parent_company').get(pk=company_id)
    try:
        placed = route(company, topic)
    except NoOwner as exc:
        raise CaseError('no_owner', str(exc)) from None
    previous = (RoutedCase.objects.filter(ticket__company_id=company_id, matter_key=matter_key)
                .order_by('-created_at').first())
    ticket = Ticket.objects.create(
        subject=subject, description=_description(summary), status='assigned', priority=priority,
        category=policy.TOPIC_TICKET[topic][0], company=company, contact_id=contact_id, zone_id=zone_id,
        assigned_to=placed.holder, assigned_team=placed.team, created_by=actor,
    )
    case = RoutedCase.objects.create(
        ticket=ticket, topic=topic, matter_key=matter_key, open_key=matter_hash(company_id, matter_key),
        rule=placed.rule, agent=placed.agent, person=placed.person, tell_person=placed.tell_person,
        reason=placed.reason, assigned_at=timezone.now(), previous_case=previous,
        opened_by=actor, opened_by_username=actor.username,
    )
    _add_evidence(case, actor, summary, source, source_key, idempotency_key)
    _audit(actor, 'CREATE', case, 'opened', topic=topic, holder=placed.holder.username, source=source.system)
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


def give_to(case, *, reason, team='', assigned_by_person=False, save_ticket=True, **changes):
    """Change who holds the case, on the case and on its ticket. The new holder starts afresh."""
    for name, value in changes.items():
        setattr(case, name, value)
    case.reason = reason[:300]
    case.assigned_by_person = assigned_by_person
    case.assignment_no += 1
    case.assigned_at = timezone.now()
    ticket = case.ticket
    back_to_start = save_ticket and ticket.status in ('new', 'in_progress', 'pending')
    case.status_when_assigned = 'assigned' if back_to_start else ticket.status
    case.save()
    if not save_ticket:
        return
    ticket.assigned_to = case.agent or case.person
    if team:
        ticket.assigned_team = team
    ticket.status = case.status_when_assigned
    ticket.save()


# ------------------------------------------------------------------ keeping case and ticket in step


def follow_ticket(ticket):
    """Bring the case in line with its ticket after any change, wherever it was made.

    People work on the ticket page, so the ticket leads: closing it frees the matter, and a new
    assignee becomes the holder. An open case that loses its assignee goes back to the person for
    unclear cases, or stays where it was when there is none: it always has an owner.
    """
    case = RoutedCase.objects.select_related('agent', 'person').filter(ticket_id=ticket.pk).first()
    if case is None:
        return
    case.ticket = ticket
    still_open = is_open(case)
    wanted = matter_hash(ticket.company_id, case.matter_key) if still_open else None
    if wanted != case.open_key:
        if wanted and RoutedCase.objects.filter(open_key=wanted).exclude(pk=case.pk).exists():
            wanted = None  # reopened although a newer case about the matter is open
        case.open_key = wanted
        RoutedCase.objects.filter(pk=case.pk).update(open_key=wanted, updated_at=timezone.now())
    if ticket.assigned_to_id == case.holder_id and case.holder_id:
        return
    if ticket.assigned_to_id is None:
        if still_open:
            _find_owner(case)
        return
    holder = ticket.assigned_to
    if policy.is_agent_user(holder):
        person = None if case.person_id == holder.pk else case.person
        changes = dict(agent=holder, person=person)
    else:
        changes = dict(agent=None, person=holder, tell_person=True)
    name = holder.get_full_name() or holder.username
    give_to(case, reason=f'A colleague gave this case to {name}.', assigned_by_person=True,
            save_ticket=False, **changes)


def _find_owner(case, why='The case had no assignee'):
    ticket = case.ticket
    try:
        placed = route(ticket.company, policy.UNCLEAR)
    except NoOwner:
        placed = None
    if placed is not None and placed.holder.pk != case.holder_id:
        give_to(case, reason=f'{why}. {placed.reason}', save_ticket=False, agent=placed.agent,
                person=placed.person, rule=placed.rule, tell_person=placed.tell_person)
        team = placed.team
    else:
        team = placed.team if placed else ticket.assigned_team
    holder = case.agent or case.person
    if holder is None:
        return
    ticket.assigned_to = holder
    ticket.assigned_team = team or ticket.assigned_team
    if ticket.status == 'new':
        ticket.status = 'assigned'
    # Not ticket.save(): this runs inside the save that took the assignee away.
    Ticket.objects.filter(pk=ticket.pk).update(
        assigned_to=holder, assigned_team=ticket.assigned_team, status=ticket.status)


def repair_owner(case):
    """For the notification run: changes made past the signal, and holders whose account was closed."""
    with transaction.atomic():
        case = _locked(case)
        follow_ticket(case.ticket)
        case = RoutedCase.objects.select_related('agent', 'person', 'ticket__company').get(pk=case.pk)
        if not is_open(case):
            return case
        agent = case.agent if case.agent and case.agent.is_active else None
        person = case.person if case.person and case.person.is_active else None
        if (agent, person) == (case.agent, case.person) and (agent or person):
            return case
        if agent or person:
            give_to(case, reason='The earlier holder no longer has an active account.', agent=agent, person=person,
                    tell_person=case.tell_person or agent is None)
        else:
            case.agent = case.person = None
            _find_owner(case, 'The earlier holder no longer has an active account')
        return case

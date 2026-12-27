"""Emails to people about their cases: one when a case is assigned, one reminder.

Run by ``manage.py send_case_notifications``; nothing else sends. Every person gets at most
one email per run and, unless a case is urgent, per CASE_NOTIFICATION_MIN_GAP_MINUTES; it
lists all their waiting cases. On quiet days (weekends, CaseQuietDay) only urgent cases go
out. Agents get no email: they fetch their cases over MCP.

A line is stored before its email leaves and never sent again once it may have left. Only a
refusal that proves nothing was delivered is tried again, MAX_ATTEMPTS times in all.
"""
from __future__ import annotations

import smtplib
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.template.loader import render_to_string
from django.utils import timezone

from case_routing import policy
from case_routing.models import CaseNotification, CaseQuietDay, RoutedCase

MAX_CASES_PER_EMAIL = 20
MAX_ATTEMPTS = 3
ASSIGNED, REMINDER = 'assigned', 'reminder'
# The server said no, or was never reached: the email did not leave.
_NOT_DELIVERED = (smtplib.SMTPConnectError, smtplib.SMTPHeloError, smtplib.SMTPAuthenticationError,
                  smtplib.SMTPSenderRefused, smtplib.SMTPRecipientsRefused, smtplib.SMTPDataError,
                  smtplib.SMTPNotSupportedError, ConnectionRefusedError)


@dataclass
class Due:
    case: RoutedCase
    kind: str

    @property
    def urgent(self):
        return self.case.ticket.priority == 'urgent'


# ------------------------------------------------------------------ quiet days


def holidays() -> set:
    return set(CaseQuietDay.objects.values_list('date', flat=True))


def is_quiet(day, quiet_dates) -> bool:
    return day.weekday() >= 5 or day in quiet_dates


def add_working_time(start, duration, quiet_dates):
    """``start`` plus ``duration``, not counting quiet days (whole days in the office timezone)."""
    moment, left = timezone.localtime(start), duration
    for _ in range(3660):  # ten years of days; ends long before
        midnight = timezone.make_aware(datetime.combine(moment.date() + timedelta(days=1), time.min))
        if not is_quiet(moment.date(), quiet_dates):
            if moment + left <= midnight:
                return moment + left
            left -= midnight - moment
        moment = midnight
    return moment + left


# ------------------------------------------------------------------ what is due


def _wrote(case, holders) -> bool:
    return any(comment.author_id in holders and comment.created_at > case.assigned_at
               for comment in case.ticket.comments.all())


def _moved(case) -> bool:
    return case.ticket.status not in ('new', 'assigned', case.status_when_assigned)


def is_answered(case) -> bool:
    """The case was started on since its holder got it: a new status, or a comment by the agent or
    the person. What other colleagues write does not count: the holder may not have seen the case."""
    return _moved(case) or _wrote(case, {case.agent_id, case.person_id} - {None})


def wants_first_email(case) -> bool:
    """The person should be told that the case is theirs, and does not show signs of knowing it."""
    if case.person is None or case.ticket.status in policy.CLOSED_STATUSES:
        return False
    if case.agent_id is not None and not case.tell_person:
        return False
    if case.person_id == case.opened_by_id or _wrote(case, {case.person_id}):
        return False
    return case.agent_id is not None or not _moved(case)


def _notices(case):
    return {n.kind: n for n in case.notifications.all() if n.assignment_no == case.assignment_no}


def _may_send(notice):
    return notice is None or (notice.status == 'failed' and notice.attempts < MAX_ATTEMPTS)


def due_for(case, now, quiet_dates):
    """The one email line this case needs now, or None."""
    if case.person is None or case.ticket.status in policy.CLOSED_STATUSES:
        return None
    notices = _notices(case)
    first = notices.get(ASSIGNED)
    if wants_first_email(case) and _may_send(first):
        return Due(case, ASSIGNED)
    if is_answered(case) or not _may_send(notices.get(REMINDER)):
        return None
    if first is not None and first.sent_at is None:
        return None  # its outcome is unknown or it failed for good: shown on the ticket page
    started = first.sent_at if first else case.assigned_at
    wait = policy.reminder_after()
    urgent = case.ticket.priority == 'urgent'
    deadline = started + wait if urgent else add_working_time(started, wait, quiet_dates)
    return Due(case, REMINDER) if now >= deadline else None


def open_cases():
    return (RoutedCase.objects.exclude(ticket__status__in=policy.CLOSED_STATUSES)
            .select_related('ticket__company', 'agent', 'person')
            .prefetch_related('ticket__comments', 'notifications', 'evidence')
            .order_by('assigned_at'))


# ------------------------------------------------------------------ sending


def run(*, dry_run=False, now=None) -> dict:
    """Send what is due. A dry run writes nothing, sends nothing and works while the switch is off."""
    now = now or timezone.now()
    report = {'enabled': policy.notifications_enabled(), 'dry_run': dry_run, 'emails': [], 'held': [],
              'blocked': []}
    if not dry_run and not report['enabled']:
        return report
    quiet_dates = holidays()
    if not dry_run:
        from case_routing.services import repair_owner
        for case in list(open_cases()):
            repair_owner(case)
    by_person = defaultdict(list)
    for case in open_cases():
        due = due_for(case, now, quiet_dates)
        if due:
            by_person[case.person].append(due)
    quiet = is_quiet(timezone.localtime(now).date(), quiet_dates)
    for person, items in sorted(by_person.items(), key=lambda pair: pair[0].username):
        _for_person(person, items, now, quiet, dry_run, report)
    return report


def _entry(person, items):
    return {'person': person.username,
            'cases': [{'number': item.case.ticket.ticket_number, 'kind': item.kind} for item in items]}


def _for_person(person, items, now, quiet, dry_run, report):
    if not person.is_active or not policy.address_allowed(person.email):
        why = 'account is not active' if not person.is_active else 'no address on an allowed domain'
        report['blocked'].append({**_entry(person, items), 'why': why})
        return
    last = CaseNotification.objects.filter(recipient=person).aggregate(last=Max('sent_at'))['last']
    wait = 'quiet day' if quiet else 'emailed a short while ago' if last and now < last + policy.minimum_gap() else ''
    if wait:
        held = [item for item in items if not item.urgent]
        if held:
            report['held'].append({**_entry(person, held), 'why': wait})
        items = [item for item in items if item.urgent]
    items = sorted(items, key=lambda item: not item.urgent)[:MAX_CASES_PER_EMAIL]  # the rest: next email
    if not items:
        return
    if dry_run:
        report['emails'].append({**_entry(person, items), 'status': 'would be sent'})
        return
    batch = uuid.uuid4()
    claimed = [pair for pair in ((item, _claim(item, person, batch)) for item in items) if pair[1]]
    if not claimed:
        return
    status, error = _send(person, [item for item, _ in claimed])
    CaseNotification.objects.filter(pk__in=[notice.pk for _, notice in claimed]).update(
        status=status, error=error, sent_at=timezone.now() if status == 'sent' else None)
    report['emails'].append({**_entry(person, [item for item, _ in claimed]), 'status': status, 'error': error})


def _claim(item, person, batch):
    """Store the line before sending. None when another run has it or the case has moved on."""
    try:
        with transaction.atomic():
            case = RoutedCase.objects.select_for_update(of=('self',)).select_related('ticket').get(pk=item.case.pk)
            if (case.assignment_no != item.case.assignment_no or case.person_id != person.pk
                    or case.ticket.status in policy.CLOSED_STATUSES):
                return None
            notice = CaseNotification.objects.filter(
                case=case, kind=item.kind, assignment_no=case.assignment_no).first()
            if notice is None:
                return CaseNotification.objects.create(
                    case=case, kind=item.kind, assignment_no=case.assignment_no, recipient=person,
                    address=person.email, batch_id=batch)
            if not _may_send(notice):
                return None
            notice.status, notice.error, notice.batch_id = 'sending', '', batch
            notice.recipient, notice.address, notice.attempts = person, person.email, notice.attempts + 1
            notice.save()
            return notice
    except (IntegrityError, RoutedCase.DoesNotExist):
        return None


def build_email(person, items) -> EmailMultiAlternatives:
    lines = []
    for item in items:
        ticket = item.case.ticket
        proof = [e for e in item.case.evidence.all() if e.quote]
        lines.append({
            'reminder': item.kind == REMINDER, 'subject': ticket.subject, 'company': ticket.company.name,
            'number': ticket.ticket_number, 'priority': ticket.get_priority_display(),
            'reason': item.case.reason, 'quote': proof[-1].quote if proof else '',
            'agent': (item.case.agent.get_full_name() or item.case.agent.username) if item.case.agent else '',
            'since': timezone.localtime(item.case.assigned_at), 'link': policy.case_link(ticket.pk),
        })
    if len(lines) > 1:
        subject = f'[BMAsia CRM] {len(lines)} cases are waiting for you'
    else:
        kind = 'Reminder' if lines[0]['reminder'] else 'New case'
        subject = f'[BMAsia CRM] {kind}: {" ".join(lines[0]["subject"].split())}'
    context = {'name': person.first_name or person.username, 'cases': lines}
    message = EmailMultiAlternatives(
        subject=subject, body=render_to_string('case_routing/cases.txt', context),
        from_email=settings.DEFAULT_FROM_EMAIL, to=[person.email],
        headers={'Auto-Submitted': 'auto-generated'},
    )
    message.attach_alternative(render_to_string('case_routing/cases.html', context), 'text/html')
    return message


def _send(person, items):
    try:
        sent = build_email(person, items).send(fail_silently=False)
    except _NOT_DELIVERED as exc:
        return 'failed', type(exc).__name__
    except Exception as exc:  # it may have left before the connection broke
        return 'unconfirmed', type(exc).__name__
    return ('sent', '') if sent else ('failed', 'the mail server took no message')


# ------------------------------------------------------------------ for the ticket page


def told_state(case) -> dict:
    """Whether the person behind the case knows about it."""
    notices = _notices(case)
    first, reminder = notices.get(ASSIGNED), notices.get(REMINDER)
    result = {'state': 'waiting', 'at': None, 'reminded_at': reminder.sent_at if reminder else None}
    if first is not None:
        state = {'sent': 'told', 'failed': 'failed'}.get(first.status, 'unconfirmed')
        return {**result, 'state': state, 'at': first.sent_at}
    if not wants_first_email(case):
        return {**result, 'state': 'not_needed'}
    if not policy.address_allowed(case.person.email):
        return {**result, 'state': 'no_address'}
    if not policy.notifications_enabled():
        return {**result, 'state': 'off'}
    return result

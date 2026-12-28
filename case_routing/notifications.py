"""Emails to people about their cases: a first one, one for important news, one reminder.

Run by ``manage.py send_case_notifications``; nothing else sends. Every person gets at most
one email per run and, unless a case is urgent, per CASE_NOTIFICATION_MIN_GAP_MINUTES; it
lists all their waiting cases. Urgent cases skip that wait, up to URGENT_EMAILS_PER_HOUR. On
quiet days (weekends, CaseQuietDay) only urgent cases go out. Agents get no email: they fetch
their cases over MCP.

The connection to the mail server is opened before anything is written down: when that fails,
nothing was sent and the same emails go out later. A line is then stored before its email
leaves and never sent again once it may have left. Only a refusal that proves nothing was
delivered is tried again, MAX_ATTEMPTS times in all with a wait in between. The reminder is a
line of its own, so it still goes out when the first email got lost; for an urgent case it then
follows after URGENT_MAKE_UP.

New information is announced once until somebody has answered it or worked on the case. The
person behind an agent hears of it once until they answer themselves, however often the agent
does. A case that becomes urgent is always announced.
"""
from __future__ import annotations

import logging
import smtplib
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from django.conf import settings
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.db import IntegrityError, transaction
from django.db.models import Max, Q
from django.template.loader import render_to_string
from django.utils import timezone

from case_routing import policy
from case_routing.models import CaseNotification, CaseNotificationRun, CaseQuietDay, RoutedCase

logger = logging.getLogger(__name__)

MAX_CASES_PER_EMAIL = 20
MAX_ATTEMPTS = 3
RETRY_AFTER = (timedelta(minutes=15), timedelta(minutes=60))  # after the first and the second refusal
URGENT_EMAILS_PER_HOUR = 3  # per person; further urgent cases wait and share one email
URGENT_MAKE_UP = timedelta(hours=1)  # the reminder of an urgent case whose last email may never have arrived
OUTAGE_WAIT, OUTAGE_WAIT_MAX = timedelta(minutes=15), timedelta(minutes=60)
LOCK_FOR = timedelta(minutes=10)  # renewed before each email; a run that died blocks no longer than this
ASSIGNED, UPDATE, REMINDER = 'assigned', 'update', 'reminder'
_MAY_HAVE_LEFT = ('sent', 'unconfirmed', 'sending')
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


def _urgent(case) -> bool:
    return case.ticket.priority == 'urgent'


def _waiting_since(case):
    return case.news_at or case.assigned_at


def _wrote(case, accounts, since) -> bool:
    return any(comment.author_id in accounts and comment.created_at > since
               for comment in case.ticket.comments.all())


def _moved(case) -> bool:
    return case.ticket.status not in ('new', 'assigned', case.status_when_assigned)


def is_answered(case) -> bool:
    """The case was worked on since its holder got it, or since the latest news: a new status, or a
    comment by the agent or the person. What other colleagues write does not count: the holder may
    not have seen the case."""
    return _moved(case) or _wrote(case, {case.agent_id, case.person_id} - {None}, _waiting_since(case))


def _concerns_person(case) -> bool:
    """A person is told of their own cases, of an agent's cases if the rule says so, and of every
    urgent one."""
    if case.person is None or case.ticket.status in policy.CLOSED_STATUSES:
        return False
    return case.agent_id is None or case.tell_person or _urgent(case)


def wants_first_email(case) -> bool:
    """The person should be told that the case is theirs, and does not show signs of knowing it."""
    if not _concerns_person(case) or case.person_id == case.opened_by_id:
        return False
    if _wrote(case, {case.person_id}, case.assigned_at):
        return False
    return case.agent_id is not None or not _moved(case)


def wants_news(case) -> bool:
    """There is new information the person has not answered, and no earlier email about news waits
    for their answer."""
    if case.news_at is None or not _concerns_person(case) or _wrote(case, {case.person_id}, case.news_at):
        return False
    if case.agent_id is None:
        return not _moved(case)
    told = [n for n in case.notifications.all()
            if n.assignment_no == case.assignment_no and n.status in _MAY_HAVE_LEFT]
    if case.urgent_since and not any(n.attempted_at >= case.urgent_since for n in told):
        return True
    earlier = [n.attempted_at for n in told if n.kind == UPDATE and n.news_no < case.news_no]
    return not earlier or _wrote(case, {case.person_id}, max(earlier))


def _notices(case):
    """The lines of the present holder: the first email, and news and reminder since the latest news."""
    return {n.kind: n for n in case.notifications.all()
            if n.assignment_no == case.assignment_no and n.news_no == _news_no(case, n.kind)}


def _news_no(case, kind):
    return 0 if kind == ASSIGNED else case.news_no


def _retry_at(notice):
    """When a refused email is tried again; None when it is not."""
    if notice.status != 'failed' or notice.attempts >= MAX_ATTEMPTS:
        return None
    return notice.attempted_at + RETRY_AFTER[notice.attempts - 1]


def _may_send(notice, now):
    if notice is None:
        return True
    retry_at = _retry_at(notice)
    return retry_at is not None and now >= retry_at


def _news_told(case, first) -> bool:
    """The first email left after the news came in, so it carried them."""
    return first is not None and first.status in _MAY_HAVE_LEFT and first.attempted_at >= case.news_at


def due_for(case, now, quiet_dates):
    """The one email line this case needs now, or None."""
    if case.person is None or case.ticket.status in policy.CLOSED_STATUSES:
        return None
    notices = _notices(case)
    first, news = notices.get(ASSIGNED), notices.get(UPDATE)
    wanted = []
    if wants_first_email(case):
        wanted.append((ASSIGNED, first))
    if wants_news(case) and not _news_told(case, first):
        wanted.append((UPDATE, news))
    for kind, notice in wanted:
        if _may_send(notice, now):
            return Due(case, kind)
        if _retry_at(notice):
            return None  # refused a short while ago; its turn comes
    if is_answered(case) or not _may_send(notices.get(REMINDER), now):
        return None
    # Counted from the last email, also from one that got lost: the reminder makes up for it.
    last = max((n for n in (first, news) if n), key=lambda n: n.attempted_at, default=None)
    started = max(_waiting_since(case), last.attempted_at) if last else _waiting_since(case)
    wait = policy.reminder_after()
    if _urgent(case) and last and last.status != 'sent':
        wait = min(wait, URGENT_MAKE_UP)
    deadline = started + wait if _urgent(case) else add_working_time(started, wait, quiet_dates)
    return Due(case, REMINDER) if now >= deadline else None


def open_cases():
    return (RoutedCase.objects.exclude(ticket__status__in=policy.CLOSED_STATUSES)
            .select_related('ticket__company', 'ticket__assigned_to', 'agent', 'person')
            .prefetch_related('ticket__comments', 'notifications', 'evidence')
            .order_by('assigned_at'))


# ------------------------------------------------------------------ one run at a time


def _take_lock():
    """A token when this run may send, None while another one does. PostgreSQL and SQLite alike."""
    now, token = timezone.now(), uuid.uuid4()
    CaseNotificationRun.objects.get_or_create(pk=CaseNotificationRun.ROW)
    free = CaseNotificationRun.objects.filter(Q(token=None) | Q(until__lt=now), pk=CaseNotificationRun.ROW)
    return token if free.update(token=token, until=now + LOCK_FOR) else None


def _keep_lock(token) -> bool:
    return bool(CaseNotificationRun.objects.filter(token=token).update(until=timezone.now() + LOCK_FOR))


def _release_lock(token):
    CaseNotificationRun.objects.filter(token=token).update(token=None, until=None)


# ------------------------------------------------------------------ sending


class _MailServerDown(Exception):
    pass


def run(*, dry_run=False, now=None) -> dict:
    """Send what is due. A dry run writes nothing, sends nothing and works while the switch is off.

    A real run first gives cases of closed accounts a new owner, also while the switch is off; a
    dry run works that out in memory, so it names the same people.
    """
    from case_routing.services import repair_owners
    now = now or timezone.now()
    report = {'enabled': policy.notifications_enabled(), 'dry_run': dry_run, 'busy': False, 'problem': '',
              'mail_server': '', 'emails': [], 'held': [], 'blocked': [], 'errors': []}
    if not dry_run:
        report['errors'] += repair_owners()['errors']
        if not report['enabled']:
            return report
    if not policy.link_base():
        report['problem'] = policy.NO_LINK_DETAIL
        return report
    if dry_run:
        _work(None, now, report)
        return report
    token = _take_lock()
    if token is None:
        report['busy'] = True
        return report
    try:
        paused = CaseNotificationRun.objects.get(pk=CaseNotificationRun.ROW).mail_retry_at
        if paused and now < paused:
            report['mail_server'] = 'not tried again yet after a failed connection'
        else:
            _work(token, now, report)
    finally:
        _release_lock(token)
    return report


def _work(token, now, report):
    from case_routing.services import repair_owner
    quiet_dates = holidays()
    by_person = defaultdict(list)
    failed = {row['case_id'] for row in report['errors']}
    for case in open_cases():
        if case.pk in failed:
            continue
        try:
            if report['dry_run']:
                repair_owner(case, write=False)
            due = due_for(case, now, quiet_dates)
        except Exception as exc:
            _note_error(report, case, exc)
            continue
        if due:
            by_person[case.person].append(due)
    quiet = is_quiet(timezone.localtime(now).date(), quiet_dates)
    for person, items in sorted(by_person.items(), key=lambda pair: pair[0].username):
        if token and not _keep_lock(token):
            report['busy'] = True  # this run took so long that another one started
            return
        try:
            _for_person(person, items, now, quiet, report)
        except _MailServerDown as exc:
            report['mail_server'] = str(exc)
            return


def _note_error(report, case, exc):
    logger.error('case_routing: case %s is left out of this run', case.pk, exc_info=exc)
    report['errors'].append({'number': case.ticket.ticket_number, 'case_id': case.pk, 'error': type(exc).__name__})


def _entry(person, items):
    return {'person': person.username,
            'cases': [{'number': item.case.ticket.ticket_number, 'kind': item.kind} for item in items]}


def _for_person(person, items, now, quiet, report):
    if not person.is_active or not policy.address_allowed(person.email):
        why = 'account is not active' if not person.is_active else 'no address on an allowed domain'
        report['blocked'].append({**_entry(person, items), 'why': why})
        return
    left = CaseNotification.objects.filter(recipient=person, status__in=_MAY_HAVE_LEFT)
    last = left.aggregate(last=Max('attempted_at'))['last']
    in_an_hour = left.filter(attempted_at__gt=now - timedelta(hours=1)).values('batch_id').distinct().count()
    if in_an_hour >= URGENT_EMAILS_PER_HOUR:
        report['held'].append({**_entry(person, items), 'why': 'several emails in the past hour'})
        return
    wait = 'quiet day' if quiet else 'emailed a short while ago' if last and now < last + policy.minimum_gap() else ''
    if wait:
        held = [item for item in items if not item.urgent]
        if held:
            report['held'].append({**_entry(person, held), 'why': wait})
        items = [item for item in items if item.urgent]
    lines = []
    for item in sorted(items, key=lambda item: not item.urgent):
        if len(lines) == MAX_CASES_PER_EMAIL:
            break  # the rest: next email
        try:
            lines.append((item, _line(item)))
        except Exception as exc:
            _note_error(report, item.case, exc)
    if not lines:
        return
    if report['dry_run']:
        report['emails'].append({**_entry(person, [item for item, _ in lines]), 'status': 'would be sent'})
        return
    connection = _connect()
    try:
        batch = uuid.uuid4()
        claimed = [(item, line, notice) for item, line in lines if (notice := _claim(item, person, batch, now))]
        if not claimed:
            return
        status, error = _send(person, [line for _, line, _ in claimed], connection)
        CaseNotification.objects.filter(pk__in=[notice.pk for *_, notice in claimed]).update(
            status=status, error=error, sent_at=timezone.now() if status == 'sent' else None)
        report['emails'].append(
            {**_entry(person, [item for item, *_ in claimed]), 'status': status, 'error': error})
    finally:
        _close(connection)


def _connection():
    return mail.get_connection(fail_silently=False, timeout=policy.mail_timeout())


def _connect():
    """An open connection. Without one nothing is claimed, and the next runs wait before they try."""
    row = CaseNotificationRun.objects.filter(pk=CaseNotificationRun.ROW)
    try:
        connection = _connection()
        connection.open()
    except Exception as exc:
        failures = row.get().mail_failures + 1
        wait = min(OUTAGE_WAIT * 2 ** min(failures - 1, 5), OUTAGE_WAIT_MAX)
        row.update(mail_failures=failures, mail_retry_at=timezone.now() + wait)
        logger.warning('case_routing: no connection to the mail server (%s)', type(exc).__name__)
        raise _MailServerDown(type(exc).__name__) from exc
    row.update(mail_failures=0, mail_retry_at=None)
    return connection


def _close(connection):
    try:
        connection.close()
    except Exception as exc:  # the email's outcome is already known
        logger.info('case_routing: closing the mail connection failed (%s)', type(exc).__name__)


def _claim(item, person, batch, now):
    """Store the line before sending. None when another run has it or the case has moved on."""
    try:
        with transaction.atomic():
            case = RoutedCase.objects.select_for_update(of=('self',)).select_related('ticket').get(pk=item.case.pk)
            if (case.assignment_no != item.case.assignment_no or case.news_no != item.case.news_no
                    or case.person_id != person.pk or case.ticket.status in policy.CLOSED_STATUSES):
                return None
            line = dict(case=case, kind=item.kind, assignment_no=case.assignment_no,
                        news_no=_news_no(case, item.kind))
            notice = CaseNotification.objects.filter(**line).first()
            if notice is None:
                return CaseNotification.objects.create(
                    **line, recipient=person, address=person.email, batch_id=batch, attempted_at=now)
            if not _may_send(notice, now):
                return None
            notice.status, notice.error, notice.batch_id, notice.attempted_at = 'sending', '', batch, now
            notice.recipient, notice.address, notice.attempts = person, person.email, notice.attempts + 1
            notice.save()
            return notice
    except (IntegrityError, RoutedCase.DoesNotExist):
        return None


LABELS = {ASSIGNED: 'New case', UPDATE: 'New information', REMINDER: 'Reminder'}


def _line(item) -> dict:
    case, ticket = item.case, item.case.ticket
    quotes = [row.quote for row in case.evidence.all() if row.quote]
    return {
        'kind': item.kind, 'label': LABELS[item.kind], 'subject': ' '.join(ticket.subject.split()),
        'company': ticket.company.name, 'number': ticket.ticket_number, 'priority': ticket.get_priority_display(),
        'reason': case.reason, 'quote': quotes[-1] if quotes else '',
        'agent': (case.agent.get_full_name() or case.agent.username) if case.agent else '',
        'since': timezone.localtime(case.assigned_at), 'link': policy.case_link(ticket.pk),
    }


def build_email(person, lines, connection=None) -> EmailMultiAlternatives:
    if len(lines) > 1:
        subject = f'[BMAsia CRM] {len(lines)} cases are waiting for you'
    else:
        subject = f'[BMAsia CRM] {lines[0]["label"]}: {lines[0]["subject"]}'
    context = {'name': person.first_name or person.username, 'cases': lines}
    message = EmailMultiAlternatives(
        subject=subject, body=render_to_string('case_routing/cases.txt', context),
        from_email=settings.DEFAULT_FROM_EMAIL, to=[person.email],
        headers={'Auto-Submitted': 'auto-generated'}, connection=connection,
    )
    message.attach_alternative(render_to_string('case_routing/cases.html', context), 'text/html')
    return message


def _send(person, lines, connection):
    try:
        sent = build_email(person, lines, connection).send(fail_silently=False)
    except _NOT_DELIVERED as exc:
        return 'failed', type(exc).__name__
    except Exception as exc:  # it may have left before the connection broke
        return 'unconfirmed', type(exc).__name__
    return ('sent', '') if sent else ('failed', 'the mail server took no message')


# ------------------------------------------------------------------ for the ticket page


def told_state(case) -> dict:
    """Whether the person behind the case knows about it, and about the latest news."""
    notices = _notices(case)
    first, news, reminder = notices.get(ASSIGNED), notices.get(UPDATE), notices.get(REMINDER)
    result = {'state': 'waiting', 'at': None, 'reminded_at': reminder.sent_at if reminder else None}
    waiting = ((first is None and wants_first_email(case))
               or (news is None and wants_news(case) and not _news_told(case, first)))
    latest = news or max((n for n in case.notifications.all()
                          if n.kind == UPDATE and n.assignment_no == case.assignment_no),
                         key=lambda n: n.news_no, default=first)
    if not waiting:
        if latest is None:
            return {**result, 'state': 'not_needed'}
        state = {'sent': 'told', 'failed': 'failed'}.get(latest.status, 'unconfirmed')
        return {**result, 'state': state, 'at': latest.sent_at}
    if not policy.address_allowed(case.person.email):
        return {**result, 'state': 'no_address'}
    if not policy.notifications_enabled():
        return {**result, 'state': 'off'}
    if not policy.link_base():
        return {**result, 'state': 'no_link'}
    return result

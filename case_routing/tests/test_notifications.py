"""One email when a case is assigned, one reminder, never to outsiders, quiet on quiet days."""
import smtplib
from datetime import date, datetime, timedelta
from io import StringIO
from unittest import mock

import pytest
from django.core import mail
from django.core.management import CommandError, call_command
from django.test import override_settings
from django.utils import timezone

from case_routing.models import CaseNotification, CaseQuietDay, RoutedCase
from case_routing.notifications import add_working_time, run, told_state
from case_routing.services import add_case_note, hand_over_case, resolve_case
from crm_app.models import Ticket, TicketComment


def bangkok(day, hour=10):
    return timezone.make_aware(datetime(2026, 12, day, hour))


# December 2026: the 7th is a Monday, the 11th a Friday, the 12th and 13th a weekend.
MONDAY, FRIDAY, SATURDAY = 7, 11, 12


@pytest.fixture
def at():
    """Run the notifications, or anything else, at a moment in December 2026."""
    def go(day, hour, work):
        moment = bangkok(day, hour)
        with mock.patch('django.utils.timezone.now', return_value=moment):
            return work()
    return go


def test_the_person_is_told_once(open_case, at):
    case = at(MONDAY, 9, open_case).case
    at(MONDAY, 10, run)
    at(MONDAY, 12, run)
    message, = mail.outbox
    assert message.to == ['tech-person@office.example']
    assert (message.cc, message.bcc) == ([], [])
    assert f'https://crm.example/tickets/{case.ticket_id}' in message.body
    assert case.ticket.subject in message.subject
    assert message.extra_headers['Auto-Submitted'] == 'auto-generated'
    notice = CaseNotification.objects.get()
    assert (notice.kind, notice.status, notice.recipient.username) == ('assigned', 'sent', 'tech-person')


def test_an_agent_gets_no_email_and_the_person_behind_only_if_the_rule_says_so(open_case, at):
    at(MONDAY, 9, lambda: open_case('music_design'))  # tell_person is off
    at(MONDAY, 9, lambda: open_case('renewal'))
    at(MONDAY, 10, run)
    assert [m.to for m in mail.outbox] == [['renewals-person@office.example']]


def test_many_cases_make_one_email(open_case, at):
    for _ in range(25):
        at(MONDAY, 9, open_case)
    at(MONDAY, 10, run)
    message, = mail.outbox
    assert '20 cases' in message.subject
    at(MONDAY, 10, run)
    assert len(mail.outbox) == 1  # the rest waits for the minimum gap
    at(MONDAY, 12, run)
    assert '5 cases' in mail.outbox[1].subject
    assert CaseNotification.objects.filter(status='sent').count() == 25


@pytest.mark.parametrize('switch', [False, None, 'True', 1])
def test_while_the_switch_is_off_nothing_is_sent(open_case, at, switch):
    at(MONDAY, 9, open_case)
    with override_settings(CASE_NOTIFICATIONS_ENABLED=switch):
        out = StringIO()
        at(MONDAY, 10, lambda: call_command('send_case_notifications', stdout=out))
    assert 'switched off' in out.getvalue()
    assert mail.outbox == [] and not CaseNotification.objects.exists()


def test_a_dry_run_shows_what_would_go_out_and_changes_nothing(open_case, at, staff):
    case = at(MONDAY, 9, open_case).case
    staff['tech-person'].save()
    before = RoutedCase.objects.values().get()
    with override_settings(CASE_NOTIFICATIONS_ENABLED=False):
        out = StringIO()
        at(MONDAY, 10, lambda: call_command('send_case_notifications', '--dry-run', stdout=out))
    assert case.ticket.ticket_number in out.getvalue() and 'would be sent' in out.getvalue()
    assert '@' not in out.getvalue()
    assert mail.outbox == [] and not CaseNotification.objects.exists()
    assert RoutedCase.objects.values().get() == before


@pytest.mark.parametrize('address', [
    'guest@hotel.example', 'someone@sub.office.example', 'someone@office.example.evil.example', '',
    'a@office.example,b@hotel.example', 'a@hotel.example\n@office.example', 'Name <a@office.example>',
])
def test_no_mail_to_an_address_outside(open_case, at, staff, address):
    type(staff['tech-person']).objects.filter(pk=staff['tech-person'].pk).update(email=address)
    case = at(MONDAY, 9, open_case).case
    report = at(MONDAY, 10, run)
    assert mail.outbox == [] and not CaseNotification.objects.exists()
    assert report['blocked'][0]['person'] == 'tech-person'
    case.person.refresh_from_db()
    assert told_state(case)['state'] == 'no_address'


def test_without_allowed_domains_nobody_is_emailed(open_case, at):
    at(MONDAY, 9, open_case)
    with override_settings(CASE_NOTIFICATION_ALLOWED_DOMAINS=[]):
        at(MONDAY, 10, run)
    assert mail.outbox == []


# ------------------------------------------------------------------ quiet days


def test_weekends_and_holidays_are_quiet_except_for_urgent_cases(open_case, at):
    CaseQuietDay.objects.create(date=date(2026, 12, 14), name='Example holiday')
    at(FRIDAY, 20, open_case)
    for day in (SATURDAY, 13, 14):
        assert at(day, 10, run)['held'][0]['why'] == 'quiet day'
    assert mail.outbox == []
    at(14, 11, lambda: open_case(priority='urgent', subject='All zones down'))
    at(14, 12, run)
    message, = mail.outbox
    assert 'All zones down' in message.subject
    at(15, 9, run)
    assert len(mail.outbox) == 2


def test_quiet_days_do_not_count_towards_the_reminder():
    holiday = {date(2026, 12, 14)}
    assert add_working_time(bangkok(FRIDAY), timedelta(hours=48), holiday) == bangkok(16)
    assert add_working_time(bangkok(MONDAY), timedelta(hours=48), set()) == bangkok(9)
    assert add_working_time(bangkok(SATURDAY), timedelta(hours=1), set()) == bangkok(14, 1)


# ------------------------------------------------------------------ reminders


def test_one_reminder_when_nobody_answers(open_case, at):
    at(MONDAY, 9, open_case)
    at(MONDAY, 10, run)
    at(9, 9, run)
    assert len(mail.outbox) == 1
    at(9, 11, run)
    assert 'Reminder' in mail.outbox[1].subject
    for day in (10, 11, 16, 18):
        at(day, 11, run)
    assert len(mail.outbox) == 2


def test_the_person_hears_when_the_agent_does_not_answer(open_case, at, staff):
    at(MONDAY, 9, lambda: open_case('music_design'))
    at(9, 11, run)
    message, = mail.outbox
    assert message.to == ['operations-person@office.example']
    assert 'Music' in message.body  # the agent working on it is named


@pytest.mark.parametrize('answer', ['note', 'status', 'comment', 'resolved'])
def test_no_reminder_once_somebody_answers(open_case, at, staff, answer):
    case = at(MONDAY, 9, open_case).case
    at(MONDAY, 10, run)
    holder = staff['tech-person']

    def act():
        if answer == 'note':
            add_case_note(case, actor=holder, note='On it')
        elif answer == 'resolved':
            resolve_case(case, actor=holder, note='Fixed')
        elif answer == 'comment':
            TicketComment.objects.create(ticket=case.ticket, author=holder, text='On it')
            TicketComment.objects.update(created_at=bangkok(MONDAY, 13))
        else:
            ticket = Ticket.objects.get()
            ticket.status = 'pending'
            ticket.save()
    at(MONDAY, 13, act)
    at(11, 11, run)
    assert len(mail.outbox) == 1


def test_a_colleagues_comment_does_not_keep_the_news_from_the_holder(open_case, at, staff):
    case = at(MONDAY, 9, open_case).case
    at(MONDAY, 9, lambda: TicketComment.objects.create(ticket=case.ticket, author=staff['renewals-person'], text='FYI'))
    at(MONDAY, 10, run)
    assert len(mail.outbox) == 1


def test_a_new_holder_is_told_and_the_old_one_not_again(open_case, at, staff):
    case = at(MONDAY, 9, open_case).case
    at(MONDAY, 10, run)
    at(MONDAY, 13, lambda: hand_over_case(case, actor=staff['tech-person'], reason='An invoice', topic='finance'))
    at(MONDAY, 14, run)
    at(MONDAY, 16, run)
    assert [m.to for m in mail.outbox] == [['tech-person@office.example'], ['finance-person@office.example']]


def test_a_closed_account_passes_its_cases_on(open_case, at, staff):
    at(MONDAY, 9, open_case)
    staff['tech-person'].is_active = False
    staff['tech-person'].save()
    at(MONDAY, 10, run)
    assert [m.to for m in mail.outbox] == [['operations-person@office.example']]
    assert Ticket.objects.get().assigned_to.username == 'operations-person'


# ------------------------------------------------------------------ when the mail server fails

SEND = 'case_routing.notifications.EmailMultiAlternatives.send'


def test_a_clear_refusal_is_tried_again_and_then_given_up(open_case, at):
    case = at(MONDAY, 9, open_case).case
    with mock.patch(SEND, side_effect=smtplib.SMTPAuthenticationError(535, b'no')) as send:
        for hour in range(10, 16):
            at(MONDAY, hour, run)
    assert send.call_count == 3
    assert told_state(RoutedCase.objects.get(pk=case.pk))['state'] == 'failed'
    at(18, 11, run)
    message, = mail.outbox  # the first email is given up, the reminder makes up for it
    assert 'Reminder' in message.subject


def test_an_unknown_outcome_is_never_repeated(open_case, at):
    at(MONDAY, 9, open_case)
    with mock.patch(SEND, side_effect=TimeoutError):
        with pytest.raises(CommandError):
            at(MONDAY, 10, lambda: call_command('send_case_notifications', stdout=StringIO()))
    at(MONDAY, 12, run)
    assert mail.outbox == []
    assert CaseNotification.objects.get().status == 'unconfirmed'
    at(18, 12, run)
    at(21, 12, run)
    message, = mail.outbox
    assert 'Reminder' in message.subject


def test_quotes_are_escaped_in_the_email(open_case, at):
    from case_routing.services import CaseSource
    at(MONDAY, 9, lambda: open_case(
        subject='<b>Silent</b> & sad', source=CaseSource('gmail', 'm', url='https://phish.example/x',
                                                       quote='<a href="https://phish.example">click</a>')))
    at(MONDAY, 10, run)
    html = mail.outbox[0].alternatives[0][0]
    assert '&lt;b&gt;Silent&lt;/b&gt; &amp; sad' in html and '<a href="https://phish' not in html
    assert 'phish.example/x' not in html + mail.outbox[0].body  # the source link stays in the CRM

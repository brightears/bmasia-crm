"""Findings of the independent review of 27 December 2026, one section each."""
import json
import smtplib
import socket
from datetime import datetime, timedelta
from io import StringIO
from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import CommandError, call_command
from django.db import IntegrityError
from django.test import Client, override_settings
from django.utils import timezone

from case_routing import mcp_tools, notifications, policy, services
from case_routing.models import CaseEvidence, CaseNotification, CaseRoutingRule, RoutedCase
from case_routing.notifications import run, told_state
from case_routing.routing import setup_problems
from case_routing.services import CaseError, CaseSource, add_case_note, hand_over_case, resolve_case
from case_routing.tests.conftest import make_user
from case_routing.tests.test_agents import RULES, website
from crm_app.models import Company, Ticket, TicketComment


def moment(day, hour=10, minute=0):
    return timezone.make_aware(datetime(2026, 12, day, hour, minute))


def at(day, hour, work, minute=0):
    with mock.patch('django.utils.timezone.now', return_value=moment(day, hour, minute)):
        return work()


def gmail(ref, **fields):
    return CaseSource('gmail', ref, **fields)


def opened_over_mcp(as_agent, user, company, **fields):
    return as_agent(user, mcp_tools.open_case, **{
        'company_id': str(company.pk), 'topic': 'technical', 'subject': 'No music', 'summary': 'Lobby silent',
        'source_system': 'gmail', 'source_ref': '<one@mail.example>', **fields})


# ------------------------------------------------------------------ 1. two matters in one source


def test_1_a_second_matter_in_one_email_is_refused_and_the_answer_says_how(staff, rules, company, as_agent):
    first = opened_over_mcp(as_agent, staff['mail-reader'], company)
    second = dict(topic='finance', subject='Invoice wrong', summary='The total is wrong')
    refused = opened_over_mcp(as_agent, staff['mail-reader'], company, **second)
    assert (refused['ok'], refused['code'], refused['case']) == (
        False, 'source_used_for_other_matter', first['case'])
    assert '#' in refused['detail']
    assert CaseEvidence.objects.count() == 1
    again = opened_over_mcp(as_agent, staff['mail-reader'], company, source_ref='<one@mail.example>#invoice', **second)
    assert again['outcome'] == 'opened'
    assert Ticket.objects.count() == 2
    assert '#invoice' in mcp_tools.open_case.__doc__


def test_1_another_matter_name_on_the_same_source_is_refused_too(open_case):
    open_case(source=gmail('1'), matter_key='thread-1')
    with pytest.raises(CaseError) as refused:
        open_case(source=gmail('1'), matter_key='thread-2')
    assert refused.value.code == 'source_used_for_other_matter'


def test_1_an_idempotency_key_does_not_hide_a_second_matter(open_case):
    open_case(source=gmail('1'), idempotency_key='k')
    with pytest.raises(CaseError) as refused:
        open_case('finance', source=gmail('1'), idempotency_key='k')
    assert refused.value.code == 'source_used_for_other_matter'


def test_1_a_repeat_after_a_handover_is_still_a_repeat(open_case, staff):
    case = open_case(source=gmail('1'), matter_key='thread-1').case
    hand_over_case(case, actor=staff['tech-person'], reason='An invoice', topic='finance')
    for topic in ('technical', 'finance'):
        assert open_case(topic, source=gmail('1'), matter_key='thread-1').outcome == 'replayed'


# ------------------------------------------------------------------ 2. another topic in the same thread


def test_2_another_topic_in_the_thread_is_put_to_the_caller(open_case):
    first = open_case(source=gmail('1'), matter_key='thread-1')
    asked = open_case('finance', source=gmail('2'), matter_key='thread-1', priority='urgent')
    assert (asked.outcome, asked.case.pk) == ('topic_differs', first.case.pk)
    assert (Ticket.objects.count(), CaseEvidence.objects.count(), Ticket.objects.get().priority) == (1, 1, 'medium')


def test_2_the_caller_can_say_it_is_the_same_matter(open_case):
    open_case(source=gmail('1'), matter_key='thread-1')
    kept = open_case('finance', source=gmail('2'), matter_key='thread-1', different_topic='same_matter')
    assert kept.outcome == 'updated'
    assert (Ticket.objects.count(), CaseEvidence.objects.count()) == (1, 2)
    # The topic is now known on this case, so the next one needs no question.
    assert open_case('finance', source=gmail('3'), matter_key='thread-1').outcome == 'updated'


def test_2_the_caller_can_ask_for_a_new_case(open_case, staff):
    first = open_case(source=gmail('1'), matter_key='thread-1').case
    second = open_case('finance', source=gmail('2'), matter_key='thread-1', different_topic='new_case')
    assert (second.outcome, second.case.person.username) == ('opened', 'finance-person')
    # From here on each topic of the thread finds its own case.
    assert open_case('finance', source=gmail('3'), matter_key='thread-1').case.pk == second.case.pk
    assert open_case('technical', source=gmail('4'), matter_key='thread-1').case.pk == first.pk
    # And asking for a new case twice does not make two.
    again = open_case('finance', source=gmail('5'), matter_key='thread-1', different_topic='new_case')
    assert (again.outcome, Ticket.objects.count()) == ('updated', 2)
    assert open_case('finance', source=gmail('2'), matter_key='thread-1').outcome == 'replayed'


@pytest.mark.parametrize('topic', ['technical', 'finance', 'unclear'])
def test_2_no_duplicate_after_a_handover_by_topic(open_case, staff, topic):
    case = open_case(source=gmail('1'), matter_key='thread-1').case
    hand_over_case(case, actor=staff['tech-person'], reason='An invoice', topic='finance')
    result = open_case(topic, source=gmail('2'), matter_key='thread-1')
    assert (result.outcome, result.case.pk, Ticket.objects.count()) == ('updated', case.pk, 1)


def test_2_a_second_case_handed_over_by_topic_is_still_found(open_case, staff):
    open_case(source=gmail('1'), matter_key='thread-1')
    second = open_case('finance', source=gmail('2'), matter_key='thread-1', different_topic='new_case').case
    hand_over_case(second, actor=staff['finance-person'], reason='A renewal', topic='renewal')
    found = open_case('renewal', source=gmail('3'), matter_key='thread-1')
    assert (found.outcome, found.case.pk) == ('updated', second.pk)


def test_2_over_mcp_nothing_is_recorded_until_the_agent_chooses(staff, rules, company, as_agent):
    reader = staff['mail-reader']
    first = opened_over_mcp(as_agent, reader, company, matter='thread-1')
    other = dict(topic='finance', subject='Invoice', summary='Total wrong', source_ref='<two@mail.example>',
                 matter='thread-1')
    asked = opened_over_mcp(as_agent, reader, company, **other)
    assert (asked['ok'], asked['code'], asked['case']) == (False, 'topic_differs', first['case'])
    assert 'different_topic' in asked['detail']
    assert opened_over_mcp(as_agent, reader, company, different_topic='new_case', **other)['outcome'] == 'opened'
    assert opened_over_mcp(as_agent, reader, company, different_topic='maybe', source_ref='x')['code'] == 'invalid'


# ------------------------------------------------------------------ 3. the mail server is down


class Outage:
    def __init__(self, error):
        self.error = error

    def open(self):
        raise self.error

    def close(self):
        pass


@pytest.mark.parametrize('error', [
    socket.gaierror(8, 'dns'), TimeoutError('connect'), OSError(65, 'no route'),
    smtplib.SMTPServerDisconnected('x'), smtplib.SMTPAuthenticationError(535, b'x')])
def test_3_an_outage_claims_nothing_and_the_email_goes_out_later(open_case, error):
    for topic in ('technical', 'finance'):
        at(7, 9, lambda: open_case(topic))
    with mock.patch('case_routing.notifications._connection', return_value=Outage(error)) as connect:
        report = at(7, 10, run)
        assert (report['emails'], CaseNotification.objects.count()) == ([], 0)
        assert report['mail_server'] == type(error).__name__
        at(7, 10, run, minute=1)
        assert connect.call_count == 1  # no hammering: it waits before it tries again
        at(7, 11, run)
        assert connect.call_count == 2
    at(8, 10, run)
    assert sorted(m.to[0] for m in mail.outbox) == ['finance-person@office.example', 'tech-person@office.example']


def test_3_the_command_says_that_the_mail_server_could_not_be_reached(open_case):
    at(7, 9, open_case)
    out = StringIO()
    with mock.patch('case_routing.notifications._connection', return_value=Outage(TimeoutError())):
        with pytest.raises(CommandError, match='mail server'):
            at(7, 10, lambda: call_command('send_case_notifications', stdout=out))


def test_3_the_connection_has_a_timeout():
    with mock.patch('django.core.mail.get_connection') as connect:
        notifications._connection()
    assert 0 < connect.call_args.kwargs['timeout'] <= 60


SEND = 'case_routing.notifications.EmailMultiAlternatives.send'


def test_3_a_refused_message_waits_before_it_is_tried_again(open_case):
    at(7, 9, open_case)
    with mock.patch(SEND, side_effect=smtplib.SMTPDataError(451, b'later')) as send:
        at(7, 10, run)
        at(7, 10, run, minute=5)
        assert send.call_count == 1
        at(7, 11, run)
        assert send.call_count == 2


@pytest.mark.parametrize('error, calls', [(smtplib.SMTPDataError(550, b'no'), 3), (TimeoutError(), 1)])
def test_3_the_reminder_goes_out_although_the_first_email_did_not(open_case, error, calls):
    at(7, 9, open_case)
    with mock.patch(SEND, side_effect=error) as send:
        for hour in (10, 12, 15, 20):
            at(7, hour, run)
        assert send.call_count == calls
    for day in (8, 10, 11, 14, 15, 21):
        at(day, 12, run)
    message, = mail.outbox
    assert 'Reminder' in message.subject


def test_3_the_reminder_goes_out_after_a_run_that_was_killed(open_case):
    at(7, 9, open_case)
    with mock.patch('case_routing.notifications._send', side_effect=KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            at(7, 10, run)
    assert CaseNotification.objects.get().status == 'sending'
    for day in (8, 10, 11, 14):
        at(day, 12, run)
    message, = mail.outbox
    assert 'Reminder' in message.subject


# ------------------------------------------------------------------ 4. new information


def test_4_news_on_a_pending_case_is_announced_once(open_case, staff):
    case = at(7, 9, lambda: open_case(source=gmail('1'), matter_key='m')).case
    at(7, 10, run)
    at(7, 11, lambda: add_case_note(case, actor=staff['tech-person'], note='Asked the client', status='pending'))
    at(8, 9, lambda: open_case(source=gmail('2', quote='It works again'), matter_key='m'))
    at(8, 10, run)
    at(8, 12, run)
    assert len(mail.outbox) == 2
    assert 'New information' in mail.outbox[1].subject and 'It works again' in mail.outbox[1].body


def test_4_a_raised_priority_is_announced(open_case, staff):
    case = at(7, 9, lambda: open_case(source=gmail('1'), matter_key='m')).case
    at(7, 10, run)
    at(7, 11, lambda: add_case_note(case, actor=staff['tech-person'], note='On it'))
    at(7, 12, lambda: open_case(source=gmail('2'), matter_key='m'))  # nothing raised, work goes on
    at(7, 13, run)
    assert len(mail.outbox) == 1
    at(12, 9, lambda: open_case(source=gmail('3'), matter_key='m', priority='urgent'))
    at(12, 10, run)  # a Saturday: urgent goes out
    assert 'New information' in mail.outbox[1].subject


def test_4_news_respects_quiet_days_and_grouping(open_case, staff):
    cases = [at(7, 9, lambda: open_case(source=gmail(f'a{n}'), matter_key=f'm{n}')).case for n in range(2)]
    at(7, 10, run)
    for n, case in enumerate(cases):
        at(7, 11, lambda: add_case_note(case, actor=staff['tech-person'], note='Asked', status='pending'))
        at(12, 9, lambda: open_case(source=gmail(f'b{n}'), matter_key=f'm{n}'))
    at(12, 10, run)
    assert len(mail.outbox) == 1
    at(14, 10, run)
    assert len(mail.outbox) == 2 and '2 cases' in mail.outbox[1].subject


def test_4_news_before_the_first_email_makes_one_email(open_case):
    at(7, 9, lambda: open_case(source=gmail('1'), matter_key='m'))
    at(7, 9, lambda: open_case(source=gmail('2'), matter_key='m', priority='high'))
    for hour in (10, 12, 14):
        at(7, hour, run)
    assert len(mail.outbox) == 1


def test_4_news_nobody_answers_gets_one_reminder(open_case, staff):
    case = at(7, 9, lambda: open_case(source=gmail('1'), matter_key='m')).case
    at(7, 10, run)
    at(7, 11, lambda: add_case_note(case, actor=staff['tech-person'], note='Asked', status='pending'))
    at(8, 9, lambda: open_case(source=gmail('2'), matter_key='m'))
    for day in (8, 9, 10, 11, 14, 15, 16, 21):
        at(day, 12, run)
    assert [m.subject.split(':')[0].split('] ')[1] for m in mail.outbox] == ['New case', 'New information', 'Reminder']


# ------------------------------------------------------------------ 5. urgent always reaches a person


def test_5_an_urgent_case_tells_the_person_behind_a_quiet_agent_rule(open_case, group_hotel):
    at(12, 9, lambda: open_case('technical', company=group_hotel, priority='urgent'))
    at(12, 10, run)
    message, = mail.outbox
    assert message.to == ['operations-person@office.example']


def test_5_also_when_the_case_becomes_urgent_later(open_case, staff):
    case = at(7, 9, lambda: open_case('music_design', source=gmail('1'), matter_key='m')).case
    at(7, 9, lambda: add_case_note(case, actor=staff['music-agent'], note='On it'), minute=30)
    at(7, 10, run)
    assert mail.outbox == []
    at(7, 11, lambda: open_case('music_design', source=gmail('2'), matter_key='m', priority='urgent'))
    at(7, 12, run)
    at(7, 14, run)
    assert [m.to for m in mail.outbox] == [['operations-person@office.example']]


# ------------------------------------------------------------------ 6. who changes the rules


def test_6_an_account_that_acts_as_agent_cannot_read_or_change_rules(staff, rules):
    agent = make_user('new-agent')  # an agent only because a rule says so
    CaseRoutingRule.objects.create(name='Sales', topic='sales', agent=agent, person=staff['operations-person'])
    client = website(agent)
    assert client.get(RULES).status_code == 403
    assert client.patch(f"{RULES}{rules['finance'].pk}/", {'agent': str(agent.pk)}, format='json').status_code == 403
    assert client.get('/api/v1/case-routing/status/').status_code == 403


def test_6_django_admin_only_shows_the_rules(staff, rules):
    person = staff['operations-person']
    person.is_staff = person.is_superuser = True
    person.save()
    client = Client()
    client.force_login(person)
    page = f"/admin/case_routing/caseroutingrule/{rules['unclear'].pk}/change/"
    assert client.get(page).status_code == 200
    assert client.post(page, {'name': 'Taken over', 'topic': 'unclear'}).status_code == 403
    assert client.get('/admin/case_routing/caseroutingrule/add/').status_code == 403
    assert client.get('/admin/case_routing/casequietday/add/').status_code == 403
    rules['unclear'].refresh_from_db()
    assert rules['unclear'].name == 'Unclear'


# ------------------------------------------------------------------ 8. dry run


def people(report):
    return [(row['person'], [case['number'] for case in row['cases']]) for row in report['emails']]


@pytest.mark.parametrize('change', ['deactivated', 'deleted', 'moved past the signals'])
def test_8_the_dry_run_names_the_same_people_as_the_real_run(open_case, staff, change):
    at(7, 9, open_case)
    at(7, 9, lambda: open_case('finance'))
    users = get_user_model().objects.filter(pk=staff['tech-person'].pk)
    if change == 'deactivated':
        users.update(is_active=False)
    elif change == 'deleted':
        RoutedCase.objects.filter(person=staff['tech-person']).update(person=None)
        Ticket.objects.filter(assigned_to=staff['tech-person']).update(assigned_to=None)
    else:
        Ticket.objects.filter(assigned_to=staff['tech-person']).update(assigned_to=staff['renewals-person'])
    before = list(RoutedCase.objects.order_by('pk').values()), list(Ticket.objects.order_by('pk').values())
    dry = at(7, 10, lambda: run(dry_run=True))
    assert before == (list(RoutedCase.objects.order_by('pk').values()), list(Ticket.objects.order_by('pk').values()))
    real = at(7, 10, run)
    assert people(dry) == people(real) and len(real['emails']) == 2
    assert 'tech-person' not in dict(people(real))


# ------------------------------------------------------------------ 9. one run at a time


def test_9_a_second_run_steps_aside(open_case):
    for _ in range(3):
        at(7, 9, open_case)
    real, seen = notifications._send, []

    def slow(*args):
        at(7, 10, open_case)  # a new case arrives and a second run starts while the first email leaves
        seen.append(at(7, 10, run))
        return real(*args)
    with mock.patch('case_routing.notifications._send', side_effect=slow):
        at(7, 10, run)
    assert [report['busy'] for report in seen] == [True]
    assert len(mail.outbox) == 1


def test_9_a_run_that_died_does_not_block_the_next_for_long(open_case):
    at(7, 9, open_case)
    assert at(7, 10, notifications._take_lock)
    assert at(7, 10, run)['busy'] is True
    at(7, 11, run)
    assert len(mail.outbox) == 1


# ------------------------------------------------------------------ 10. owners without the email switch


@pytest.mark.parametrize('how', ['deactivate', 'delete'])
@pytest.mark.parametrize('topic, account, expected', [
    ('technical', 'tech-person', (None, 'operations-person')),
    ('renewal', 'renewals-agent', (None, 'renewals-person')),
    ('renewal', 'renewals-person', ('renewals-agent', 'operations-person')),
])
def test_10_a_closed_or_deleted_account_passes_its_cases_on_at_once(open_case, staff, how, topic, account, expected):
    open_case(topic)
    with override_settings(CASE_NOTIFICATIONS_ENABLED=False):
        if how == 'deactivate':
            staff[account].is_active = False
            staff[account].save()
        else:
            staff[account].delete()
    case = RoutedCase.objects.get()
    assert (case.agent and case.agent.username, case.person.username) == expected
    assert case.ticket.assigned_to_id == case.holder_id


def test_10_the_repair_command_covers_changes_made_past_the_signals(open_case, staff):
    open_case()
    get_user_model().objects.filter(pk=staff['tech-person'].pk).update(is_active=False)
    out = StringIO()
    with override_settings(CASE_NOTIFICATIONS_ENABLED=False, CASE_ROUTING_ENABLED=False):
        call_command('repair_case_owners', '--dry-run', stdout=out)
        assert Ticket.objects.get().assigned_to.username == 'tech-person'
        call_command('repair_case_owners', stdout=out)
    assert Ticket.objects.get().assigned_to.username == 'operations-person'
    assert '1 case' in out.getvalue()


# ------------------------------------------------------------------ 11. agent accounts


def test_11_the_agent_field_takes_agent_accounts_only(staff, rules):
    client = website(staff['operations-person'])
    listed = client.get('/api/v1/case-routing/status/').json()['agents']
    assert {row['value'] for row in listed} == {str(staff['music-agent'].pk), str(staff['renewals-agent'].pk)}
    body = {'name': 'Sales', 'topic': 'sales', 'person': str(staff['operations-person'].pk)}
    refused = client.post(RULES, {**body, 'agent': str(staff['tech-person'].pk)}, format='json')
    assert refused.status_code == 400 and 'agent' in refused.json()
    assert client.post(RULES, {**body, 'agent': str(staff['music-agent'].pk)}, format='json').status_code == 201


def test_11_a_rule_that_is_off_makes_nobody_an_agent(staff, rules):
    rule = CaseRoutingRule.objects.create(name='Old', topic='sales', agent=staff['tech-person'], is_active=False)
    assert not policy.is_agent_user(staff['tech-person'])
    CaseRoutingRule.objects.filter(pk=rule.pk).update(is_active=True)
    assert any('not an agent account' in problem for problem in setup_problems())


# ------------------------------------------------------------------ 12. tickets that move in a merge


def test_12_moved_tickets_keep_one_case_per_matter(open_case, company, group_hotel):
    first = open_case(source=gmail('1'), matter_key='m').case
    done = open_case(source=gmail('9'), matter_key='old').case
    resolve_case(done, actor=done.opened_by, note='x')
    Ticket.objects.filter(company=company).update(company=group_hotel)  # as a merge moves them
    report = services.rekey_moved_cases(group_hotel)
    assert (report['cases'], report['conflicts']) == (2, [])
    assert open_case(source=gmail('1'), matter_key='m', company=group_hotel).outcome == 'replayed'
    assert open_case(source=gmail('9'), matter_key='old', company=group_hotel).outcome == 'already_resolved'
    assert open_case(source=gmail('2'), matter_key='m', company=group_hotel).case.pk == first.pk
    assert Ticket.objects.count() == 2
    assert services.rekey_moved_cases(group_hotel)['cases'] == 0  # nothing left to do
    assert Ticket.objects.get(pk=first.ticket_id).assigned_to.username == 'tech-person'  # keys only


def test_12_two_open_cases_about_one_matter_are_reported(open_case, company, group_hotel):
    kept = open_case(source=gmail('1'), matter_key='m', company=group_hotel).case
    moved = open_case(source=gmail('1'), matter_key='m').case
    Ticket.objects.filter(pk=moved.ticket_id).update(company=group_hotel)
    report = services.rekey_moved_cases(group_hotel)
    assert report['conflicts'] == [moved.ticket.ticket_number]
    assert open_case(source=gmail('2'), matter_key='m', company=group_hotel).case.pk == kept.pk


# ------------------------------------------------------------------ smaller ones


def test_message_ids_are_compared_by_content(open_case):
    refs = ['<One@X.Example>', 'One@x.example', ' <One@x.EXAMPLE> ']
    assert [open_case(source=gmail(ref)).outcome for ref in refs] == ['opened', 'replayed', 'replayed']
    different = ['<one@x.example>', '<One@y.example>', '<One@x.example>#invoice', '<One@x.example']
    assert [open_case(source=gmail(ref)).outcome for ref in different] == ['opened'] * 4
    assert open_case(source=gmail('One@X.example#invoice')).outcome == 'replayed'
    assert open_case(source=CaseSource('sheet', 'One@x.example')).outcome == 'opened'


def test_many_urgent_cases_become_a_few_emails(open_case):
    for n in range(10):
        at(12, 9, lambda: open_case(priority='urgent'), minute=n * 5)
        at(12, 9, run, minute=n * 5 + 1)
    assert len(mail.outbox) == notifications.URGENT_EMAILS_PER_HOUR
    at(12, 10, run, minute=30)
    assert len(mail.outbox) == notifications.URGENT_EMAILS_PER_HOUR + 1
    assert CaseNotification.objects.filter(status='sent').count() == 10


@pytest.mark.parametrize('base', ['', None, 'crm.example', 'javascript:alert(1)'])
def test_without_a_link_address_nothing_is_sent(open_case, base):
    case = at(7, 9, open_case).case
    with override_settings(CASE_LINK_BASE_URL=base):
        assert any('CASE_LINK_BASE_URL' in problem for problem in setup_problems())
        report = at(7, 10, run)
        assert told_state(case)['state'] == 'no_link'
        with pytest.raises(CommandError, match='CASE_LINK_BASE_URL'):
            at(7, 10, lambda: call_command('send_case_notifications', stdout=StringIO()))
    assert mail.outbox == [] and report['problem'] and not CaseNotification.objects.exists()


@pytest.mark.parametrize('where', ['case_routing.services.repair_owner', 'case_routing.notifications.due_for',
                                   'case_routing.notifications._line'])
def test_one_failing_case_does_not_stop_the_run(open_case, where):
    bad = at(7, 9, open_case).case
    at(7, 9, open_case)
    at(7, 9, lambda: open_case('finance'))
    module, name = where.rsplit('.', 1)
    real = getattr(__import__(module, fromlist=[name]), name)

    def fails(first, *args, **kwargs):
        if getattr(first, 'case', first).pk == bad.pk:
            raise RuntimeError('one bad case')
        return real(first, *args, **kwargs)
    with mock.patch(where, side_effect=fails):
        report = at(7, 10, run)
    assert sorted(m.to[0] for m in mail.outbox) == ['finance-person@office.example', 'tech-person@office.example']
    assert report['errors'][0]['number'] == bad.ticket.ticket_number


def test_a_ticket_that_changes_company_is_routed_again(open_case, group_hotel, company):
    open_case('technical', source=gmail('1'), matter_key='m')
    ticket = Ticket.objects.get()
    ticket.company = group_hotel
    ticket.save()
    case = RoutedCase.objects.get()
    ticket.refresh_from_db()
    assert (case.agent.username, ticket.assigned_to.username, ticket.assigned_team) == (
        'music-agent', 'music-agent', 'Music')
    assert 'moved to' in case.reason
    assert open_case('technical', source=gmail('1'), matter_key='m', company=group_hotel).outcome == 'replayed'


def test_a_person_who_moves_and_assigns_in_one_step_keeps_the_last_word(open_case, group_hotel, staff):
    open_case('technical')
    ticket = Ticket.objects.get()
    ticket.company, ticket.assigned_to = group_hotel, staff['finance-person']
    ticket.save()
    assert RoutedCase.objects.get().person.username == 'finance-person'


def test_running_out_of_ticket_numbers_is_a_plain_refusal(open_case):
    with mock.patch('case_routing.services._create', side_effect=IntegrityError('ticket_number')):
        with pytest.raises(CaseError) as refused:
            open_case()
    assert refused.value.code == 'busy'


def test_an_old_copy_of_the_ticket_does_not_undo_a_handover(open_case, staff):
    case = open_case('music_design').case
    stale = Ticket.objects.get()
    hand_over_case(case, actor=staff['music-agent'], reason='Player offline', topic='technical')
    stale.priority = 'high'
    stale.save()
    ticket = Ticket.objects.get()
    assert (ticket.priority, ticket.assigned_to.username, ticket.assigned_team, ticket.category) == (
        'high', 'tech-person', 'Tech', 'technical')
    assert RoutedCase.objects.get().person.username == 'tech-person'
    ticket.assigned_to = staff['finance-person']  # a current copy still changes the holder
    ticket.save()
    assert RoutedCase.objects.get().person.username == 'finance-person'


# ------------------------------------------------------------------ what other agents can read


def test_the_plain_ticket_does_not_carry_the_finding(open_case, staff, as_agent):
    ticket = open_case('finance', summary='They dispute amount 4711').ticket
    ticket.refresh_from_db()
    assert '4711' not in ticket.description and 'Case' in ticket.description
    assert ticket.routed_case.evidence.get().summary == 'They dispute amount 4711'
    reply = as_agent(staff['finance-person'], mcp_tools.list_my_cases)
    assert '4711' in json.dumps(reply)
    assert not TicketComment.objects.exists()

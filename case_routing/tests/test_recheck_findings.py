"""Findings of the re-check of 27 December 2026 (N1 to N9)."""
from datetime import timedelta
from unittest import mock

import pytest
from django.core import mail

from case_routing import mcp_tools
from case_routing.models import CaseEvidence, CaseRoutingRule, RoutedCase
from case_routing.notifications import run, told_state
from case_routing.routing import setup_problems
from case_routing.services import (
    CaseError, add_case_note, hand_over_case, rekey_moved_cases, resolve_case,
)
from case_routing.tests.conftest import make_user
from case_routing.tests.test_review_findings import SEND, at, gmail, moment, opened_over_mcp
from crm_app.models import Company, Ticket


def subjects():
    return [message.subject.split('] ')[1].split(':')[0] for message in mail.outbox]


def close_account(user):
    user.is_active = False
    user.save()


def reopen():
    ticket = Ticket.objects.get()
    ticket.status = 'assigned'
    ticket.save()
    return RoutedCase.objects.get()


# ------------------------------------------------------------------ N1. a second run over a source


def test_n1_a_source_first_unclear_and_then_understood_is_a_repeat(staff, rules, company, as_agent):
    first = opened_over_mcp(as_agent, staff['mail-reader'], company, topic='unclear')
    again = opened_over_mcp(as_agent, staff['mail-reader'], company, topic='technical')
    assert (again['ok'], again['outcome'], again['case']) == (True, 'replayed', first['case'])
    resolve_case(first['case'], actor=staff['operations-person'], note='Done')
    assert opened_over_mcp(as_agent, staff['mail-reader'], company)['outcome'] == 'already_resolved'
    assert (Ticket.objects.count(), CaseEvidence.objects.count()) == (1, 1)


def test_n1_same_matter_makes_any_topic_a_repeat(open_case):
    open_case(source=gmail('1'))
    assert open_case('finance', source=gmail('1'), different_topic='same_matter').outcome == 'replayed'
    with pytest.raises(CaseError):
        open_case('finance', source=gmail('1'), different_topic='new_case')


@pytest.mark.parametrize('before, after', [('', 'thread-1'), ('thread-1', ''), ('thread-1', 'thread-2')])
def test_n1_only_another_matter_name_is_a_repeat(open_case, before, after):
    open_case(source=gmail('1'), matter_key=before)
    assert open_case(source=gmail('1'), matter_key=after).outcome == 'replayed'


def test_n1_the_refusal_first_says_that_nothing_more_is_needed(staff, rules, company, as_agent):
    opened_over_mcp(as_agent, staff['mail-reader'], company)
    refused = opened_over_mcp(as_agent, staff['mail-reader'], company, topic='finance')
    assert refused['code'] == 'source_used_for_other_matter'
    assert refused['detail'].startswith('If this is the same matter, nothing more is needed')
    assert '#invoice' in refused['detail']
    again = opened_over_mcp(as_agent, staff['mail-reader'], company)
    assert again['detail'].startswith('If this is the same matter, nothing more is needed')
    assert 'nothing more is needed' in ' '.join(mcp_tools.open_case.__doc__.split())


# ------------------------------------------------------------------ N2 and N7. new information


@pytest.mark.parametrize('answer', [dict(note='On it'), dict(note='Checking', status='in_progress')])
def test_n2_new_evidence_on_a_case_being_worked_on_is_announced(open_case, staff, answer):
    case = at(7, 9, lambda: open_case(source=gmail('1'), matter_key='m')).case
    at(7, 10, run)
    at(7, 11, lambda: add_case_note(case, actor=staff['tech-person'], **answer))
    at(7, 12, lambda: open_case(source=gmail('2', quote='Now the pool too'), matter_key='m'))
    at(7, 13, run)
    assert subjects() == ['New case', 'New information']
    assert 'Now the pool too' in mail.outbox[1].body


def test_n2_an_answer_without_a_new_status_counts_too(open_case, staff):
    case = at(7, 9, lambda: open_case(source=gmail('1'), matter_key='m')).case
    at(7, 10, run)
    at(7, 11, lambda: case.ticket.comments.create(author=staff['tech-person'], text='Seen'))
    assert Ticket.objects.get().status == 'assigned'
    at(7, 12, lambda: open_case(source=gmail('2'), matter_key='m'))
    at(7, 13, run)
    assert subjects() == ['New case', 'New information']


def test_n2_a_repeated_source_is_no_news(open_case, staff):
    case = at(7, 9, lambda: open_case(source=gmail('1'), matter_key='m')).case
    at(7, 10, run)
    at(7, 11, lambda: add_case_note(case, actor=staff['tech-person'], note='On it'))
    at(7, 12, lambda: open_case(source=gmail('1'), matter_key='m'))
    at(7, 13, run)
    assert subjects() == ['New case']


def test_n7_a_busy_thread_makes_one_email_until_it_is_answered(open_case, staff):
    case = at(7, 9, lambda: open_case(source=gmail('0'), matter_key='m')).case
    at(7, 9, run, minute=5)
    at(7, 9, lambda: add_case_note(case, actor=staff['tech-person'], note='Asked', status='pending'), minute=30)
    for hour in range(10, 19):
        priority = 'high' if hour == 15 else 'medium'  # raised, but not to urgent
        at(7, hour, lambda: open_case(source=gmail(f'x{hour}'), matter_key='m', priority=priority), minute=5)
        at(7, hour, run, minute=10)
    assert subjects() == ['New case', 'New information']
    at(8, 9, lambda: add_case_note(case, actor=staff['tech-person'], note='Asked again'))
    at(8, 10, lambda: open_case(source=gmail('y'), matter_key='m'))
    at(8, 11, run)
    assert subjects() == ['New case', 'New information', 'New information']


def test_n7_urgent_always_goes_out(open_case, staff):
    case = at(7, 9, lambda: open_case(source=gmail('0'), matter_key='m')).case
    at(7, 9, run, minute=5)
    at(7, 9, lambda: add_case_note(case, actor=staff['tech-person'], note='Asked', status='pending'), minute=30)
    at(7, 11, lambda: open_case(source=gmail('1'), matter_key='m'))
    at(7, 11, run, minute=5)
    at(7, 11, lambda: open_case(source=gmail('2'), matter_key='m', priority='urgent'), minute=10)
    at(7, 11, run, minute=15)
    at(7, 11, lambda: open_case(source=gmail('3'), matter_key='m', priority='urgent'), minute=20)
    at(7, 11, run, minute=25)
    assert subjects() == ['New case', 'New information', 'New information']


def test_n7_urgent_stays_within_the_hourly_cap(open_case):
    for n in range(5):
        at(7, 10, lambda: open_case(source=gmail(f'a{n}'), matter_key=f'm{n}', priority='low'))
    at(7, 10, run, minute=1)
    for n in range(5):
        at(7, 12, lambda: open_case(source=gmail(f'b{n}'), matter_key=f'm{n}', priority='urgent'), minute=n * 5)
        at(7, 12, run, minute=n * 5 + 1)
    assert len(mail.outbox) == 1 + 3


def agent_case(open_case, staff):
    """An agent works on it; the person behind it was told once and is silent."""
    case = at(7, 9, lambda: open_case('renewal', source=gmail('0'), matter_key='m')).case
    at(7, 9, run, minute=5)
    for hour in (10, 12, 14):  # the agent answers each time
        at(7, hour, lambda: add_case_note(case, actor=staff['renewals-agent'], note='Noted'))
        at(7, hour, lambda: open_case('renewal', source=gmail(f'x{hour}'), matter_key='m'), minute=30)
        at(7, hour, run, minute=45)
    return case


def test_n7_an_agents_answers_do_not_bring_the_person_more_emails(open_case, staff):
    case = agent_case(open_case, staff)
    assert subjects() == ['New case', 'New information']
    assert at(7, 15, lambda: told_state(RoutedCase.objects.get()))['state'] == 'told'
    at(7, 16, lambda: case.ticket.comments.create(author=staff['renewals-person'], text='Thanks'))
    at(7, 17, lambda: open_case('renewal', source=gmail('y'), matter_key='m'))
    at(7, 18, run)
    assert subjects() == ['New case', 'New information', 'New information']


def test_n7_urgent_reaches_the_person_behind_a_busy_agent(open_case, staff):
    case = agent_case(open_case, staff)
    at(7, 15, lambda: add_case_note(case, actor=staff['renewals-agent'], note='Noted'))
    at(7, 15, lambda: open_case('renewal', source=gmail('u'), matter_key='m', priority='urgent'), minute=10)
    # Before the email leaves, the agent answers and one more email comes in: still announced.
    at(7, 15, lambda: add_case_note(case, actor=staff['renewals-agent'], note='Noted'), minute=20)
    at(7, 15, lambda: open_case('renewal', source=gmail('v'), matter_key='m'), minute=30)
    at(7, 16, run)
    at(7, 17, run)
    assert subjects() == ['New case', 'New information', 'New information']


def test_n7_a_silent_agent_still_brings_a_reminder(open_case, staff):
    agent_case(open_case, staff)
    for day in (8, 9, 10, 11, 14):
        at(day, 12, run)
    assert subjects() == ['New case', 'New information', 'Reminder']


# ------------------------------------------------------------------ N3 and N8. the key of a matter


@pytest.mark.parametrize('topic', ['technical', 'finance'])
def test_n3_a_case_closed_past_the_signals_frees_its_matter(open_case, topic):
    first = open_case(source=gmail('1'), matter_key='m').case
    Ticket.objects.update(status='closed')
    result = open_case(topic, source=gmail('2'), matter_key='m')
    assert (result.outcome, result.case.previous_case_id) == ('opened', first.pk)
    first.refresh_from_db()
    assert first.open_key is None


def two_open_cases_of_one_matter(open_case, company, group_hotel):
    stays = open_case(source=gmail('g'), matter_key='m', company=group_hotel).case
    moved = open_case(source=gmail('1'), matter_key='m').case
    Ticket.objects.filter(pk=moved.ticket_id).update(company=group_hotel)
    assert rekey_moved_cases(group_hotel)['conflicts'] == [moved.ticket.ticket_number]
    return stays, moved


@pytest.mark.parametrize('close', ['resolve', 'update', 'delete'])
def test_n8_the_other_case_takes_the_matter_over(open_case, company, group_hotel, staff, close):
    stays, moved = two_open_cases_of_one_matter(open_case, company, group_hotel)
    if close == 'resolve':
        resolve_case(stays, actor=staff['tech-person'], note='Done')
        moved.refresh_from_db()
        assert moved.open_key is not None
    elif close == 'update':
        Ticket.objects.filter(pk=stays.ticket_id).update(status='closed')
    else:
        stays.ticket.delete()
    result = open_case(source=gmail('3'), matter_key='m', company=group_hotel)
    assert (result.outcome, result.case.pk) == ('updated', moved.pk)


def test_n8_also_when_the_other_case_moves_to_another_company(open_case, company, group_hotel):
    stays, moved = two_open_cases_of_one_matter(open_case, company, group_hotel)
    stays.ticket.company = Company.objects.create(name='Example Third Hotel', billing_entity='BMAsia Limited')
    stays.ticket.save()
    assert open_case(source=gmail('3'), matter_key='m', company=group_hotel).case.pk == moved.pk


# ------------------------------------------------------------------ N4. closed accounts


def test_n4_a_reopened_case_of_a_closed_account_is_passed_on(open_case, staff):
    case = open_case().case
    resolve_case(case, actor=staff['tech-person'], note='Done')
    close_account(staff['tech-person'])
    case = reopen()
    assert case.person.username == Ticket.objects.get().assigned_to.username == 'operations-person'


def test_n4_a_reopened_case_goes_to_the_person_behind_a_closed_agent(open_case, staff):
    case = open_case('renewal').case
    resolve_case(case, actor=staff['renewals-person'], note='Done')
    close_account(staff['renewals-agent'])
    case = reopen()
    assert (case.agent, case.person.username) == (None, 'renewals-person')
    assert Ticket.objects.get().assigned_to.username == 'renewals-person'


@pytest.mark.parametrize('fallback, holder', [(True, 'operations-person'), (False, 'tech-person')])
def test_n4_a_case_given_to_a_closed_account_is_passed_on(open_case, staff, rules, fallback, holder):
    open_case()
    if not fallback:
        rules['unclear'].delete()
    close_account(staff['renewals-person'])
    ticket = Ticket.objects.get()
    ticket.assigned_to = staff['renewals-person']
    ticket.save()
    case = RoutedCase.objects.get()
    assert case.person.username == Ticket.objects.get().assigned_to.username == holder
    assert ticket.assigned_to.username == holder  # also on the copy that was saved
    assert not case.assigned_by_person


def test_n4_a_reopened_case_of_a_deleted_account_is_passed_on(open_case, staff):
    case = open_case().case
    resolve_case(case, actor=staff['operations-person'], note='Done')
    staff['tech-person'].delete()
    assert reopen().person.username == Ticket.objects.get().assigned_to.username == 'operations-person'


def test_n4_without_any_active_account_the_save_still_works(open_case, staff, rules):
    case = open_case().case
    resolve_case(case, actor=staff['tech-person'], note='Done')
    rules['unclear'].delete()
    close_account(staff['tech-person'])
    assert reopen().person.username == 'tech-person'


# ------------------------------------------------------------------ N5. moved while closed


def moved_while_closed(case, staff, company):
    resolve_case(case, actor=staff['tech-person'], note='Done')
    ticket = Ticket.objects.get()
    ticket.company = company
    ticket.save()


def test_n5_a_case_moved_while_closed_is_routed_again_when_reopened(open_case, staff, group_hotel):
    case = open_case().case
    moved_while_closed(case, staff, group_hotel)
    assert RoutedCase.objects.get().person.username == 'tech-person'  # closed: nothing changes hands
    case = reopen()
    assert (case.agent.username, case.person.username) == ('music-agent', 'operations-person')
    assert Ticket.objects.get().assigned_to.username == 'music-agent'
    # Once: a later save leaves the case where a handover put it.
    hand_over_case(case, actor=staff['music-agent'], reason='Please decide', to_person=True)
    reopen()
    assert RoutedCase.objects.get().agent is None


def test_n5_also_after_a_company_merge(open_case, staff, group_hotel):
    case = open_case().case
    resolve_case(case, actor=staff['tech-person'], note='Done')
    Ticket.objects.update(company=group_hotel)
    rekey_moved_cases(group_hotel)
    assert reopen().agent.username == 'music-agent'


def test_n5_not_when_a_person_chose_the_holder(open_case, staff, group_hotel):
    case = open_case().case
    ticket = Ticket.objects.get()
    ticket.assigned_to = staff['renewals-person']
    ticket.save()
    moved_while_closed(case, staff, group_hotel)
    assert reopen().person.username == 'renewals-person'


def test_n5_reopened_without_a_move_the_case_stays(open_case, staff, rules):
    case = open_case().case
    rules['technical'].person = staff['finance-person']
    rules['technical'].save()
    resolve_case(case, actor=staff['tech-person'], note='Done')
    assert reopen().person.username == 'tech-person'


# ------------------------------------------------------------------ N6. an urgent email that may be lost


def hours_until_the_reminder(priority, open_case, failure):
    at(7, 9, lambda: open_case(priority=priority))
    with failure:
        try:
            at(7, 10, run)
        except KeyboardInterrupt:
            pass
    for quarter in range(1, 400):
        now = moment(7, 10) + timedelta(minutes=15 * quarter)
        with mock.patch('django.utils.timezone.now', return_value=now):
            run()
        if mail.outbox:
            return quarter / 4
    return None


LOST = mock.patch(SEND, side_effect=TimeoutError())
KILLED = mock.patch('case_routing.notifications._send', side_effect=KeyboardInterrupt)


@pytest.mark.parametrize('failure', [LOST, KILLED])
def test_n6_a_lost_urgent_email_is_made_up_for_within_the_hour(open_case, failure):
    assert hours_until_the_reminder('urgent', open_case, failure) == 1
    assert subjects() == ['Reminder']


def test_n6_other_cases_and_confirmed_emails_wait_as_before(open_case):
    assert hours_until_the_reminder('medium', open_case, LOST) == 48
    mail.outbox.clear()
    at(14, 10, lambda: open_case(priority='urgent'))
    at(14, 11, run)
    at(14, 13, run)
    at(15, 13, run)
    assert subjects() == ['New case']


# ------------------------------------------------------------------ N9. the warning about an agent


def test_n9_the_warning_is_true_with_and_without_a_person(staff, rules):
    CaseRoutingRule.objects.create(name='Sales', topic='sales', agent=staff['tech-person'],
                                   person=make_user('sales-person'))
    warning, = [line for line in setup_problems() if 'Sales' in line and 'agent account' in line]
    assert 'nobody' not in warning
    assert 'An agent gets no emails' in warning

"""Opening, updating, resolving and handing over; the ticket page; the switch."""
from datetime import datetime

import pytest
from django.core import mail
from django.test import override_settings

from case_routing.models import CaseEvidence, CaseRoutingRule, RoutedCase
from case_routing.services import (
    CaseError, CaseSource, add_case_note, get_case, hand_over_case, resolve_case,
)
from crm_app.models import AuditLog, Company, Contract, Ticket, TicketComment

EMAIL = CaseSource('gmail', '<one@mail.example>', quote='No music')
LATER = CaseSource('gmail', '<two@mail.example>', quote='Still no music')


@pytest.mark.parametrize('switch', [False, None, 'True', 1])
def test_while_the_switch_is_off_nothing_is_written(open_case, staff, switch):
    case = open_case().case
    before = (Ticket.objects.count(), CaseEvidence.objects.count(), TicketComment.objects.count(),
              AuditLog.objects.count())
    with override_settings(CASE_ROUTING_ENABLED=switch):
        results = [open_case(), add_case_note(case, actor=staff['tech-person'], note='x'),
                   resolve_case(case, actor=staff['tech-person'], note='x'),
                   hand_over_case(case, actor=staff['tech-person'], reason='x', to_person=True)]
    assert {result.outcome for result in results} == {'disabled'}
    assert before == (Ticket.objects.count(), CaseEvidence.objects.count(), TicketComment.objects.count(),
                      AuditLog.objects.count())


def test_no_ticket_route_sends_an_email(open_case, staff):
    case = open_case().case
    hand_over_case(case, actor=staff['tech-person'], reason='Wrong desk', topic='renewal')
    add_case_note(case, actor=staff['renewals-agent'], note='Asked')
    resolve_case(case, actor=staff['renewals-agent'], note='Done')
    assert mail.outbox == []


def test_the_same_source_never_makes_a_second_case(open_case):
    first = open_case(source=EMAIL)
    again = open_case('renewal', source=EMAIL, subject='Worded differently')
    assert (again.outcome, again.case.pk) == ('replayed', first.case.pk)
    assert (Ticket.objects.count(), CaseEvidence.objects.count()) == (1, 1)


def test_the_same_matter_collects_evidence_on_one_case(open_case):
    first = open_case(source=EMAIL, matter_key='thread-1')
    second = open_case(source=LATER, matter_key='thread-1', priority='urgent')
    third = open_case(source=CaseSource('phone', 'call-1'), matter_key='thread-1', priority='low')
    assert [r.outcome for r in (first, second, third)] == ['opened', 'updated', 'updated']
    ticket = Ticket.objects.get()
    assert ticket.priority == 'urgent'  # raised, never lowered
    assert ticket.routed_case.evidence.count() == 3


def test_the_same_matter_at_another_company_is_another_case(open_case, company, group_hotel):
    open_case(source=EMAIL, matter_key='thread-1')
    assert open_case(source=EMAIL, matter_key='thread-1', company=group_hotel).outcome == 'opened'
    assert Ticket.objects.count() == 2


def test_an_idempotency_key_answers_with_the_same_case_and_never_hides_another_finding(open_case):
    first = open_case(source=EMAIL, idempotency_key='run-1')
    assert open_case(source=EMAIL, idempotency_key='run-1').case.pk == first.case.pk
    with pytest.raises(CaseError) as refused:
        open_case(source=LATER, idempotency_key='run-1')
    assert refused.value.code == 'idempotency_conflict'


def test_a_closed_matter_opens_a_new_case_only_for_a_new_source(open_case, staff):
    first = open_case(source=EMAIL, matter_key='thread-1').case
    assert resolve_case(first, actor=staff['tech-person'], note='Restarted the player').outcome == 'resolved'
    assert open_case(source=EMAIL, matter_key='thread-1').outcome == 'already_resolved'
    new = open_case(source=LATER, matter_key='thread-1')
    assert (new.outcome, new.case.previous_case_id) == ('opened', first.pk)
    assert Ticket.objects.count() == 2


def test_resolving_twice_changes_nothing_the_second_time(open_case, staff):
    case = open_case().case
    resolve_case(case, actor=staff['tech-person'], note='Fixed')
    assert resolve_case(case, actor=staff['tech-person'], note='Fixed').outcome == 'already_resolved'
    assert TicketComment.objects.count() == 1
    assert Ticket.objects.get().resolved_at is not None


def test_a_case_about_a_cancellation_leaves_the_contract_alone(open_case, company):
    from datetime import date
    contract = Contract.objects.create(company=company, contract_number='EX-1', status='Active', value=100,
                                       start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))
    open_case('renewal', subject='Guest wants to cancel', summary='They ask to cancel and for a lower price.')
    contract.refresh_from_db()
    assert (contract.status, contract.value) == ('Active', 100)


def test_text_from_outside_is_stored_as_text(open_case):
    result = open_case(subject='Hi\r\nBcc: x', summary='<img src=x onerror=alert(1)>\n\nR&D <b>now</b>')
    ticket = Ticket.objects.get()
    assert ticket.subject == 'Hi Bcc: x'
    assert ticket.description == ('<p>&lt;img src=x onerror=alert(1)&gt;</p>'
                                  '<p>R&amp;D &lt;b&gt;now&lt;/b&gt;</p>')
    assert result.case.evidence.get().summary.startswith('<img')  # plain text; the page escapes it


@pytest.mark.parametrize('fields', [
    {'topic': 'invoices'}, {'priority': 'asap'}, {'subject': ' '}, {'summary': ''}, {'company': 'nope'},
    {'source': CaseSource('gmail', '')}, {'source': CaseSource('fax', '1')},
    {'source': CaseSource('gmail', '1', url='javascript:alert(1)')},
    {'source': CaseSource('gmail', '1', url='https://user@evil.example/')},
    {'source': CaseSource('gmail', '1', occurred_at=datetime(2026, 12, 1))},
    {'matter_key': 'x' * 201}, {'idempotency_key': 'x' * 201},
])
def test_unusable_input_is_refused(open_case, fields):
    with pytest.raises(CaseError) as refused:
        open_case(**{'topic': 'technical', **fields})
    assert refused.value.code == 'invalid'
    assert Ticket.objects.count() == 0


def test_a_zone_or_contact_of_another_company_is_refused(open_case, group_hotel):
    from crm_app.models import Contact
    stranger = Contact.objects.create(company=group_hotel, name='Pat Example', email='pat@hotel.example')
    with pytest.raises(CaseError):
        open_case(contact=stranger)


def test_a_first_note_by_the_holder_starts_the_case(open_case, staff):
    case = open_case('music_design').case
    add_case_note(case, actor=staff['mail-reader'], note='One more email came in')
    assert Ticket.objects.get().status == 'assigned'
    add_case_note(case, actor=staff['music-agent'], note='Looking at it')
    assert Ticket.objects.get().status == 'in_progress'
    assert all(comment.is_internal for comment in TicketComment.objects.all())


def test_handing_over_by_topic_and_to_the_person(open_case, staff):
    case = open_case('music_design').case
    moved = hand_over_case(case, actor=staff['music-agent'], reason='The player is offline', topic='technical').case
    ticket = Ticket.objects.get()
    assert (moved.person.username, moved.agent, ticket.category, ticket.assigned_team) == (
        'tech-person', None, 'technical', 'Tech')
    other = open_case('renewal').case
    moved = hand_over_case(other, actor=staff['renewals-agent'], reason='They ask for a discount', to_person=True).case
    assert (moved.agent, moved.ticket.assigned_to.username, moved.assignment_no) == (None, 'renewals-person', 2)


def test_a_group_case_cannot_be_handed_to_the_technical_desk(open_case, staff, group_hotel):
    case = open_case('technical', company=group_hotel).case
    with pytest.raises(CaseError) as refused:
        hand_over_case(case, actor=staff['music-agent'], reason='Player offline', topic='technical')
    assert refused.value.code == 'same_holder'


# ------------------------------------------------------------------ the ticket leads


def test_closing_and_reopening_on_the_ticket_page(open_case):
    case = open_case(source=EMAIL, matter_key='thread-1').case
    ticket = Ticket.objects.get()
    ticket.status = 'closed'
    ticket.save()
    assert RoutedCase.objects.get().open_key is None
    ticket.status = 'in_progress'
    ticket.save()
    assert open_case(source=LATER, matter_key='thread-1').case.pk == case.pk


def test_reopening_next_to_a_newer_case_keeps_one_case_per_matter(open_case, staff):
    old = open_case(source=EMAIL, matter_key='thread-1').case
    resolve_case(old, actor=staff['tech-person'], note='Fixed')
    new = open_case(source=LATER, matter_key='thread-1').case
    ticket = Ticket.objects.get(pk=old.ticket_id)
    ticket.status = 'in_progress'
    ticket.save()
    added = open_case(source=CaseSource('gmail', '<three@mail.example>'), matter_key='thread-1')
    assert added.case.pk == new.pk


def test_a_person_can_give_a_case_to_anyone(open_case, staff):
    open_case()
    ticket = Ticket.objects.get()
    ticket.assigned_to = staff['finance-person']
    ticket.save()
    case = RoutedCase.objects.get()
    assert (case.person.username, case.agent, case.assigned_by_person, case.assignment_no) == (
        'finance-person', None, True, 2)
    ticket.assigned_to = staff['renewals-agent']
    ticket.save()
    case = RoutedCase.objects.get()
    assert (case.agent.username, case.person.username) == ('renewals-agent', 'finance-person')


def test_an_unassigned_case_goes_to_the_person_for_unclear_cases(open_case):
    open_case('technical')
    ticket = Ticket.objects.get()
    ticket.assigned_to, ticket.assigned_team = None, ''
    ticket.save()
    assert ticket.assigned_to.username == 'operations-person'
    ticket.refresh_from_db()
    assert (ticket.assigned_to.username, ticket.assigned_team) == ('operations-person', 'Admin')


def test_an_unassigned_case_keeps_its_holder_when_nobody_is_set_for_unclear_cases(open_case):
    open_case('technical')
    CaseRoutingRule.objects.filter(topic='unclear').update(is_active=False)
    ticket = Ticket.objects.get()
    ticket.assigned_to = None
    ticket.save()
    ticket.refresh_from_db()
    assert ticket.assigned_to.username == 'tech-person'


def test_plain_tickets_are_left_alone(company, staff):
    ticket = Ticket.objects.create(company=company, subject='By hand', description='x', assigned_to=staff['tech-person'])
    ticket.assigned_to = None
    ticket.save()
    ticket.refresh_from_db()
    assert ticket.assigned_to is None
    with pytest.raises(CaseError):
        get_case(ticket)


def test_a_company_with_its_own_rule_is_not_deleted_silently(rules, group_hotel):
    from django.db.models import ProtectedError
    with pytest.raises(ProtectedError):
        Company.objects.get(pk=group_hotel.parent_company_id).delete()

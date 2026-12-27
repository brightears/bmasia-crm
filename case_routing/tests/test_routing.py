"""Who gets a case: topic rules, company rules, and always somebody."""
import pytest

from case_routing.models import CaseRoutingRule
from case_routing.routing import setup_problems
from case_routing.services import CaseError
from crm_app.models import Company, Ticket


@pytest.mark.parametrize('topic, holder, behind, category, team', [
    ('technical', 'tech-person', None, 'technical', 'Tech'),
    ('music_design', 'music-agent', 'operations-person', 'zone_config', 'Music'),
    ('renewal', 'renewals-agent', 'renewals-person', 'account', 'Sales'),
    ('finance', 'finance-person', None, 'billing', 'Finance'),
    ('unclear', 'operations-person', None, 'general', 'Admin'),
])
def test_each_topic_goes_to_its_rule(open_case, topic, holder, behind, category, team):
    result = open_case(topic)
    ticket = Ticket.objects.get()
    assert result.outcome == 'opened'
    assert (ticket.assigned_to.username, ticket.category, ticket.assigned_team, ticket.status) == (
        holder, category, team, 'assigned')
    assert (result.case.person.username if result.case.agent else None) == behind
    assert result.case.reason


@pytest.mark.parametrize('topic', ['technical', 'finance', 'renewal', 'unclear', 'sales'])
def test_a_company_rule_beats_every_topic_rule_for_the_whole_group(open_case, group_hotel, topic):
    for company in (group_hotel, group_hotel.parent_company):
        case = open_case(topic, company=company).case
        assert case.agent.username == 'music-agent'
        assert case.ticket.assigned_team == 'Music'
        assert 'Holiday group' in case.reason


def test_a_company_rule_for_the_topic_beats_one_for_every_topic(open_case, group_hotel, staff):
    CaseRoutingRule.objects.create(name='Group invoices', company=group_hotel.parent_company, topic='finance',
                                   person=staff['finance-person'])
    assert open_case('finance', company=group_hotel).case.person.username == 'finance-person'
    assert open_case('technical', company=group_hotel).case.agent.username == 'music-agent'


def test_a_company_rule_without_active_accounts_never_falls_back_to_the_topic_rule(open_case, group_hotel, staff):
    for name in ('music-agent', 'operations-person'):
        staff[name].is_active = False
        staff[name].save()
    CaseRoutingRule.objects.filter(topic='unclear').update(person=staff['renewals-person'])
    case = open_case('technical', company=group_hotel).case
    assert case.person.username == 'renewals-person'
    assert case.ticket.assigned_team != 'Tech'


def test_a_topic_without_a_rule_goes_to_the_person_for_unclear_cases(open_case):
    case = open_case('sales').case
    assert case.person.username == 'operations-person'
    assert 'no rule for sales cases' in case.reason


def test_an_inactive_agent_leaves_the_case_with_the_person(open_case, staff):
    staff['renewals-agent'].is_active = False
    staff['renewals-agent'].save()
    case = open_case('renewal').case
    assert (case.agent, case.person.username) == (None, 'renewals-person')


def test_without_any_owner_nothing_is_opened(open_case, staff):
    CaseRoutingRule.objects.filter(topic__in=['technical', 'unclear']).update(is_active=False)
    with pytest.raises(CaseError) as refused:
        open_case('technical')
    assert refused.value.code == 'no_owner'
    assert Ticket.objects.count() == 0
    assert any('unclear cases' in problem for problem in setup_problems())


def test_a_group_that_points_at_itself_does_not_hang(open_case, company):
    other = Company.objects.create(name='Example Loop', billing_entity='BMAsia Limited', parent_company=company)
    Company.objects.filter(pk=company.pk).update(parent_company=other)
    company.refresh_from_db()
    assert open_case('technical', company=company).outcome == 'opened'

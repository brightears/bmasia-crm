"""Renewal differences go to whoever has renewals; new sign-ups to whoever has sign-ups. Never twice."""
from datetime import date, timedelta

import pytest
from django.utils import timezone
from django.test import override_settings

from beat_breeze_link.models import BeatBreezeAccount, BeatBreezeLink
from beat_breeze_link.tests.conftest import account, contract, website, zone
from case_routing.models import RoutedCase
from case_routing.services import resolve_case
from crm_app.models import Company

SOON = dict(ends_on='2027-01-14', music_stops_on='2027-01-21')
CAFE = dict(origin='self_signup', signed_up_at='2027-01-02T04:30:00+00:00', state='trial', plan='subscription',
            zones=[zone('Main', 'Example Cafe')], owner_email='owner@cafe.example')


def link(name, company):
    BeatBreezeLink.objects.create(account=BeatBreezeAccount.objects.get(name=name), company=company)


def open_cases(topic):
    return list(RoutedCase.objects.filter(topic=topic).exclude(ticket__status__in=('resolved', 'closed')))


@pytest.fixture
def renewed(beat_breeze, hotel, cases_on):
    beat_breeze.report(account(**SOON))
    link('Example Riverside Hotel', hotel)
    contract(hotel, 'EX-1', date(2028, 1, 13))
    beat_breeze.report(account(**SOON))
    return hotel


def test_a_renewal_that_is_only_in_the_crm_goes_to_the_renewals_agent_and_person(renewed):
    case, = open_cases('renewal')
    assert (case.agent.username, case.person.username) == ('renewals-agent', 'renewals-lead')
    assert case.ticket.company == renewed and case.ticket.priority == 'high'
    assert 'stops on 21 Jan 2027' in case.evidence.get().summary


def test_the_same_difference_is_handed_over_once_also_after_it_was_closed(renewed, beat_breeze, cases_on):
    beat_breeze.report(account(**SOON))
    case, = open_cases('renewal')
    assert case.evidence.count() == 1
    resolve_case(case, actor=cases_on['renewals-lead'], note='Checked.')
    beat_breeze.report(account(**SOON))
    assert open_cases('renewal') == []


def test_it_closes_by_itself_when_both_agree(renewed, beat_breeze):
    beat_breeze.report(account(ends_on='2028-01-14', music_stops_on='2028-01-21'))
    assert open_cases('renewal') == []


def test_a_solved_difference_that_returns_is_handed_over_again(renewed, beat_breeze, monkeypatch):
    beat_breeze.report(account(ends_on='2028-01-14', music_stops_on='2028-01-21'))
    assert BeatBreezeAccount.objects.get().differs_since == {}
    later = timezone.now() + timedelta(hours=1)
    monkeypatch.setattr('beat_breeze_link.cases.timezone.now', lambda: later)
    beat_breeze.report(account(**SOON))  # the renewal was undone: the same dates as before
    case, = open_cases('renewal')
    assert case.ticket.priority == 'high'


def test_it_comes_back_when_it_becomes_urgent(beat_breeze, hotel, cases_on, monkeypatch):
    later = dict(ends_on='2027-03-01', music_stops_on='2027-03-08')
    beat_breeze.report(account(**later))
    link('Example Riverside Hotel', hotel)
    contract(hotel, 'EX-1', date(2028, 2, 28))
    beat_breeze.report(account(**later))
    case, = open_cases('renewal')
    assert case.ticket.priority == 'medium'
    monkeypatch.setattr('beat_breeze_link.compare.business_today', lambda: date(2027, 2, 10))
    beat_breeze.report(account(**later))
    case, = open_cases('renewal')
    assert case.ticket.priority == 'high' and case.evidence.count() == 2


def test_a_sign_up_goes_to_the_person_for_sign_ups_and_closes_when_it_is_linked(beat_breeze, cases_on):
    beat_breeze.report(account())
    for _ in range(2):
        beat_breeze.report(account(), account('Example Cafe', **CAFE))
    case, = open_cases('self_signup')
    assert case.person.username == 'general-manager' and case.agent is None
    assert case.ticket.company.name == 'Our Own Company'
    assert case.ticket.subject == 'New self sign-up in Beat Breeze: Example Cafe'
    assert 'owner@cafe.example' in case.evidence.get().summary
    row = BeatBreezeAccount.objects.get(name='Example Cafe')
    answer = website(cases_on['general-manager']).post(f'/api/v1/beat-breeze/accounts/{row.pk}/create-client/', {}, format='json')
    assert answer.status_code == 201, answer.content
    assert open_cases('self_signup') == []


def test_accounts_of_the_first_report_and_of_staff_open_no_sign_up_case(beat_breeze, cases_on):
    beat_breeze.report(account('Example Cafe', **CAFE))
    beat_breeze.report(account('Example Cafe', **CAFE), account())
    assert RoutedCase.objects.count() == 0


def test_a_first_comparison_is_handed_over_in_portions_the_most_urgent_first(beat_breeze, cases_on, monkeypatch):
    monkeypatch.setattr('beat_breeze_link.conf.CASES_PER_RUN', 2)
    rows = [account(f'Example Hotel {n}', ends_on=f'2027-01-{20 - n}', music_stops_on=f'2027-01-{27 - n}') for n in range(5)]
    beat_breeze.report(*rows)
    for row in rows:
        company = Company.objects.create(name=row['name'], contracted_product='beatbreeze')
        contract(company, f"EX {row['name']}", date(2028, 1, 31))
        link(row['name'], company)
    beat_breeze.report(*rows)
    assert {case.ticket.company.name for case in open_cases('renewal')} == {'Example Hotel 4', 'Example Hotel 3'}
    for _ in range(3):
        beat_breeze.report(*rows)
    assert len(open_cases('renewal')) == 5


@pytest.mark.parametrize('off', [{'BEAT_BREEZE_CASES_ENABLED': False}, {'CASE_ROUTING_ENABLED': False},
                                 {'BEAT_BREEZE_CASE_USERNAME': 'nobody'}])
def test_switched_off_or_not_set_up_the_report_still_works(beat_breeze, hotel, cases_on, off):
    with override_settings(**off):
        beat_breeze.report(account(**SOON))
        link('Example Riverside Hotel', hotel)
        contract(hotel, 'EX-1', date(2028, 1, 13))
        beat_breeze.report(account(**SOON))
    assert RoutedCase.objects.count() == 0


def test_an_error_in_the_cases_does_not_lose_the_report(beat_breeze, monkeypatch):
    monkeypatch.setattr('beat_breeze_link.cases.update', lambda: 1 / 0)
    beat_breeze.report(account())
    assert BeatBreezeAccount.objects.count() == 1

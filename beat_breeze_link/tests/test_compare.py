"""Each way the two systems can disagree, and the cases that are no disagreement."""
from datetime import date

import pytest

from beat_breeze_link.models import BeatBreezeAccount, BeatBreezeLink
from beat_breeze_link.tests.conftest import account, contract
from crm_app.models import Company


def compared(beat_breeze, company, *companies, **fields):
    row = account(**fields)
    beat_breeze.report(row)
    for linked in (company, *companies):
        BeatBreezeLink.objects.get_or_create(account=BeatBreezeAccount.objects.get(pk=row['id']), company=linked)
    crm = beat_breeze.report(row)[row['id']]
    return [(item['kind'], item['level']) for item in crm['differences']], crm


def test_an_unlinked_account_gets_no_answer(beat_breeze, hotel):
    assert list(beat_breeze.report(account()).values()) == [None]


@pytest.mark.parametrize('crm_end, bb_end, stops, expected', [
    (date(2027, 1, 31), '2027-02-01', '2027-02-08', []),  # the same year, counted to the anniversary
    (date(2028, 1, 31), '2027-01-14', '2027-01-21', [('crm_later', 'high')]),
    (date(2028, 1, 31), '2026-12-30', '2027-01-06', [('crm_later', 'high')]),  # in its last 7 days
    (date(2028, 1, 31), '2026-11-30', '2026-12-07', [('crm_later', 'high')]),  # the music has stopped already
    (date(2028, 1, 31), '2027-06-01', '2027-06-08', [('crm_later', 'medium')]),
    (None, '2027-06-01', '2027-06-08', [('crm_later', 'medium')]),
    (date(2026, 11, 30), '2027-06-01', '2027-06-08', [('crm_ended', 'medium')]),
    (date(2027, 3, 31), '2027-06-01', '2027-06-08', [('beat_breeze_later', 'low')]),
])
def test_end_dates(beat_breeze, hotel, crm_end, bb_end, stops, expected):
    contract(hotel, 'EX-1', crm_end)
    assert compared(beat_breeze, hotel, ends_on=bb_end, music_stops_on=stops)[0] == expected


def test_the_text_says_when_the_music_stops(beat_breeze, hotel):
    contract(hotel, 'EX-1', date(2028, 1, 31))
    _, crm = compared(beat_breeze, hotel, ends_on='2027-01-14', music_stops_on='2027-01-21')
    assert crm['differences'][0]['text'] == ('The CRM contract runs until 31 Jan 2028, but the music in Beat Breeze stops '
                                             'on 21 Jan 2027.')
    assert crm['contract'] == {'number': 'EX-1', 'status': 'Active', 'starts_on': '2027-02-01', 'ends_on': '2028-01-31'}
    assert 'value' not in str(crm) and '100' not in str(crm)


def test_a_renewal_counts_once_it_is_active(beat_breeze, hotel):
    old = contract(hotel, 'EX-1', date(2027, 1, 31))
    new = contract(hotel, 'EX-2', date(2028, 1, 31), status='Sent', renewed_from=old)
    found, crm = compared(beat_breeze, hotel)
    assert found == [] and crm['pending']['number'] == 'EX-2' and crm['contract']['number'] == 'EX-1'
    new.status = 'Active'
    new.save()
    found, crm = compared(beat_breeze, hotel)
    assert found == [('crm_later', 'high')] and crm['pending'] is None and crm['other_contracts'] == 0


def test_cancelled_in_the_crm_while_the_music_plays(beat_breeze, hotel):
    contract(hotel, 'EX-1', date(2027, 1, 31), status='Cancelled')
    assert compared(beat_breeze, hotel)[0] == [('crm_cancelled', 'medium')]
    assert compared(beat_breeze, hotel, state='ended', ends_on='2026-12-01', music_stops_on='2026-12-08')[0] == []


def test_a_contract_that_renews_by_itself_is_no_risk(beat_breeze, hotel):
    term = contract(hotel, 'EX-1', date(2028, 1, 31))
    soon = dict(ends_on='2027-01-14', music_stops_on='2027-01-21', renews=True)
    assert compared(beat_breeze, hotel, **soon)[0] == []
    passed = dict(ends_on='2026-12-30', music_stops_on='2027-01-06', renews=True)
    assert compared(beat_breeze, hotel, **passed)[0] == [('crm_later', 'high')]
    term.status = 'Cancelled'
    term.save()
    found, crm = compared(beat_breeze, hotel, **soon)
    assert found == [('crm_cancelled', 'medium')] and 'renews by itself on 14 Jan 2027' in crm['differences'][0]['text']


def test_two_venues_under_one_client_are_left_to_a_person(beat_breeze, hotel):
    contract(hotel, 'EX-1', date(2027, 1, 31))
    contract(hotel, 'EX-2', date(2027, 8, 31))
    found, crm = compared(beat_breeze, hotel)
    assert found == [('several_terms', 'low')] and crm['other_contracts'] == 1


def test_zones(beat_breeze, hotel):
    term = contract(hotel, 'EX-1', date(2027, 1, 31))
    assert compared(beat_breeze, hotel, zones_allowed=3)[0] == [('zones', 'low')]
    for name in ('Lobby', 'Pool', 'Spa'):
        term.service_locations.create(location_name=name, platform='beatbreeze')
    found, crm = compared(beat_breeze, hotel, zones_allowed=3)
    assert found == [] and (crm['zones'], crm['zones_source']) == (3, 'contract locations')


def test_zones_are_not_compared_when_the_crm_has_no_number_or_the_client_has_more_accounts(beat_breeze, hotel):
    contract(hotel, 'EX-1', date(2027, 1, 31))
    beat_breeze.report(account('Example Annex'))
    BeatBreezeLink.objects.create(account=BeatBreezeAccount.objects.get(name='Example Annex'), company=hotel)
    both = [account(zones_allowed=9), account('Example Annex')]
    BeatBreezeLink.objects.create(account=BeatBreezeAccount.objects.create(
        id=both[0]['id'], name='x', signed_up_at='2026-02-01T04:00:00Z', state='live', plan='contract',
        last_run=both[0]['id'], last_seen_at='2026-02-01T04:00:00Z'), company=hotel)
    crm = beat_breeze.report(*both)[both[0]['id']]
    assert crm['differences'] == [] and crm['shared_with'] == 1
    other = Company.objects.create(name='Example Spa', contracted_product='beatbreeze')
    contract(other, 'EX-3', date(2027, 1, 31))
    assert compared(beat_breeze, other, name='Example Spa', zones_allowed=9)[0] == []


def test_an_account_of_two_clients_adds_their_zones(beat_breeze, hotel):
    other = Company.objects.create(name='Example Spa', contracted_product='beatbreeze', contracted_zone_count=4)
    contract(hotel, 'EX-1', date(2027, 1, 31))
    contract(other, 'EX-2', date(2027, 2, 1))
    found, crm = compared(beat_breeze, hotel, other, zones_allowed=6)
    assert found == [] and crm['zones'] == 6 and len(crm['companies']) == 2


def test_soundtrack_and_one_off_contracts_do_not_count(beat_breeze, hotel):
    contract(hotel, 'EX-S', date(2029, 1, 31), service_type='soundtrack_essential_yearly')
    contract(hotel, 'EX-O', date(2029, 1, 31), service_type='one_time_setup')
    assert compared(beat_breeze, hotel)[0] == [('no_contract', 'low')]
    contract(hotel, 'EX-1', date(2027, 1, 31))
    assert compared(beat_breeze, hotel)[0] == []


def test_a_contract_without_a_product_is_used_and_marked(beat_breeze, hotel):
    hotel.contracted_product = ''
    hotel.save()
    contract(hotel, 'EX-1', date(2027, 1, 31), service_type='')
    found, crm = compared(beat_breeze, hotel)
    assert found == [] and crm['product_unsure'] is True


def test_plans_without_a_contract(beat_breeze, hotel):
    card = dict(plan='subscription', ends_on='2027-01-20', music_stops_on=None, zones_allowed=None)
    assert compared(beat_breeze, hotel, **card)[0] == []
    contract(hotel, 'EX-1', date(2028, 1, 31))
    assert compared(beat_breeze, hotel, **card)[0] == []
    nothing = dict(plan='none', state='not_live', starts_on=None, ends_on=None, music_stops_on=None)
    assert compared(beat_breeze, hotel, **nothing)[0] == [('no_plan', 'medium')]


def test_the_number_of_queries_does_not_grow(beat_breeze, hotel, django_assert_num_queries):
    from beat_breeze_link import compare
    rows = [account(f'Example Hotel {n}') for n in range(12)]
    beat_breeze.report(*rows)
    for row in BeatBreezeAccount.objects.all():
        company = Company.objects.create(name=row.name)
        contract(company, f'EX-{row.name}', date(2027, 1, 31))
        BeatBreezeLink.objects.create(account=row, company=company)
    accounts = list(BeatBreezeAccount.objects.all())
    with django_assert_num_queries(3):
        sides = compare.crm_sides(accounts)
        assert all(compare.answer(row, sides[row.pk]) for row in accounts)

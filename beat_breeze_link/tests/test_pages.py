"""The Beat Breeze page, linking by people, the client's history and the self sign-up mark."""
from datetime import date

import pytest
from django.test import override_settings
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from beat_breeze_link.models import BeatBreezeAccount, BeatBreezeLink
from beat_breeze_link.tests.conftest import account, contract, make_user, website, zone
from crm_app.models import AuditLog, Company, Contact

BASE = '/api/v1/beat-breeze/'
CAFE = dict(origin='self_signup', signed_up_at='2027-01-02T04:30:00+00:00', state='trial', plan='subscription',
            zones=[zone('Main', 'Example Cafe')], owner_email='owner@cafe.example', owner_name='Bo Example')


@pytest.fixture
def reported(beat_breeze, hotel):
    beat_breeze.report(account())
    beat_breeze.report(account(), account('Example Cafe', **CAFE))
    return {row.name: str(row.pk) for row in BeatBreezeAccount.objects.all()}


def listed(client, view, **query):
    answer = client.get(f'{BASE}accounts/', {'view': view, **query})
    assert answer.status_code == 200, answer.content
    return answer.json()['results']


def test_new_sign_ups_are_listed_apart_and_suggestions_name_their_reason(reported, person, hotel):
    assert [row['name'] for row in listed(person, 'signups')] == ['Example Cafe']
    rows = {row['name']: row for row in listed(person, 'unlinked')}
    assert rows['Example Riverside Hotel']['suggestions'] == [
        {'id': str(hotel.pk), 'name': hotel.name, 'why': 'same name'}]
    assert rows['Example Cafe']['suggestions'] == [] and rows['Example Cafe']['origin_label'] == 'Self sign-up'
    Contact.objects.create(company=hotel, name='Bo', email='Owner@Cafe.example')
    assert listed(person, 'signups')[0]['suggestions'][0]['why'] == 'same email'
    assert [row['name'] for row in listed(person, 'unlinked', search='riverside')] == ['Example Riverside Hotel']


def test_linking_shows_the_difference_and_the_history(reported, person, hotel, beat_breeze):
    contract(hotel, 'EX-1', date(2028, 1, 31))
    url = f"{BASE}accounts/{reported['Example Riverside Hotel']}/link/"
    answer = person.post(url, {'company': str(hotel.pk)}, format='json')
    assert answer.json()['crm']['differences'][0]['kind'] == 'crm_later'
    assert [row['name'] for row in listed(person, 'differences')] == ['Example Riverside Hotel']
    assert BeatBreezeLink.objects.get().linked_by.username == 'renewals-person'
    assert AuditLog.objects.filter(model_name='Company', record_id=str(hotel.pk)).count() == 1

    beat_breeze.report(account(zones=[zone('Lobby'), zone('Pool'), zone('Spa')]), account('Example Cafe', **CAFE))
    page = person.get(f'/api/v1/companies/{hotel.pk}/timeline/').json()
    event = next(row for row in page['results'] if row['category'] == 'beat_breeze')
    assert event['title'] == '1 zone added: Spa (Example Hotel); 3 zones now' and event['actor']['name'] == 'Beat Breeze'

    assert person.delete(url, {'company': str(hotel.pk)}, format='json').json()['crm'] is None
    assert not BeatBreezeLink.objects.exists()


def test_a_client_from_a_sign_up_is_marked_and_gets_no_automatic_emails(reported, person):
    url = f"{BASE}accounts/{reported['Example Cafe']}/create-client/"
    assert person.post(url, {}, format='json').status_code == 201
    company = Company.objects.get(name='Example Cafe')
    contact = company.contacts.get()
    assert (contact.name, contact.email, company.contracted_product) == ('Bo Example', 'owner@cafe.example', 'beatbreeze')
    assert not any((company.seasonal_emails_enabled, contact.receives_seasonal_emails, contact.receives_quarterly_emails,
                    contact.receives_renewal_emails, contact.receives_payment_emails))
    assert not contact.sequence_enrollments.exists()
    marks = {row['name']: row['is_self_signup'] for row in person.get('/api/v1/companies/').json()['results']}
    assert marks == {'Example Cafe': True, 'Example Riverside Hotel': False}
    assert person.get(f'/api/v1/companies/{company.pk}/').json()['is_self_signup'] is True
    assert person.post(url, {'name': 'Another'}, format='json').status_code == 409
    assert Company.objects.count() == 2


def test_a_client_that_exists_is_not_made_twice(reported, person, hotel):
    answer = person.post(f"{BASE}accounts/{reported['Example Riverside Hotel']}/create-client/", {}, format='json')
    assert answer.status_code == 409 and 'Link the account to it' in answer.json()['detail']


def test_agents_read_but_never_link(reported, hotel):
    agent = make_user('renewals-agent', 'Admin')
    for client in (website(agent), APIClient(HTTP_AUTHORIZATION=f'Token {Token.objects.create(user=agent).key}')):
        assert client.get(f'{BASE}accounts/').status_code == 200
        assert client.get(f'{BASE}status/').json()['can_decide'] is False
        for name in ('link', 'create-client'):
            answer = client.post(f"{BASE}accounts/{reported['Example Cafe']}/{name}/", {'company': str(hotel.pk)}, format='json')
            assert answer.status_code == 403
    assert not BeatBreezeLink.objects.exists()


def test_status_changes_and_clients_only_in_the_crm(reported, person, hotel):
    contract(hotel, 'EX-1', date(2027, 1, 31))
    status = person.get(f'{BASE}status/').json()
    assert status['counts'] == {'signups': 1, 'unlinked': 2, 'differences': 0, 'linked': 0, 'only_in_crm': 1}
    assert status['stale'] is False and status['can_decide'] is True
    assert person.get(f'{BASE}only-in-crm/').json()['results'][0]['name'] == hotel.name
    assert person.get(f'{BASE}changes/').json()['results'][0]['kind'] == 'signed_up'
    BeatBreezeLink.objects.create(account_id=reported['Example Riverside Hotel'], company=hotel)
    assert person.get(f'{BASE}only-in-crm/').json()['results'] == []


def test_switched_off_there_is_nothing_to_see(reported, person, hotel):
    BeatBreezeLink.objects.create(account_id=reported['Example Cafe'], company=hotel)
    with override_settings(BEAT_BREEZE_LINK_ENABLED=False):
        assert person.get(f'{BASE}status/').json() == {'enabled': False}
        for path in ('accounts/', 'changes/', 'only-in-crm/'):
            assert person.get(BASE + path).status_code == 404
        assert person.get(f'/api/v1/companies/{hotel.pk}/').json()['is_self_signup'] is False
        timeline = person.get(f'/api/v1/companies/{hotel.pk}/timeline/').json()
        assert all(row['category'] != 'beat_breeze' for row in timeline['results'])

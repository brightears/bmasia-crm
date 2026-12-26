"""The fields added for the sales overview: writing, filtering, closing dates, agents."""
import json
from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.db.models import RestrictedError
from freezegun import freeze_time
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from crm_app.mcp import OpportunityQuery, create_record, update_record
from crm_app.models import Opportunity, Quote
from crm_app.serializers import OpportunitySerializer
from crm_app.services import agent_gate
from crm_app.tests.factories import CompanyFactory, UserFactory

pytestmark = pytest.mark.django_db

THAILAND = 'BMAsia (Thailand) Co., Ltd.'
URL = '/api/v1/opportunities/'


@pytest.fixture
def client():
    client = APIClient()
    client.force_authenticate(UserFactory(role='Admin'))
    return client


@pytest.fixture
def deal():
    return Opportunity.objects.create(
        company=CompanyFactory(name='Example Hotel', country='Thailand', billing_entity=THAILAND), name='Lobby')


def _names(response):
    assert response.status_code == 200, response.content
    return sorted(row['name'] for row in response.json()['results'])


def test_every_new_field_can_be_written_and_read(client, deal):
    partner = CompanyFactory(name='Example Reseller')
    sent = {'service_type': 'undecided', 'deal_kind': 'expansion', 'market': 'international', 'zone_count': 12,
            'is_partner': True, 'partner_company': str(partner.pk), 'currency': 'USD', 'stage': 'Lost', 'lost_reason': 'price',
            'next_step': 'Send both quotes', 'lead_source': 'Self sign-up'}
    response = client.patch(f'{URL}{deal.pk}/', sent, format='json')
    assert response.status_code == 200, response.content
    data = client.get(f'{URL}{deal.pk}/').json()
    assert {key: data[key] for key in sent} == sent
    assert (data['partner_company_name'], data['effective_currency']) == ('Example Reseller', 'USD')


def test_an_untouched_deal_is_not_set_and_that_is_not_undecided(client, deal):
    data = client.get(f'{URL}{deal.pk}/').json()
    assert data['service_type'] is None and data['zone_count'] is None and data['deal_kind'] == ''
    assert (data['effective_market'], data['effective_currency']) == ('thailand', 'THB')
    Opportunity.objects.create(company=deal.company, name='Choosing', service_type='undecided')
    assert _names(client.get(URL, {'service_type': 'not_set'})) == ['Lobby']
    assert _names(client.get(URL, {'service_type': 'undecided'})) == ['Choosing']
    assert client.get(URL, {'service_type': 'nonsense'}).status_code == 400


@pytest.mark.parametrize('market,country,entity,expected', [
    ('', 'Thailand', 'BMAsia Limited', 'thailand'),
    ('', 'thailand', 'BMAsia Limited', 'thailand'),
    ('', 'Vietnam', THAILAND, 'international'),
    ('', '', THAILAND, 'thailand'),
    ('', '', 'BMAsia Limited', 'international'),
    ('international', 'Thailand', THAILAND, 'international'),
    ('thailand', 'Vietnam', 'BMAsia Limited', 'thailand'),
])
def test_market_is_the_same_on_the_record_and_in_the_filter(client, market, country, entity, expected):
    deal = Opportunity.objects.create(
        company=CompanyFactory(country=country, billing_entity=entity), name='One', market=market)
    assert deal.effective_market == expected
    other = {'thailand': 'international', 'international': 'thailand'}[expected]
    assert _names(client.get(URL, {'market': expected})) == ['One']
    assert _names(client.get(URL, {'market': other})) == []


def test_deals_without_an_owner_can_be_found(client, deal):
    Opportunity.objects.create(company=deal.company, name='Owned', owner=UserFactory(role='Sales'))
    assert _names(client.get(URL, {'no_owner': 'true'})) == ['Lobby']


@freeze_time('2026-12-24T18:30:00Z')  # already the 25th in Bangkok
def test_closing_on_the_website_dates_the_deal_and_reopening_clears_it(client, deal):
    url = f'{URL}{deal.pk}/'
    assert client.patch(url, {'stage': 'Lost', 'lost_reason': 'price'}).json()['actual_close_date'] == '2026-12-25'
    reopened = client.patch(url, {'stage': 'Contacted'}).json()
    assert (reopened['actual_close_date'], reopened['lost_reason']) == (None, '')
    assert client.patch(url, {'stage': 'Won', 'actual_close_date': '2026-11-02'}).json()[
        'actual_close_date'] == '2026-11-02'
    # Editing something else leaves the date alone.
    assert client.patch(url, {'notes': 'x'}).json()['actual_close_date'] == '2026-11-02'


def test_an_agents_close_is_left_as_sent(deal):
    token = Token.objects.create(user=UserFactory(role='Admin'))
    agent = APIClient(HTTP_AUTHORIZATION=f'Token {token.key}')
    response = agent.patch(f'{URL}{deal.pk}/', {'stage': 'Won'})
    assert response.status_code == 200, response.content
    deal.refresh_from_db()
    assert (deal.stage, deal.actual_close_date) == ('Won', None)


@freeze_time('2026-12-24T03:00:00Z')
def test_the_advance_button_dates_a_won_deal(client, deal):
    Opportunity.objects.filter(pk=deal.pk).update(stage='Contract Sent')
    client.post(f'{URL}{deal.pk}/advance_stage/')
    deal.refresh_from_db()
    assert (deal.stage, deal.actual_close_date) == ('Won', date(2026, 12, 24))


def test_agents_can_read_the_new_fields():
    assert {'service_type', 'deal_kind', 'market', 'zone_count', 'currency', 'is_partner', 'partner_company',
            'actual_close_date', 'lost_reason', 'duplicate_of', 'next_step', 'is_active'} <= set(OpportunityQuery.fields)
    assert 'owner' not in OpportunityQuery.fields  # user accounts are not published to agents


# ---- A second copy of a deal: the reason and the link to the kept deal belong together.

@pytest.fixture
def copy(deal):
    return Opportunity.objects.create(company=deal.company, name='Second copy', stage='Lost',
                                      lost_reason='duplicate', duplicate_of=deal)


def _pair(deal):
    deal.refresh_from_db()
    return deal.lost_reason, deal.duplicate_of_id


@pytest.mark.parametrize('stage', ['Won', 'Contacted'])
@pytest.mark.parametrize('writer', ['website', 'agent', 'mcp', 'model'])
def test_a_copy_that_is_won_or_reopened_counts_again(client, copy, stage, writer):
    url, change = f'{URL}{copy.pk}/', {'stage': stage}
    if writer == 'website':
        assert client.patch(url, change, format='json').status_code == 200
    elif writer == 'agent':
        token = Token.objects.create(user=UserFactory(role='Admin'))
        assert APIClient(HTTP_AUTHORIZATION=f'Token {token.key}').patch(url, change, format='json').status_code == 200
    elif writer == 'mcp':
        assert json.loads(update_record('opportunity', str(copy.pk), json.dumps(change)))['updated'] is True
    else:
        copy.stage = stage
        copy.save(update_fields=['stage', 'updated_at'])
    assert _pair(copy) == ('', None)
    assert Opportunity.objects.counted().filter(pk=copy.pk).exists()


def test_the_form_can_reopen_a_copy_while_it_still_sends_the_old_pair(client, copy, deal):
    sent = {'stage': 'Contacted', 'lost_reason': 'duplicate', 'duplicate_of': str(deal.pk)}
    assert client.patch(f'{URL}{copy.pk}/', sent, format='json').status_code == 200
    assert _pair(copy) == ('', None)


@pytest.mark.parametrize('change,field', [
    ({'stage': 'Lost', 'lost_reason': 'duplicate'}, 'duplicate_of'),
    ({'stage': 'Lost', 'lost_reason': 'price', 'duplicate_of': 'kept'}, 'lost_reason'),
    ({'stage': 'Lost', 'duplicate_of': 'kept'}, 'lost_reason'),
    ({'duplicate_of': 'kept'}, 'stage'),
    ({'lost_reason': 'duplicate', 'duplicate_of': 'kept'}, 'stage'),
])
def test_half_a_duplicate_mark_is_refused(client, deal, change, field):
    other = Opportunity.objects.create(company=deal.company, name='Real deal')
    change = {key: str(deal.pk) if value == 'kept' else value for key, value in change.items()}
    response = client.patch(f'{URL}{other.pk}/', change, format='json')
    assert response.status_code == 400 and list(response.json()) == [field], response.content
    assert 'Validation errors' in update_record('opportunity', str(other.pk), json.dumps(change))
    assert Opportunity.objects.counted().filter(pk=other.pk).exists()


def test_a_whole_duplicate_mark_is_accepted_and_can_be_corrected(client, deal):
    other = Opportunity.objects.create(company=deal.company, name='Copy')
    url = f'{URL}{other.pk}/'
    mark = {'stage': 'Lost', 'lost_reason': 'duplicate', 'duplicate_of': str(deal.pk)}
    assert client.patch(url, mark, format='json').json()['is_duplicate'] is True
    assert client.patch(url, {'notes': 'x'}, format='json').status_code == 200
    assert client.patch(url, {'lost_reason': 'price'}, format='json').status_code == 400  # the link would stay
    fixed = client.patch(url, {'lost_reason': 'price', 'duplicate_of': None}, format='json')
    assert fixed.status_code == 200 and fixed.json()['is_duplicate'] is False


def test_the_kept_deal_cannot_be_archived_or_deleted_while_it_has_copies(client, deal, copy):
    url = f'{URL}{deal.pk}/'
    assert list(client.patch(url, {'is_active': False}, format='json').json()) == ['is_active']
    assert client.delete(url).status_code == 409
    with pytest.raises(RestrictedError):
        deal.delete()
    client.patch(f'{URL}{copy.pk}/', {'stage': 'Contacted'}, format='json')
    assert client.patch(url, {'is_active': False}, format='json').status_code == 200


def test_an_archived_deal_cannot_be_the_kept_one(client, deal):
    Opportunity.objects.filter(pk=deal.pk).update(is_active=False)
    other = Opportunity.objects.create(company=deal.company, name='Copy')
    mark = {'stage': 'Lost', 'lost_reason': 'duplicate', 'duplicate_of': str(deal.pk)}
    assert list(client.patch(f'{URL}{other.pk}/', mark, format='json').json()) == ['duplicate_of']


def test_the_admin_form_follows_the_same_rules(deal, copy):
    copy.duplicate_of = None
    with pytest.raises(ValidationError):
        copy.clean()
    deal.is_active = False
    with pytest.raises(ValidationError):
        deal.clean()


# ---- A deal entered after the fact.

@freeze_time('2026-12-24T18:30:00Z')
def test_a_deal_created_as_won_or_lost_has_a_closing_date(client, deal):
    new = {'company': str(deal.company_id), 'name': 'Signed already', 'stage': 'Won'}
    assert client.post(URL, new, format='json').json()['actual_close_date'] == '2026-12-25'
    dated = client.post(URL, {**new, 'actual_close_date': '2026-11-02'}, format='json')
    assert dated.json()['actual_close_date'] == '2026-11-02'
    assert client.post(URL, {**new, 'stage': 'Contacted'}, format='json').json()['actual_close_date'] is None


def test_an_agent_must_say_when_the_deal_it_adds_was_closed(deal):
    new = {'company': str(deal.company_id), 'name': 'Signed last year', 'stage': 'Won'}
    assert 'actual_close_date' in create_record('opportunity', json.dumps(new))
    assert 'id' in json.loads(create_record('opportunity', json.dumps({**new, 'actual_close_date': '2025-11-02'})))
    assert Opportunity.objects.filter(stage='Won').count() == 1


# ---- What takes a deal out of the figures needs a person's word, as marking it Lost does.

def _guarded(deal, changes, **extra):
    data = OpportunitySerializer(deal).data
    return json.loads(update_record(
        'opportunity', str(deal.pk), json.dumps(changes), expected_version=data['updated_at'],
        expected_values=json.dumps({key: data[key] for key in changes}, default=str), **extra))


@pytest.mark.parametrize('change,needs_a_person', [
    ({'duplicate_of': None}, True),
    ({'lost_reason': 'duplicate'}, True),
    ({'deal_kind': 'renewal'}, True),
    ({'deal_kind': 'prospecting'}, True),
    ({'deal_kind': 'expansion'}, False),
    ({'next_step': 'Call on Monday'}, False),
])
def test_an_agent_needs_authorization_to_take_a_deal_out_of_the_figures(deal, change, needs_a_person):
    refused = 'Commercial opportunity update requires explicit authorization context.'
    assert (_guarded(deal, change).get('error') == refused) is needs_a_person


def test_with_authorization_the_agent_can_mark_a_renewal(deal):
    change = {'deal_kind': 'renewal'}
    context = {'kind': 'explicit_user_commercial', 'source_thread_id': 'thread-1', 'record_id': str(deal.pk),
               'authorized_changes': change}
    assert _guarded(deal, change, authorization_context=json.dumps(context))['updated'] is True
    deal.refresh_from_db()
    assert deal.deal_kind == 'renewal'


@pytest.mark.parametrize('change', [{'lost_reason': 'duplicate'}, {'duplicate_of': None}, {'deal_kind': 'renewal'}])
def test_the_agent_gate_judges_it_like_marking_the_deal_lost(deal, change):
    sales = UserFactory(username='sales', role='Admin')
    verdict = agent_gate.observe(tool='update_record', verb='update', collection='opportunity',
                                 record_id=str(deal.pk), data=change, user=sales)
    assert verdict.decision == 'would_deny' and 'explicit-user authorization' in verdict.reasons[0]
    allowed = agent_gate.observe(tool='update_record', verb='update', collection='opportunity',
                                 record_id=str(deal.pk), data={'next_step': 'Call'}, user=sales)
    assert allowed.decision == 'allow'


# ---- A quote makes a prospecting lead a real deal.

def _quote(deal, **extra):
    return Quote.objects.create(company=deal.company, valid_from='2026-12-01', valid_until='2027-01-31', **extra)


@pytest.mark.parametrize('how', ['found by the CRM', 'named in the quote', 'linked later', 'by an agent'])
def test_a_quote_turns_a_prospecting_lead_into_new_business(client, deal, how):
    Opportunity.objects.filter(pk=deal.pk).update(deal_kind='prospecting')
    quote = {'company': str(deal.company_id), 'quote_number': 'Q-1', 'valid_from': '2026-12-01',
             'valid_until': '2027-01-31', 'subtotal': '100.00',
             'total_value': '100.00', 'currency': 'THB'}
    if how == 'found by the CRM':
        response = client.post('/api/v1/quotes/', quote, format='json')
        assert response.status_code == 201, response.content
    elif how == 'linked later':
        made = _quote(deal)
        response = client.patch(f'/api/v1/quotes/{made.pk}/', {'opportunity': str(deal.pk)}, format='json')
        assert response.status_code == 200, response.content
    elif how == 'by an agent':
        assert 'id' in json.loads(create_record('quote', json.dumps({**quote, 'opportunity': str(deal.pk)})))
    else:
        response = client.post('/api/v1/quotes/', {**quote, 'opportunity': str(deal.pk)}, format='json')
        assert response.status_code == 201, response.content
    deal.refresh_from_db()
    assert deal.deal_kind == 'new'
    assert deal.quotes.count() == 1


def test_later_saves_and_renewal_quotes_leave_the_kind_alone(deal):
    quote = _quote(deal, opportunity=deal)
    Opportunity.objects.filter(pk=deal.pk).update(deal_kind='prospecting')  # a person's later choice
    quote.notes = 'x'
    quote.save()
    _quote(deal, opportunity=deal, quote_type='renewal')
    deal.refresh_from_db()
    assert deal.deal_kind == 'prospecting'
    Opportunity.objects.filter(pk=deal.pk).update(deal_kind='expansion')
    _quote(deal, opportunity=deal)
    deal.refresh_from_db()
    assert deal.deal_kind == 'expansion'

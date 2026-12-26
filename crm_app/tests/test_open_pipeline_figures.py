"""Open means not Won, not Lost and active, and amounts are never added across currencies."""
from datetime import timedelta
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from crm_app.dates import business_today
from crm_app.models import Opportunity
from crm_app.services.sales_export_service import SalesExportService
from crm_app.tests.factories import CompanyFactory, UserFactory

pytestmark = pytest.mark.django_db

THAILAND = 'BMAsia (Thailand) Co., Ltd.'


def _client(role='Admin'):
    client = APIClient()
    client.user = UserFactory(role=role)
    client.force_authenticate(client.user)
    return client


@pytest.fixture
def deals():
    thai = CompanyFactory(name='Example Bangkok', billing_entity=THAILAND, country='Thailand')
    other = CompanyFactory(name='Example Abroad', billing_entity='BMAsia Limited', country='Vietnam')

    def deal(company, stage, value, **extra):
        return Opportunity.objects.create(company=company, name=f'{company.name} {stage}', stage=stage,
                                          expected_value=value, **extra)
    deal(thai, 'Contacted', '108000.00')
    deal(thai, 'Quotation Sent', '500.00', currency='USD')  # billed in Thailand, priced in dollars
    deal(thai, 'Won', '1000000.00')
    deal(other, 'Contract Sent', '2160.00')
    deal(other, 'Contacted', None)
    deal(other, 'Lost', '9999.00')
    deal(other, 'Contacted', '7777.00', is_active=False)
    return thai, other


def test_the_dashboard_counts_open_deals_only_and_keeps_currencies_apart(deals):
    data = _client().get('/api/v1/dashboard/stats/').json()
    assert data['active_opportunities'] == 4
    assert data['opportunities_value_by_currency'] == [
        {'currency': 'THB', 'total': '108000.00'}, {'currency': 'USD', 'total': '2660.00'}]
    assert data['opportunities_value'] is None  # there is no honest single total
    assert (data['won_count'], data['lost_count']) == (1, 1)


def test_the_dashboard_stages_keep_currencies_apart(deals):
    Opportunity.objects.filter(stage='Contract Sent').update(stage='Contacted')
    stages = _client().get('/api/v1/dashboard/stats/').json()['pipeline_stages']
    assert (stages['Contacted']['count'], stages['Contacted']['value']) == (3, None)
    assert stages['Contacted']['value_by_currency'] == [
        {'currency': 'THB', 'total': '108000.00'}, {'currency': 'USD', 'total': '2160.00'}]
    assert stages['Quotation Sent']['value'] == 500.0


def test_one_currency_still_gives_a_single_total(deals):
    data = _client().get('/api/v1/dashboard/stats/', {'billing_entity': 'BMAsia Limited'}).json()
    assert data['active_opportunities'] == 2
    assert Decimal(data['opportunities_value']) == Decimal('2160.00')


def test_no_open_deals_is_zero(deals):
    Opportunity.objects.update(stage='Lost')
    data = _client().get('/api/v1/dashboard/stats/').json()
    assert (data['active_opportunities'], Decimal(data['opportunities_value'])) == (0, 0)
    assert data['opportunities_value_by_currency'] == []


def test_sales_users_see_their_own_open_deals_on_the_dashboard(deals):
    client = _client('Sales')
    Opportunity.objects.filter(stage__in=['Contract Sent', 'Won']).update(owner=client.user)
    data = client.get('/api/v1/dashboard/stats/').json()
    assert data['active_opportunities'] == 1


def test_the_dashboard_win_rate_leaves_out_duplicates_and_renewals(deals):
    thai, other = deals
    kept = Opportunity.objects.get(stage='Contract Sent')
    Opportunity.objects.create(company=other, name='Second copy', stage='Lost', lost_reason='duplicate', duplicate_of=kept)
    Opportunity.objects.create(company=thai, name='Renewal', stage='Won', deal_kind='renewal')
    data = _client().get('/api/v1/dashboard/stats/').json()
    assert (data['won_count'], data['lost_count'], float(data['win_rate'])) == (1, 1, 50.0)


def test_a_company_page_counts_its_open_deals(deals):
    stats = _client().get(f'/api/v1/companies/{deals[0].pk}/dashboard/').json()['stats']
    assert stats['opportunities_count'] == 2
    assert stats['opportunities_value_by_currency'] == [
        {'currency': 'THB', 'total': '108000.00'}, {'currency': 'USD', 'total': '500.00'}]


def test_the_pipeline_endpoint_keeps_currencies_apart(deals):
    data = _client().get('/api/v1/opportunities/pipeline/').json()
    assert data['Contacted']['count'] == 2
    assert data['Contacted']['value_by_currency'] == [{'currency': 'THB', 'total': '108000.00'}]


def test_the_pipeline_endpoint_never_adds_weighted_values_across_currencies(deals):
    Opportunity.objects.update(probability=50)
    Opportunity.objects.filter(stage='Contract Sent').update(stage='Contacted')
    data = _client().get('/api/v1/opportunities/pipeline/').json()
    assert data['Contacted']['weighted_value'] is None
    assert data['Contacted']['weighted_value_by_currency'] == [
        {'currency': 'THB', 'total': '54000.00'}, {'currency': 'USD', 'total': '1080.00'}]
    assert Decimal(data['Quotation Sent']['weighted_value']) == 250
    assert (data['Contract Sent']['weighted_value'], data['Contract Sent']['weighted_value_by_currency']) == (0, [])


def test_a_deal_worth_zero_is_not_a_second_currency(deals):
    Opportunity.objects.create(company=deals[0], name='Not priced', stage='Contacted', expected_value='0.00')
    data = _client().get('/api/v1/dashboard/stats/').json()
    assert data['active_opportunities'] == 5
    Opportunity.objects.filter(stage='Contacted', expected_value__gt=0).delete()
    data = _client().get('/api/v1/dashboard/stats/').json()
    assert data['opportunities_value_by_currency'] == [{'currency': 'USD', 'total': '2660.00'}]
    assert Decimal(data['opportunities_value']) == Decimal('2660.00')


@pytest.fixture
def pdf(monkeypatch):
    """The reports the sales performance PDF is made from, by currency."""
    seen = {}
    make = SalesExportService.generate_sales_performance_pdf

    def capture(self, reports, *args, **kwargs):
        seen.clear()
        seen.update({r['currency']: r for r in reports})
        return make(self, reports, *args, **kwargs)
    monkeypatch.setattr(SalesExportService, 'generate_sales_performance_pdf', capture)

    def fetch(**params):
        response = _client().get('/api/v1/opportunities/export/sales-performance-pdf/', {'year': '2026', **params})
        assert response.status_code == 200 and response.content.startswith(b'%PDF')
        return {currency: (r['kpis']['deals_won'], r['kpis']['total_won_value'], r['kpis']['win_rate'])
                for currency, r in seen.items()}
    return fetch


def test_the_sales_performance_pdf_counts_the_year_the_deals_closed(deals, pdf):
    Opportunity.objects.filter(stage='Won').update(actual_close_date='2026-03-01')
    for extra in ({'actual_close_date': '2025-04-01'}, {}, {'actual_close_date': '2026-04-01', 'deal_kind': 'renewal'}):
        Opportunity.objects.create(company=deals[0], name='Other win', stage='Won', expected_value='10.00', **extra)
    assert pdf(entity=THAILAND) == {'THB': (1, 1000000.0, 100.0)}


@pytest.mark.parametrize('period_type', ['monthly', 'quarterly'])
def test_the_sales_performance_pdf_has_a_part_for_every_currency_sold_in(deals, pdf, period_type):
    Opportunity.objects.filter(stage__in=['Won', 'Lost']).update(actual_close_date='2026-03-01')
    Opportunity.objects.create(company=deals[1], name='Dollar win', stage='Won', expected_value='2160.00',
                               actual_close_date='2026-05-01')
    assert pdf(period_type=period_type) == {'USD': (1, 2160.0, 50.0), 'THB': (1, 1000000.0, 100.0)}
    Opportunity.objects.create(company=deals[0], name='Thai client in dollars', stage='Won', currency='USD',
                               expected_value='500.00', actual_close_date='2026-05-01')
    assert pdf(entity=THAILAND) == {'THB': (1, 1000000.0, 100.0), 'USD': (1, 500.0, 100.0)}


def test_the_sales_performance_pdf_of_an_empty_year_is_made(deals, pdf):
    assert pdf(year='2020') == {'USD': (0, 0, 0)}
    assert pdf(year='2020', entity=THAILAND) == {'THB': (0, 0, 0)}


# ---- Only deals still being worked on are work to do.

@pytest.fixture
def finished(deals):
    """A won deal, a lost deal and a second copy, all with a follow-up date left on them."""
    kept = Opportunity.objects.get(stage='Contract Sent')
    Opportunity.objects.create(company=deals[1], name='Second copy', stage='Lost', lost_reason='duplicate',
                               duplicate_of=kept)
    # A copy left on an open stage by a direct database write.
    odd = Opportunity.objects.create(company=deals[1], name='Odd copy', stage='Contacted')
    Opportunity.objects.filter(pk=odd.pk).update(duplicate_of=kept)
    return deals


def test_the_company_list_counts_open_deals(finished):
    client = _client()
    rows = client.get('/api/v1/companies/').json()['results']
    assert {r['name']: r['opportunities_count'] for r in rows} == {'Example Bangkok': 2, 'Example Abroad': 2}
    assert client.get(f'/api/v1/companies/{finished[1].pk}/').json()['opportunities_count'] == 2


def test_todays_follow_ups_leave_out_won_lost_and_duplicate_deals(finished):
    today = business_today()
    for days in (-3, 2):
        Opportunity.objects.update(follow_up_date=today + timedelta(days=days))
        text = _client().get('/api/v1/action-center/').content.decode()
        assert 'Example Abroad Contract Sent' in text
        for name in ('Second copy', 'Odd copy', 'Example Bangkok Won', 'Example Abroad Lost'):
            assert name not in text, (days, name)


def test_the_pdf_of_a_mixed_list_is_made(deals):
    response = _client().get('/api/v1/opportunities/export/pdf/', {'service_type': 'not_set'})
    assert response.status_code == 200 and response.content.startswith(b'%PDF')

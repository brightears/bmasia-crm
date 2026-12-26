"""The sales overview: every figure equals the list it opens, and what is left out of the totals."""
from decimal import Decimal

import pytest
from freezegun import freeze_time
from rest_framework.test import APIClient

from crm_app.models import MonthlyRevenueTarget, Opportunity
from crm_app.tests.factories import CompanyFactory, UserFactory

pytestmark = pytest.mark.django_db

THAILAND = 'BMAsia (Thailand) Co., Ltd.'
URL = '/api/v1/sales-overview/'
DEALS = '/api/v1/sales-overview/deals/'


@pytest.fixture(autouse=True)
def today():
    with freeze_time('2026-12-24T03:00:00Z'):
        yield


def _client(role='Admin'):
    client = APIClient()
    client.user = UserFactory(role=role)
    client.force_authenticate(client.user)
    return client


@pytest.fixture
def book():
    """Invented deals covering every section, product, market, currency and outcome."""
    thai = CompanyFactory(name='Example Bangkok', billing_entity=THAILAND, country='Thailand', industry='Hotels')
    abroad = CompanyFactory(name='Example Abroad', billing_entity='BMAsia Limited', country='Vietnam', industry='')
    deals = {}

    def add(name, company, stage='Contacted', value=None, **extra):
        deals[name] = Opportunity.objects.create(
            name=name, company=company, stage=stage, expected_value=value, **extra)
    add('bb thai', thai, 'Quotation Sent', '108000', service_type='beatbreeze', zone_count=12,
        follow_up_date='2026-12-01', deal_kind='new')
    add('bb thai no value', thai, service_type='beatbreeze')
    add('bb abroad', abroad, 'Contract Sent', '2160', service_type='beatbreeze', zone_count=6,
        partner_company=thai, follow_up_date='2026-12-24')
    add('syb thai in dollars', thai, value='500', service_type='soundtrack', currency='USD')
    add('syb abroad', abroad, value='900', service_type='soundtrack', deal_kind='expansion')
    add('choosing', abroad, value='700', service_type='undecided')
    add('no product', thai, value='30000')
    add('reseller', abroad, value='5000', is_partner=True, service_type='beatbreeze')
    add('signed up', abroad, value='180', lead_source='Self sign-up', service_type='beatbreeze')
    add('won december', thai, 'Won', '40000', service_type='beatbreeze', zone_count=4, actual_close_date='2026-12-03')
    add('won march', abroad, 'Won', '1200', service_type='soundtrack', actual_close_date='2026-03-10')
    add('won last year', abroad, 'Won', '800', service_type='soundtrack', actual_close_date='2025-03-10')
    add('won late last year', abroad, 'Won', '850', actual_close_date='2025-12-30')
    add('won some day', thai, 'Won', '10')
    add('lost on price', abroad, 'Lost', '600', lost_reason='price', actual_close_date='2026-05-01')
    add('lost, no reason', thai, 'Lost', '6000', actual_close_date='2026-06-01')
    # In no total of new business.
    add('renewal open', thai, value='1111', deal_kind='renewal')
    add('renewal won', thai, 'Won', '2222', deal_kind='renewal', actual_close_date='2026-12-05')
    add('cold lead', abroad, value='3333', deal_kind='prospecting', follow_up_date='2026-01-01')
    add('cold lead lost', abroad, 'Lost', '4444', deal_kind='prospecting', lost_reason='no_reply',
        actual_close_date='2026-12-05')
    # In no figure at all.
    for name, value, kept in (('copy of open', '5555', 'bb thai'), ('copy of won', '6666', 'won december'),
                              ('second copy of won', '7777', 'won december')):
        add(name, thai, 'Lost', value, lost_reason='duplicate', duplicate_of=deals[kept],
            actual_close_date='2026-12-03')
    add('archived', thai, value='8888', is_active=False)
    return deals


def _cells(node, path=''):
    if isinstance(node, dict):
        if 'filters' in node and 'count' in node:
            yield path, node
        for key, value in node.items():
            yield from _cells(value, f'{path}.{key}')
    elif isinstance(node, list):
        for n, value in enumerate(node):
            yield from _cells(value, f'{path}[{n}]')


@pytest.mark.parametrize('scope', [
    {}, {'section': 'sales', 'product': 'beatbreeze', 'market': 'thailand'}, {'product': 'soundtrack'},
    {'section': 'partners'}, {'section': 'signups'}, {'section': 'renewals'}, {'section': 'prospects'},
    {'market': 'thailand'}, {'industry': 'Hotels'}, {'industry': 'not_set'}, {'year': '2025'},
])
def test_every_number_equals_the_list_it_opens(book, scope):
    MonthlyRevenueTarget.objects.create(year=2026, month=1, category='new', currency='THB',
                                        billing_entity='bmasia_th', target_revenue=100000)
    client = _client()
    response = client.get(URL, scope)
    assert response.status_code == 200, response.content
    cells = list(_cells(response.json()))
    assert len(cells) > 20
    for path, cell in cells:
        listed = client.get(DEALS, cell['filters'])
        assert listed.status_code == 200, (path, listed.content)
        body = listed.json()
        assert body['total'] == {k: v for k, v in cell.items() if k != 'filters'}, path
        assert len(body['deals']) == cell['count'], path
        by_currency = {}
        for deal in body['deals']:
            if deal['value']:
                by_currency[deal['currency']] = by_currency.get(deal['currency'], 0) + Decimal(deal['value'])
        assert by_currency == {v['currency']: Decimal(v['total']) for v in cell['values']}, path


def test_the_totals(book):
    data = _client().get(URL).json()
    totals = data['totals']
    assert totals['open']['count'] == 9
    assert totals['open']['values'] == [
        {'currency': 'THB', 'total': '138000.00'}, {'currency': 'USD', 'total': '9440.00'}]
    assert (totals['open']['zones'], totals['open']['zones_missing'], totals['open']['value_missing']) == (18, 7, 1)
    assert (totals['won']['count'], totals['lost']['count'], totals['decided']['count']) == (2, 2, 4)
    assert totals['won_month']['count'] == 1
    assert data['win_rate'] == 50
    # Up to the same day last year, and the whole of last year.
    assert (data['won_previous']['count'], data['won_previous_year']['count']) == (1, 2)
    assert data['undated']['won']['count'] == 1
    assert data['duplicates'] == 3
    assert data['targets'] == {'status': 'none', 'rows': []}


def test_the_lines_add_up_and_renewals_and_cold_leads_stand_apart(book):
    data = _client().get(URL).json()
    for figure in ('open', 'won', 'lost', 'won_month'):
        assert sum(line[figure]['count'] for line in data['lines']) == data['totals'][figure]['count']
    opened = {line['key']: line['open']['count'] for line in data['lines']}
    assert opened == {'beatbreeze_thailand': 2, 'beatbreeze_international': 1, 'soundtrack_thailand': 1,
                      'soundtrack_international': 1, 'undecided': 1, 'not_set': 1, 'partners': 1, 'signups': 1}
    apart = {line['key']: (line['open']['count'], line['won']['count'], line['lost']['count'])
             for line in data['separate']}
    assert apart == {'renewals': (1, 1, 0), 'prospects': (1, 0, 1)}


def test_the_dashboard_card_shows_the_same_open_deals(book):
    client = _client()
    stats, overview = client.get('/api/v1/dashboard/stats/').json(), client.get(URL).json()
    assert stats['active_opportunities'] == overview['totals']['open']['count']
    assert stats['opportunities_value_by_currency'] == overview['totals']['open']['values']
    assert stats['lost_count'] == 2


def test_months_reasons_biggest_and_overdue(book):
    data = _client().get(URL).json()
    months = {m['month']: m for m in data['months']}
    assert (months[3]['current']['count'], months[3]['previous']['count']) == (1, 1)
    assert (months[12]['current']['count'], months[12]['previous']['count']) == (1, 1)
    assert [(r['key'], r['cell']['count']) for r in data['lost_reasons']] == [('price', 1), ('not_set', 1)]
    assert [(i['key'], i['cell']['count']) for i in data['industries']] == [('Hotels', 1), ('not_set', 1)]
    assert {b['currency']: b['deals'][0]['name'] for b in data['biggest']} == {'THB': 'bb thai', 'USD': 'reseller'}
    assert [(d['name'], d['days_overdue']) for d in data['overdue']['deals']] == [('bb thai', 23)]
    assert data['kind_not_set']['count'] == 7


def test_targets_come_from_the_target_records(book):
    for month in (1, 2):
        MonthlyRevenueTarget.objects.create(year=2026, month=month, category='new', currency='THB',
                                            billing_entity='bmasia_th', target_revenue=60000, target_contract_count=2)
    MonthlyRevenueTarget.objects.create(year=2026, month=1, category='renewal', currency='THB',
                                        billing_entity='bmasia_th', target_revenue=999)
    MonthlyRevenueTarget.objects.create(year=2026, month=1, category='new', currency='USD', billing_entity='bmasia_hk')
    [row] = _client('Finance').get(URL).json()['targets']['rows']
    assert (row['entity'], row['months_set'], row['target_value'], row['target_deals']) == ('th', 2, '120000.00', 4)
    assert row['won']['values'] == [{'currency': 'THB', 'total': '40000.00'}]
    assert _client().get(URL, {'product': 'beatbreeze'}).json()['targets']['status'] == 'not_split'
    assert _client('Sales').get(URL).json()['targets']['status'] == 'hidden'


def test_sales_users_get_their_own_deals_only(book):
    client = _client('Sales')
    Opportunity.objects.filter(name__in=['bb thai', 'won march']).update(owner=client.user)
    data = client.get(URL).json()
    assert (data['visibility'], data['totals']['open']['count'], data['totals']['won']['count']) == ('own', 1, 1)
    assert [d['name'] for d in client.get(DEALS, {'outcome': 'open'}).json()['deals']] == ['bb thai']


@pytest.mark.parametrize('role,totals,deals', [
    ('Admin', 200, 200), ('Finance', 200, 200), ('Sales', 200, 200), ('Owner', 200, 403),
    ('Tech', 403, 403), ('Music', 403, 403)])
def test_who_may_open_it(role, totals, deals):
    client = _client(role)
    assert client.get(URL).status_code == totals
    assert client.get(DEALS).status_code == deals


def test_it_needs_a_sign_in_and_only_reads():
    assert APIClient().get(URL).status_code == 401
    assert _client().post(URL, {}).status_code == 405


@pytest.mark.parametrize('address,params', [
    (URL, {'year': 'soon'}), (URL, {'outcome': 'open'}), (URL, {'product': 'video'}), (DEALS, {'nonsense': '1'}),
    (DEALS, {'closed_month': '13'}), (DEALS, {'closed_until': 'yesterday'}), (DEALS, {'reason': 'duplicate'}),
])
def test_an_unknown_filter_is_refused_instead_of_ignored(address, params):
    response = _client().get(address, params)
    assert response.status_code == 400 and response.json()['error']


def test_an_empty_crm_gives_zeros_and_no_invented_rate():
    data = _client().get(URL).json()
    assert data['totals']['open'] == {'count': 0, 'zones': 0, 'zones_missing': 0, 'values': [], 'value_missing': 0,
                                      'filters': {'outcome': 'open'}}
    assert data['win_rate'] is None and data['biggest'] == [] and data['lost_reasons'] == []


def test_the_number_of_queries_does_not_grow_with_the_deals(book, django_assert_max_num_queries):
    client = _client()
    with django_assert_max_num_queries(8):
        client.get(URL)


def test_duplicate_links_have_no_loops_or_chains(book):
    client = _client()

    def mark(name, kept):
        return client.patch(f"/api/v1/opportunities/{book[name].pk}/",
                            {'stage': 'Lost', 'lost_reason': 'duplicate', 'duplicate_of': str(book[kept].pk)},
                            format='json')
    assert mark('choosing', 'choosing').status_code == 400          # itself
    assert mark('choosing', 'copy of open').status_code == 400         # a copy
    assert mark('bb thai', 'choosing').status_code == 400           # already has a copy
    good = mark('choosing', 'bb thai')
    assert good.status_code == 200, good.content
    assert (good.json()['is_duplicate'], good.json()['duplicate_of_name']) == (True, 'bb thai')
    names = {d['name'] for d in client.get('/api/v1/opportunities/', {'is_duplicate': 'true'}).json()['results']}
    assert names == {'copy of open', 'copy of won', 'second copy of won', 'choosing'}


def test_reopening_a_duplicate_on_the_website_counts_it_again(book):
    client = _client()
    url = f"/api/v1/opportunities/{book['copy of won'].pk}/"
    data = client.patch(url, {'stage': 'Contacted'}, format='json').json()
    assert (data['is_duplicate'], data['actual_close_date']) == (False, None)

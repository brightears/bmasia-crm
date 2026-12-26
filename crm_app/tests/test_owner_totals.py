"""What the sales overview tells an Owner: the same totals an Admin sees, and nothing about a deal."""
import json

import pytest

from crm_app.models import Company, MonthlyRevenueTarget, Opportunity
from crm_app.tests.factories import UserFactory
from crm_app.tests.test_sales_overview import URL, THAILAND, _cells, _client, book, today  # noqa: F401

pytestmark = pytest.mark.django_db

VIEWS = [
    {},
    *({'section': 'sales', 'product': product, 'market': market}
      for product in ('beatbreeze', 'soundtrack') for market in ('thailand', 'international')),
    {'section': 'sales', 'product': 'undecided'}, {'section': 'partners'}, {'section': 'signups'},
]
FIGURE = {'count', 'zones', 'zones_missing', 'values', 'value_missing'}
KEYS = {
    'as_of', 'year', 'years', 'scope', 'visibility', 'totals', 'win_rate', 'won_previous', 'won_previous_year',
    'previous_until', 'lines', 'separate', 'stages', 'months', 'lost_reasons', 'undated', 'kind_not_set', 'targets',
    'duplicates',
}


@pytest.fixture
def filled(book):  # noqa: F811
    """The invented deals, with something recognisable in every field that names or describes one."""
    seller = UserFactory(role='Sales', first_name='Zz-seller', last_name='Zz-surname')
    for number, deal in enumerate(book.values()):
        Opportunity.objects.filter(pk=deal.pk).update(
            name=f'Zz-deal {number}', owner=seller, next_step='Zz-next step', notes='Zz-note',
            pain_points='Zz-pain', competitors='Zz-competitor')
    for number, company in enumerate(Company.objects.all()):
        Company.objects.filter(pk=company.pk).update(name=f'Zz-company {number}')
    MonthlyRevenueTarget.objects.create(year=2026, month=1, category='new', currency='THB',
                                        billing_entity='bmasia_th', target_revenue=100000, target_contract_count=3)
    return book


def _without_filters(node):
    if isinstance(node, dict):
        return {key: _without_filters(value) for key, value in node.items() if key != 'filters'}
    return [_without_filters(value) for value in node] if isinstance(node, list) else node


@pytest.mark.parametrize('year', ['2024', '2025', '2026'])
@pytest.mark.parametrize('view', VIEWS)
def test_the_owner_sees_the_numbers_an_admin_sees(filled, view, year):
    params = {**view, 'year': year}
    owner, admin = _client('Owner').get(URL, params).json(), _client('Admin').get(URL, params).json()
    assert set(owner) == KEYS
    assert owner['visibility'] == 'totals'
    until = admin['won_previous']['filters'].get('closed_until')
    assert owner['previous_until'] == until == ('2025-12-24' if year == '2026' else None)
    for key in KEYS - {'visibility', 'previous_until'}:
        assert owner[key] == _without_filters(admin[key]), key
    if not view and year == '2026':
        assert [v['currency'] for v in owner['totals']['open']['values']] == ['THB', 'USD']
        assert owner['targets']['rows'][0]['won']['count'] == 1


@pytest.mark.parametrize('view', VIEWS)
def test_nothing_in_the_answer_points_at_a_deal(filled, view):
    response = _client('Owner').get(URL, view)
    text = response.content.decode()
    assert 'Zz-' not in text
    ids = [str(pk) for model in (Opportunity, Company) for pk in model.objects.values_list('pk', flat=True)]
    assert not [pk for pk in ids if pk in text]
    for word in ('filters', 'follow_up', 'next_step', 'overdue', 'biggest', 'owner', 'partner_name', 'industry',
                 'expected_close', 'actual_close', 'email'):
        assert word not in text, word
    seen = 0

    def walk(node):
        nonlocal seen
        if isinstance(node, dict):
            if 'count' in node:
                seen += 1
                assert set(node) == FIGURE
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk(response.json())
    assert seen > 20


def test_a_reason_typed_outside_the_list_is_counted_but_not_shown(filled):
    lost = Opportunity.objects.filter(stage='Lost', duplicate_of=None).exclude(deal_kind='prospecting')
    assert lost.count() == 2
    for number, deal in enumerate(lost):
        Opportunity.objects.filter(pk=deal.pk).update(lost_reason=f'Zz-typed {number}')
    response = _client('Owner').get(URL)
    assert 'Zz-' not in response.content.decode()
    data = response.json()
    [row] = data['lost_reasons']
    assert (row['key'], row['label']) == ('unlisted', 'Another reason')
    assert row['cell'] == data['totals']['lost']
    assert row['cell']['count'] == 2


@pytest.mark.parametrize('params', [
    {'industry': 'Hotels'}, {'industry': 'not_set'}, {'q': 'example'}, {'owner': '1'}, {'company': '1'},
    {'partner_company': '1'}, {'outcome': 'open'}, {'stage': 'Won'}, {'currency': 'THB'}, {'entity': 'th'},
    {'closed_month': '3'}, {'closed_until': '2026-03-10'}, {'reason': 'price'}, {'via_partner': '1'}, {'kind': 'new'},
    {'overdue': '1'}, {'market': 'thailand'}, {'product': 'beatbreeze'}, {'section': 'sales'}, {'section': 'renewals'},
    {'section': 'sales', 'product': 'not_set'}, {'section': 'partners', 'market': 'thailand'}, {'anything': 'else'},
])
def test_only_the_tabs_of_the_page_can_be_asked_for(filled, params):
    response = _client('Owner').get(URL, params)
    assert response.status_code == 403
    assert 'totals' not in response.json()


def test_a_wrong_year_is_a_plain_error_for_the_owner_too():
    assert _client('Owner').get(URL, {'year': 'soon'}).status_code == 400


def test_other_roles_keep_the_full_answer(filled):
    data = _client('Finance').get(URL).json()
    assert data['visibility'] == 'all' and data['biggest'] and data['overdue']['deals'] and data['industries']
    assert 'previous_until' not in data
    assert len(list(_cells(data))) > 20

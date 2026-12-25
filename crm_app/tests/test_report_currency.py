"""A money report is in one currency. Without one the server refuses; it never adds baht to dollars."""
from datetime import date

import pytest
from rest_framework.test import APIClient

from crm_app.models import ExpenseCategory, ExpenseEntry, User

PERIOD = 'year=2026&month=6&through_month=6&quarter=2&compare_year=2025'
REPORTS = [
    'profit-loss/monthly', 'profit-loss/ytd', 'profit-loss/comparative', 'profit-loss/trend',
    'profit-loss/export/pdf', 'profit-loss/export/excel',
    'cash-flow/monthly', 'cash-flow/ytd', 'cash-flow/trend', 'cash-flow/export/pdf', 'cash-flow/export/excel',
    'balance-sheet/quarterly', 'balance-sheet/trend', 'balance-sheet/export/pdf', 'balance-sheet/export/excel',
    'ap-aging/report', 'ap-aging/summary', 'ap-aging/payment-priority', 'ap-aging/monthly-summary',
]


@pytest.fixture
def client(db):
    client = APIClient()
    client.force_login(User.objects.create_user(username='currency-reader', role='Finance'))
    return client


@pytest.mark.parametrize('path', REPORTS)
@pytest.mark.parametrize('currency', ['', '&currency=', '&currency=all', '&currency=EUR'])
def test_a_report_without_one_known_currency_is_refused(client, path, currency):
    answer = client.get(f'/api/v1/{path}/?{PERIOD}{currency}')
    assert answer.status_code == 400
    assert answer.json() == {'error': 'Choose one currency for this report: THB, USD or SGD.'}


@pytest.mark.parametrize('path', REPORTS)
@pytest.mark.parametrize('currency', ['THB', 'USD', 'SGD'])
def test_a_report_in_one_currency_answers(client, path, currency):
    assert client.get(f'/api/v1/{path}/?{PERIOD}&currency={currency}').status_code == 200


def test_each_currency_shows_only_its_own_money(client):
    category = ExpenseCategory.objects.create(name='Invented rent', category_type='opex_gna')
    for currency, amount in (('THB', 1000), ('USD', 20), ('SGD', 3)):
        ExpenseEntry.objects.create(category=category, description='Rent', amount=amount, currency=currency,
                                    expense_date=date(2026, 6, 1), due_date=date(2026, 6, 30), status='approved')
    for currency, amount in (('THB', 1000), ('USD', 20), ('SGD', 3)):
        costs = client.get(f'/api/v1/profit-loss/monthly/?{PERIOD}&currency={currency}').json()
        assert costs['operating_expenses']['gna']['total'] == amount and costs['currency'] == currency
        assert client.get(f'/api/v1/ap-aging/summary/?currency={currency}').json()['total_ap'] == amount

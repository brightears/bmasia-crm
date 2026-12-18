"""A website edit of a quote replaces its lines: list prices and tax sent back unchanged must survive it.

Invented data only. The form's side is in bmasia-crm-frontend/src/components/QuoteForm.keepsData.test.tsx.
"""
from datetime import date
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from crm_app.models import Company, Quote, QuoteLineItem, User

pytestmark = pytest.mark.django_db

LINE_FIELDS = ('product_service', 'description', 'quantity', 'unit_price', 'unit_value', 'discount_percentage', 'tax_rate')


def test_list_price_and_tax_stored_only_on_the_quote_survive_an_edit():
    api = APIClient()
    api.force_authenticate(User.objects.create_user('quote-edit-admin', role='Admin'))
    company = Company.objects.create(name='Keeps data hotel', billing_entity='BMAsia Limited')
    quote = Quote.objects.create(
        company=company, quote_number='HK-QT269931', status='Draft', currency='THB', tax_amount=Decimal('63.00'),
        valid_from=date(2026, 12, 1), valid_until=date(2026, 12, 31))
    QuoteLineItem.objects.create(quote=quote, product_service='Beat Breeze', description='Music', unit_price=Decimal('900'))
    QuoteLineItem.objects.create(quote=quote, product_service='Soundtrack Player', description='Player',
                                 unit_price=Decimal('0'), unit_value=Decimal('600'))
    url = f'/api/v1/quotes/{quote.pk}/'
    loaded = api.get(url).json()

    response = api.put(url, {
        'quote_number': loaded['quote_number'], 'company': loaded['company'], 'status': 'Draft', 'currency': 'THB',
        'valid_from': loaded['valid_from'], 'valid_until': loaded['valid_until'], 'notes': 'New note',
        'subtotal': 900, 'discount_amount': 0, 'tax_amount': 63, 'total_value': 963,
        'line_items': [{field: line[field] for field in LINE_FIELDS} for line in loaded['line_items']],
    }, format='json')

    assert response.status_code == 200, response.content
    stored = Quote.objects.get(pk=quote.pk)
    assert (stored.notes, stored.tax_amount, stored.total_value) == ('New note', Decimal('63.00'), Decimal('963.00'))
    assert list(stored.line_items.values_list('description', 'unit_value')) == [
        ('Music', None), ('Player', Decimal('600.00'))]

"""A website edit of a quote replaces its lines: list prices and tax sent back unchanged must survive it.

Invented data only. The form's side is in bmasia-crm-frontend/src/components/QuoteForm.keepsData.test.tsx.
"""
from datetime import date
from decimal import Decimal
from io import BytesIO

import pytest
from pypdf import PdfReader
from rest_framework.test import APIClient

from crm_app.models import Company, Quote, QuoteLineItem, User
from crm_app.services.quote_conversion import convert_quote_to_contract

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


@pytest.mark.parametrize('line_discount, discount, tax, total', [
    ('0', '0', '70.00', '1070.00'),
    ('0', '100.00', '63.00', '963.00'),
    # equal to the line discounts, but subtracted from the stored total: not a copy of them
    ('10', '100.00', '63.00', '863.00'),
])
def test_total_stays_when_the_form_sends_the_tax_missing_from_the_tax_amount(line_discount, discount, tax, total):
    """The stored total includes the tax of the lines while tax_amount is 0; the form sends that tax."""
    api = APIClient()
    api.force_authenticate(User.objects.create_user('quote-edit-admin', role='Admin'))
    company = Company.objects.create(name='Missing tax hotel', billing_entity='BMAsia (Thailand) Co., Ltd.')
    quote = Quote.objects.create(
        company=company, quote_number='TH-QT269932', status='Draft', currency='THB', discount_amount=Decimal(discount),
        valid_from=date(2026, 12, 1), valid_until=date(2026, 12, 31))
    line = {'product_service': 'Beat Breeze', 'description': 'Music', 'quantity': '1', 'unit_price': '1000.00',
            'discount_percentage': line_discount, 'tax_rate': '7'}
    QuoteLineItem.objects.create(quote=quote, **line)
    Quote.objects.filter(pk=quote.pk).update(total_value=Decimal(total))

    response = api.put(f'/api/v1/quotes/{quote.pk}/', {
        'quote_number': quote.quote_number, 'company': str(company.pk), 'status': 'Draft', 'currency': 'THB',
        'valid_from': '2026-12-01', 'valid_until': '2026-12-31', 'discount_amount': discount, 'tax_amount': tax,
        'total_value': total, 'line_items': [line],
    }, format='json')

    assert response.status_code == 200, response.content
    quote.refresh_from_db()
    assert (quote.discount_amount, quote.tax_amount, quote.total_value) == (Decimal(discount), Decimal(tax), Decimal(total))


def _pdf_text(response):
    assert response.status_code == 200, response.content[:300]
    return ' '.join(' '.join(page.extract_text() or '' for page in PdfReader(BytesIO(response.content)).pages).split())


def test_seven_percent_on_the_lines_of_a_quote_whose_vat_was_stored_only_on_the_quote():
    """The form opens such a quote with 7% on its lines and sends the stored tax back, then the tax of changed lines."""
    api = APIClient()
    api.force_authenticate(User.objects.create_user('quote-edit-admin', role='Admin'))
    company = Company.objects.create(
        name='Vat on lines hotel', country='Thailand', billing_entity='BMAsia (Thailand) Co., Ltd.')
    quote = Quote.objects.create(
        company=company, quote_number='TH-QT269933', status='Draft', currency='THB', subtotal=Decimal('10.50'),
        tax_amount=Decimal('0.73'), total_value=Decimal('11.23'), valid_from=date(2026, 12, 1), valid_until=date(2026, 12, 31))
    QuoteLineItem.objects.create(quote=quote, product_service='Beat Breeze', description='Music', unit_price=Decimal('10.50'))
    QuoteLineItem.objects.create(quote=quote, product_service='Soundtrack Player', description='Player',
                                 unit_price=Decimal('0'), unit_value=Decimal('600'))
    url = f'/api/v1/quotes/{quote.pk}/'
    pdf_before = _pdf_text(api.get(f'{url}pdf/'))

    def save(lines, tax):
        response = api.put(url, {
            'quote_number': quote.quote_number, 'company': str(company.pk), 'status': 'Draft', 'currency': 'THB',
            'valid_from': '2026-12-01', 'valid_until': '2026-12-31', 'discount_amount': 0, 'tax_amount': tax,
            'line_items': [{field: line[field] for field in LINE_FIELDS} for line in lines],
        }, format='json')
        assert response.status_code == 200, response.content
        loaded = api.get(url).json()
        return loaded, tuple(loaded[field] for field in ('subtotal', 'tax_amount', 'total_value'))

    opened = [{**line, 'tax_rate': 7} for line in api.get(url).json()['line_items']]
    loaded, totals = save(opened, 0.73)  # 7% is 0.735: the stored tax stays, whichever way it was rounded
    assert totals == ('10.50', '0.73', '11.23')
    assert [(line['tax_rate'], line['unit_value']) for line in loaded['line_items']] == [('7.00', None), ('7.00', '600.00')]
    assert _pdf_text(api.get(f'{url}pdf/')) == pdf_before

    added = {**loaded['line_items'][0], 'description': 'Second zone', 'unit_price': 1000}
    _, totals = save([*loaded['line_items'], added], 70.74)
    assert totals == ('1010.50', '70.74', '1081.24')


def test_contract_from_a_quote_is_the_same_with_the_vat_on_its_lines():
    """The contract and its PDF take the tax from the quote; only the rate stored on the contract's lines differs."""
    api = APIClient()
    api.force_authenticate(User.objects.create_user('quote-edit-admin', role='Admin'))
    company = Company.objects.create(
        name='Vat on lines hotel', country='Thailand', billing_entity='BMAsia (Thailand) Co., Ltd.')

    def contract_from(number, tax_rate):
        quote = Quote.objects.create(
            company=company, quote_number=number, status='Accepted', currency='THB', subtotal=Decimal('102300.00'),
            tax_amount=Decimal('7161.00'), total_value=Decimal('109461.00'), valid_from=date(2026, 12, 1),
            valid_until=date(2026, 12, 31))
        for price in ('100000', '2300'):
            QuoteLineItem.objects.create(quote=quote, product_service='Beat Breeze', description=f'Zone {price}',
                                         unit_price=Decimal(price), tax_rate=tax_rate)
        contract, _ = convert_quote_to_contract(quote, {'notes': 'Same'})
        text = _pdf_text(api.get(f'/api/v1/contracts/{contract.pk}/pdf/')).replace(contract.contract_number, 'NUMBER')
        return contract, text

    (old, old_text), (new, new_text) = contract_from('TH-QT269934', 0), contract_from('TH-QT269935', 7)
    for contract in (old, new):
        contract.refresh_from_db()
        assert (contract.value, contract.tax_rate, contract.tax_amount, contract.total_value) == (
            Decimal('102300.00'), Decimal('7.00'), Decimal('7161.00'), Decimal('109461.00'))
    assert '7% VAT (THB 7,161.00)' in new_text
    assert new_text == old_text
    assert {line.tax_rate for line in old.line_items.all()} == {Decimal('0')}
    assert {line.tax_rate for line in new.line_items.all()} == {Decimal('7')}

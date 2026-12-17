"""Quotes saved from the website: a line discount is subtracted once.

`discount_amount` is a discount on the whole quote, on top of the line discounts. The website form used
to copy the sum of the line discounts into it; a browser tab opened before the fix still does.

Invented data only. The same cases and figures are in
bmasia-crm-frontend/src/components/QuoteForm.totals.test.tsx.
"""
import json
from datetime import date
from decimal import Decimal
from io import BytesIO

import pytest
from django.core import mail
from django.test import override_settings
from pypdf import PdfReader
from rest_framework.test import APIClient

from crm_app import mcp
from crm_app.models import Company, Quote, QuoteLineItem, User
from crm_app.services.email_service import EmailService

pytestmark = pytest.mark.django_db

QUOTES = '/api/v1/quotes/'

# (quantity, unit price, discount %, tax %) per line; then subtotal, sum of line discounts, tax, total
CASES = {
    'one line': ([('1', '1000.00', '10', '0')], '900.00', '100.00', '0.00', '900.00'),
    'one line with VAT': ([('1', '1000.00', '10', '7')], '900.00', '100.00', '63.00', '963.00'),
    'several lines': ([('2', '500.00', '10', '7'), ('1', '300.00', '0', '7'), ('3', '99.99', '5', '0')],
                      '1484.97', '115.00', '84.00', '1568.97'),
    'half cents': ([('1', '10.30', '25', '0'), ('1', '10.10', '25', '0'), ('1', '0.30', '25', '0')],
                   '15.54', '5.18', '0.00', '15.54'),
}
cases = pytest.mark.parametrize(
    'lines, subtotal, line_discounts, tax, total', CASES.values(), ids=CASES.keys())


@pytest.fixture
def api():
    client = APIClient(raise_request_exception=False)
    client.force_authenticate(User.objects.create_user('quote-discount-admin', role='Admin'))
    return client


@pytest.fixture
def company():
    return Company.objects.create(name='Line discount hotel', billing_entity='BMAsia Limited')


def _line_payload(lines):
    return [{'product_service': 'Beat Breeze', 'description': f'Line {number}', 'quantity': quantity,
             'unit_price': price, 'discount_percentage': discount, 'tax_rate': tax}
            for number, (quantity, price, discount, tax) in enumerate(lines, start=1)]


def _payload(company, lines, discount, tax, total, **more):
    return {'company': str(company.pk), 'quote_number': 'HK-QT269921', 'status': 'Draft', 'currency': 'USD',
            'valid_from': '2026-12-01', 'valid_until': '2026-12-31', 'discount_amount': discount,
            'tax_amount': tax, 'total_value': total, 'line_items': _line_payload(lines), **more}


def _stored_quote(company, lines, discount, tax, total):
    """A stored quote with exactly these totals, whatever its lines add up to."""
    quote = Quote.objects.create(
        company=company, quote_number='HK-QT269921', status='Draft', currency='USD',
        valid_from=date(2026, 12, 1), valid_until=date(2026, 12, 31))
    for line in _line_payload(lines):
        QuoteLineItem.objects.create(quote=quote, **line)
    Quote.objects.filter(pk=quote.pk).update(
        discount_amount=Decimal(discount), tax_amount=Decimal(tax), total_value=Decimal(total))
    quote.refresh_from_db()
    return quote


def _assert_stored(pk, subtotal, discount, tax, total):
    stored = Quote.objects.get(pk=pk)
    assert (stored.subtotal, stored.discount_amount, stored.tax_amount, stored.total_value) == tuple(
        map(Decimal, (subtotal, discount, tax, total)))


# --- what the fixed form sends ---

@cases
def test_create_stores_the_total_the_form_shows(api, company, lines, subtotal, line_discounts, tax, total):
    response = api.post(QUOTES, _payload(company, lines, '0', tax, total), format='json')

    assert response.status_code == 201, response.content
    _assert_stored(response.data['id'], subtotal, '0.00', tax, total)


@cases
def test_edit_stores_the_total_the_form_shows(api, company, lines, subtotal, line_discounts, tax, total):
    quote = _stored_quote(company, [('1', '50.00', '0', '0')], '0', '0', '50.00')

    response = api.put(f'{QUOTES}{quote.pk}/', _payload(company, lines, '0', tax, total), format='json')

    assert response.status_code == 200, response.content
    _assert_stored(quote.pk, subtotal, '0.00', tax, total)


# --- what the form sent before the fix: line discounts copied into discount_amount ---

@cases
def test_create_with_copied_line_discounts_subtracts_them_once(
        api, company, lines, subtotal, line_discounts, tax, total):
    response = api.post(QUOTES, _payload(company, lines, line_discounts, tax, total), format='json')

    assert response.status_code == 201, response.content
    _assert_stored(response.data['id'], subtotal, '0.00', tax, total)
    assert Decimal(response.data['total_value']) == Decimal(total)


@cases
def test_edit_with_copied_line_discounts_subtracts_them_once(
        api, company, lines, subtotal, line_discounts, tax, total):
    quote = _stored_quote(company, lines, line_discounts, tax, total)

    response = api.put(f'{QUOTES}{quote.pk}/', _payload(company, lines, line_discounts, tax, total), format='json')

    assert response.status_code == 200, response.content
    _assert_stored(quote.pk, subtotal, '0.00', tax, total)


@cases
def test_replacing_the_lines_of_a_stored_copy_keeps_the_total(
        api, company, lines, subtotal, line_discounts, tax, total):
    quote = _stored_quote(company, lines, line_discounts, tax, total)

    response = api.patch(f'{QUOTES}{quote.pk}/', {'line_items': _line_payload(lines)}, format='json')

    assert response.status_code == 200, response.content
    _assert_stored(quote.pk, subtotal, '0.00', tax, total)


# --- a discount on the whole quote is kept ---

def test_a_whole_quote_discount_is_subtracted_on_top_of_line_discounts(api, company):
    lines = CASES['one line with VAT'][0]
    quote = _stored_quote(company, lines, '50.00', '63.00', '913.00')

    response = api.put(f'{QUOTES}{quote.pk}/', _payload(company, lines, '50.00', '63.00', '913.00'), format='json')

    assert response.status_code == 200, response.content
    _assert_stored(quote.pk, '900.00', '50.00', '63.00', '913.00')


def test_a_whole_quote_discount_equal_to_the_line_discounts_is_kept(api, company):
    # The stated total subtracts it, so it is not a copy.
    lines = CASES['one line with VAT'][0]
    quote = _stored_quote(company, lines, '100.00', '63.00', '863.00')

    put = api.put(f'{QUOTES}{quote.pk}/', _payload(company, lines, '100.00', '63.00', '863.00'), format='json')
    _assert_stored(quote.pk, '900.00', '100.00', '63.00', '863.00')
    patch = api.patch(f'{QUOTES}{quote.pk}/', {'line_items': _line_payload(lines)}, format='json')
    _assert_stored(quote.pk, '900.00', '100.00', '63.00', '863.00')

    assert (put.status_code, patch.status_code) == (200, 200)


def test_a_whole_quote_discount_without_a_stated_total_is_kept(api, company):
    lines = CASES['one line'][0]
    payload = _payload(company, lines, '100.00', '0.00', '0')
    del payload['total_value']

    response = api.post(QUOTES, payload, format='json')

    assert response.status_code == 201, response.content
    _assert_stored(response.data['id'], '900.00', '100.00', '0.00', '800.00')


def test_a_whole_quote_discount_on_undiscounted_lines_is_kept(api, company):
    lines = [('1', '1000.00', '0', '0')]

    response = api.post(QUOTES, _payload(company, lines, '100.00', '0.00', '1000.00'), format='json')

    assert response.status_code == 201, response.content
    _assert_stored(response.data['id'], '1000.00', '100.00', '0.00', '900.00')


# --- agents write what they say ---

def test_an_agent_write_keeps_the_discount_it_names(company):
    lines = CASES['one line'][0]
    fields = _payload(company, lines, '100.00', '0.00', '900.00')

    created = json.loads(mcp.create_record('quote', json.dumps(fields)))

    _assert_stored(created['id'], '900.00', '100.00', '0.00', '800.00')


# --- the customer's PDF adds up and names the line discount ---

def _pdf_text(data):
    return ' '.join(' '.join(page.extract_text() for page in PdfReader(BytesIO(data)).pages).split())


@pytest.mark.parametrize('discount, total, discount_row', [
    ('0', '963.00', None),
    ('100.00', '963.00', None),  # copied by the old form
    ('50.00', '913.00', 'Discount (5%) -USD 50.00'),
])
def test_the_pdf_totals_add_up(api, company, discount, total, discount_row):
    lines = CASES['one line with VAT'][0]
    created = api.post(QUOTES, _payload(company, lines, discount, '63.00', total), format='json')

    response = api.get(f"{QUOTES}{created.data['id']}/pdf/")

    assert response.status_code == 200
    text = _pdf_text(response.content)
    assert 'USD 1,000.00' in text and 'USD 900.00 10% discount' in text and 'Subtotal USD 900.00' in text
    assert 'Tax (7%) USD 63.00' in text and f'Total (per year) USD {total}' in text
    if discount_row:
        assert discount_row in text
    else:
        assert 'Discount (' not in text


@override_settings(COMMERCIAL_DOCUMENT_V2_PREVIEW_ENABLED=True)
def test_every_quote_pdf_names_the_line_discount(api, company):
    quote = _stored_quote(company, [('1', '1000.00', '12.50', '0')], '0', '0', '875.00')

    download = api.get(f'{QUOTES}{quote.pk}/pdf/').content
    preview = api.get(f'{QUOTES}{quote.pk}/preview-pdf/').content
    sent, message = EmailService().send_quote_email(
        quote.pk, recipients=['pat@lagoon.test'], subject='Quote', body='Synthetic body text.')
    assert sent, message
    attached = next(data for name, data, _type in mail.outbox[0].attachments if name.endswith('.pdf'))

    for pdf in (download, preview, attached):
        assert 'USD 875.00 12.5% discount' in _pdf_text(pdf)

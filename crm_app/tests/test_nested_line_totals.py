"""Quote totals always come from the stored lines, and invoice lines can be sent back as read.

Invented data only.
"""
from datetime import date
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from crm_app.models import AuditLog, Company, Invoice, InvoiceLineItem, Quote, QuoteLineItem, User
from crm_app.serializers import InvoiceSerializer

pytestmark = pytest.mark.django_db

INVOICES = '/api/v1/invoices/'
QUOTES = '/api/v1/quotes/'
PRICES = [('300.00',), ('300.00', '100.00'), ('100.00', '300.00', '50.00')]


@pytest.fixture
def api():
    client = APIClient(raise_request_exception=False)
    client.force_authenticate(User.objects.create_user('nested-lines-admin', role='Admin'))
    return client


@pytest.fixture
def company():
    return Company.objects.create(name='Nested lines hotel', billing_entity='BMAsia Limited')


@pytest.fixture
def quote(company):
    """A stored quote with two lines, a discount and tax."""
    quote = Quote.objects.create(
        company=company, quote_number='HK-QT269911', status='Draft', currency='USD',
        valid_from=date(2026, 12, 1), valid_until=date(2026, 12, 31),
        discount_amount=Decimal('10.00'), tax_amount=Decimal('7.00'),
    )
    for number in (1, 2):
        QuoteLineItem.objects.create(
            quote=quote, product_service='Soundtrack Your Brand', description=f'Old line {number}',
            quantity=Decimal('1'), unit_price=Decimal('1000.00'))
    return quote


@pytest.fixture
def invoice(company):
    invoice = Invoice.objects.create(
        company=company, invoice_number='HK-IV269911', status='Draft', currency='USD',
        issue_date=date(2026, 12, 1), due_date=date(2026, 12, 31),
        amount=Decimal('250.00'), tax_amount=Decimal('17.50'), total_amount=Decimal('267.50'),
    )
    for number, price in ((1, '100.00'), (2, '150.00')):
        InvoiceLineItem.objects.create(
            invoice=invoice, product_service='Soundtrack Your Brand', description=f'Line {number}',
            quantity=Decimal('1'), unit_price=Decimal(price), tax_rate=Decimal('7.00'),
            service_period_start=date(2027, 1, 1), service_period_end=date(2027, 12, 31))
    return invoice


def _lines(prices):
    return [{'product_service': 'Beat Breeze', 'description': f'New line {number}', 'quantity': '1.00',
             'unit_price': price, 'discount_percentage': '0.00', 'tax_rate': '0.00'}
            for number, price in enumerate(prices, start=1)]


def _quote_payload(company, prices):
    return {'company': str(company.pk), 'quote_number': 'HK-QT269911', 'status': 'Draft', 'currency': 'USD',
            'valid_from': '2026-12-01', 'valid_until': '2026-12-31',
            'discount_amount': '10.00', 'tax_amount': '7.00', 'line_items': _lines(prices)}


def _assert_quote_totals(response, prices):
    """The stored row and the response both show the sum of every line, less discount, plus tax."""
    subtotal = sum(map(Decimal, prices), Decimal('0'))
    total = subtotal - Decimal('10.00') + Decimal('7.00')
    stored = Quote.objects.get(pk=response.data['id'])
    assert [line.unit_price for line in stored.line_items.all()] == list(map(Decimal, prices))
    assert (stored.subtotal, stored.total_value) == (subtotal, total)
    assert (Decimal(response.data['subtotal']), Decimal(response.data['total_value'])) == (subtotal, total)
    assert [line['unit_price'] for line in response.data['line_items']] == list(prices)


# --- quote totals ---

@pytest.mark.parametrize('prices', PRICES, ids=len)
def test_quote_put_stores_the_total_of_every_line(api, company, quote, prices):
    response = api.put(f'{QUOTES}{quote.pk}/', _quote_payload(company, prices), format='json')

    assert response.status_code == 200, response.content
    _assert_quote_totals(response, prices)


@pytest.mark.parametrize('prices', PRICES, ids=len)
def test_quote_patch_stores_the_total_of_every_line(api, quote, prices):
    response = api.patch(f'{QUOTES}{quote.pk}/', {'line_items': _lines(prices)}, format='json')

    assert response.status_code == 200, response.content
    _assert_quote_totals(response, prices)


@pytest.mark.parametrize('prices', PRICES, ids=len)
def test_quote_create_stores_the_total_of_every_line(api, company, prices):
    response = api.post(QUOTES, _quote_payload(company, prices), format='json')

    assert response.status_code == 201, response.content
    _assert_quote_totals(response, prices)


def test_quote_patch_with_no_lines_clears_the_total(api, quote):
    response = api.patch(f'{QUOTES}{quote.pk}/', {'line_items': []}, format='json')

    assert response.status_code == 200, response.content
    _assert_quote_totals(response, ())


def test_quote_audit_entry_records_every_new_line_and_the_right_total(api, quote):
    # The audit snapshot is taken from the same instance, before the response is built.
    response = api.patch(f'{QUOTES}{quote.pk}/', {'line_items': _lines(('300.00', '100.00'))}, format='json')

    assert response.status_code == 200, response.content
    changes = AuditLog.objects.get(model_name='Quote', record_id=str(quote.pk), action='UPDATE').changes
    assert [line['unit_price'] for line in changes['line_items']['new']] == ['300.00', '100.00']
    assert Decimal(changes['subtotal']['new']) == Decimal('400.00')


def test_saving_a_line_ignores_lines_already_loaded_on_the_quote(quote):
    # A quote loaded with its lines keeps that list; the total must be read from the database.
    loaded = Quote.objects.prefetch_related('line_items').get(pk=quote.pk)
    assert len(loaded.line_items.all()) == 2

    QuoteLineItem.objects.create(quote=loaded, product_service='Beat Breeze', description='Added',
                                 quantity=Decimal('1'), unit_price=Decimal('500.00'))

    quote.refresh_from_db()
    assert (quote.subtotal, quote.total_value) == (Decimal('2500.00'), Decimal('2497.00'))


# --- invoice lines sent back as read ---

def _line_values(invoice):
    return list(InvoiceLineItem.objects.filter(invoice=invoice).order_by('description').values_list(
        'product_service', 'description', 'quantity', 'unit_price', 'tax_rate', 'line_total',
        'service_period_start', 'service_period_end'))


def test_invoice_lines_can_be_sent_back_exactly_as_read(api, invoice):
    before = _line_values(invoice)
    read = api.get(f'{INVOICES}{invoice.pk}/').json()
    assert [line['invoice'] for line in read['line_items']] == [str(invoice.pk)] * 2

    response = api.patch(f'{INVOICES}{invoice.pk}/', {'line_items': read['line_items']}, format='json')

    assert response.status_code == 200, response.content
    assert _line_values(invoice) == before
    assert len(response.json()['line_items']) == 2


def test_invoice_lines_stay_on_the_invoice_being_saved(api, company, invoice):
    # Lines copied from another invoice still name it; they must be stored on this one.
    other = Invoice.objects.create(
        company=company, invoice_number='HK-IV269912', status='Draft', currency='USD',
        issue_date=date(2026, 12, 1), due_date=date(2026, 12, 31),
        amount=Decimal('0'), total_amount=Decimal('0'))
    copied = api.get(f'{INVOICES}{invoice.pk}/').json()['line_items']

    response = api.patch(f'{INVOICES}{other.pk}/', {'line_items': copied}, format='json')

    assert response.status_code == 200, response.content
    assert _line_values(other) == _line_values(invoice)
    assert InvoiceLineItem.objects.filter(invoice=invoice).count() == 2


def test_a_new_invoice_accepts_lines_copied_from_another(api, company, invoice):
    copied = api.get(f'{INVOICES}{invoice.pk}/').json()['line_items']

    response = api.post(INVOICES, {
        'company': str(company.pk), 'invoice_number': 'HK-IV269913', 'status': 'Draft', 'currency': 'USD',
        'issue_date': '2026-12-01', 'due_date': '2026-12-31', 'amount': '250.00', 'tax_amount': '17.50',
        'discount_amount': '0.00', 'total_amount': '267.50', 'line_items': copied,
    }, format='json')

    assert response.status_code == 201, response.content
    assert _line_values(Invoice.objects.get(pk=response.data['id'])) == _line_values(invoice)
    assert InvoiceLineItem.objects.filter(invoice=invoice).count() == 2


def test_the_invoice_serializer_accepts_the_lines_it_returns(invoice):
    # The path used by agents: the serializer without the REST view.
    data = {'line_items': InvoiceSerializer(invoice).data['line_items']}
    serializer = InvoiceSerializer(invoice, data=data, partial=True)
    serializer.is_valid(raise_exception=True)

    serializer.save()

    assert InvoiceLineItem.objects.filter(invoice=invoice).count() == 2

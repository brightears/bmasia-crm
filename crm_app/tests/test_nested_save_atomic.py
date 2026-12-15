"""Saving an invoice or quote together with its lines is all-or-nothing.

The serializers save the parent, delete its lines and write the new ones. An
error on any line used to leave the parent changed and its lines gone, or a new
document stored without lines. Invented data only.
"""
from datetime import date
from decimal import Decimal
from unittest import mock

import pytest
from rest_framework.test import APIClient

from crm_app.models import (
    AuditLog, Company, DocumentSequence, Invoice, InvoiceLineItem, Opportunity, Quote, QuoteActivity,
    QuoteLineItem, RevenueRecognitionSchedule, Task, User,
)
from crm_app.serializers import InvoiceSerializer, QuoteSerializer

pytestmark = pytest.mark.django_db

INVOICES = '/api/v1/invoices/'
QUOTES = '/api/v1/quotes/'
# tax_rate is given so the only error in these tests is the one they force.
NEW_LINES = [
    {'product_service': 'Beat Breeze', 'description': 'New line 1', 'quantity': '1.00',
     'unit_price': '300.00', 'tax_rate': '0.00'},
    {'product_service': 'Beat Breeze', 'description': 'New line 2', 'quantity': '2.00',
     'unit_price': '50.00', 'tax_rate': '0.00'},
]


class LineError(RuntimeError):
    pass


@pytest.fixture
def api():
    client = APIClient(raise_request_exception=False)
    client.force_authenticate(User.objects.create_user('nested-save-admin', role='Admin'))
    return client


@pytest.fixture
def company():
    return Company.objects.create(name='Nested save hotel', billing_entity='BMAsia Limited')


@pytest.fixture
def invoice(company):
    invoice = Invoice.objects.create(
        company=company, invoice_number='HK-IV269901', status='Draft', currency='USD', notes='Old notes',
        issue_date=date(2026, 12, 1), due_date=date(2026, 12, 31),
        service_period_start=date(2027, 1, 1), service_period_end=date(2027, 12, 31),
        amount=Decimal('200.00'), total_amount=Decimal('200.00'),
    )
    for number in (1, 2):
        InvoiceLineItem.objects.create(
            invoice=invoice, product_service='Soundtrack Your Brand', description=f'Old line {number}',
            quantity=Decimal('1'), unit_price=Decimal('100.00'), tax_rate=Decimal('0'))
    return invoice


@pytest.fixture
def quote(company):
    quote = Quote.objects.create(
        company=company, quote_number='HK-QT269901', status='Draft', currency='USD', notes='Old notes',
        valid_from=date(2026, 12, 1), valid_until=date(2026, 12, 31),
    )
    for number in (1, 2):
        QuoteLineItem.objects.create(
            quote=quote, product_service='Soundtrack Your Brand', description=f'Old line {number}',
            quantity=Decimal('1'), unit_price=Decimal('100.00'))
    quote.refresh_from_db()
    return quote


def _second_line_fails(model):
    """The first new line is stored, the second raises."""
    real_save, calls = model.save, []

    def save(self, *args, **kwargs):
        calls.append(self)
        if len(calls) == 2:
            raise LineError('forced error on the second line')
        return real_save(self, *args, **kwargs)

    return mock.patch.object(model, 'save', save)


def _stored(parent):
    """Every stored column of the document and of its lines."""
    model = type(parent)
    return (model.objects.filter(pk=parent.pk).values().get(),
            list(parent.line_items.model.objects.filter(
                **{model._meta.model_name: parent.pk}).order_by('pk').values()))


def _descriptions(parent):
    return sorted(parent.line_items.model.objects.filter(
        **{type(parent)._meta.model_name: parent.pk}).values_list('description', flat=True))


def _invoice_payload(company):
    return {'company': str(company.pk), 'invoice_number': 'HK-IV269902', 'status': 'Draft', 'currency': 'USD',
            'issue_date': '2026-12-01', 'due_date': '2026-12-31',
            'service_period_start': '2027-01-01', 'service_period_end': '2027-12-31',
            'amount': '400.00', 'tax_amount': '0.00', 'discount_amount': '0.00', 'total_amount': '400.00',
            'line_items': NEW_LINES}


def _quote_payload(company):
    return {'company': str(company.pk), 'quote_number': 'HK-QT269902', 'status': 'Draft', 'currency': 'USD',
            'valid_from': '2026-12-01', 'valid_until': '2026-12-31', 'line_items': NEW_LINES}


# --- an error on a line leaves everything as it was ---

def test_invoice_update_that_fails_on_a_line_changes_nothing(api, invoice):
    before = _stored(invoice)

    with _second_line_fails(InvoiceLineItem):
        response = api.patch(f'{INVOICES}{invoice.pk}/', {'notes': 'New notes', 'line_items': NEW_LINES},
                             format='json')

    assert response.status_code == 500
    assert _stored(invoice) == before
    assert not AuditLog.objects.filter(model_name='Invoice', record_id=str(invoice.pk)).exists()


def test_invoice_update_that_fails_on_a_line_keeps_the_revenue_schedules(api, invoice):
    assert api.patch(f'{INVOICES}{invoice.pk}/', {'notes': 'Saved'}, format='json').status_code == 200
    schedules = set(RevenueRecognitionSchedule.objects.filter(invoice=invoice)
                    .values_list('pk', 'invoice_line_item', 'status'))
    assert len(schedules) == 2

    with _second_line_fails(InvoiceLineItem):
        api.patch(f'{INVOICES}{invoice.pk}/', {'line_items': NEW_LINES}, format='json')

    assert set(RevenueRecognitionSchedule.objects.filter(invoice=invoice)
               .values_list('pk', 'invoice_line_item', 'status')) == schedules


def test_invoice_create_that_fails_on_a_line_stores_nothing(api, company):
    with _second_line_fails(InvoiceLineItem):
        response = api.post(INVOICES, _invoice_payload(company), format='json')

    assert response.status_code == 500
    assert not Invoice.objects.exists()
    assert not InvoiceLineItem.objects.exists()
    assert not AuditLog.objects.filter(model_name='Invoice').exists()
    assert not RevenueRecognitionSchedule.objects.exists()


def test_quote_update_that_fails_on_a_line_changes_nothing(api, quote):
    before = _stored(quote)

    with _second_line_fails(QuoteLineItem):
        response = api.patch(f'{QUOTES}{quote.pk}/', {'notes': 'New notes', 'line_items': NEW_LINES}, format='json')

    assert response.status_code == 500
    assert _stored(quote) == before
    assert not QuoteActivity.objects.filter(quote=quote).exists()


def test_quote_create_that_fails_on_a_line_stores_nothing(api, company):
    with _second_line_fails(QuoteLineItem):
        response = api.post(QUOTES, _quote_payload(company), format='json')

    assert response.status_code == 500
    for model in (Quote, QuoteLineItem, QuoteActivity, Opportunity, Task):
        assert not model.objects.exists(), model.__name__
    assert not AuditLog.objects.filter(model_name='Quote').exists()


@pytest.mark.parametrize('serializer_class, line_model, document', [
    (InvoiceSerializer, InvoiceLineItem, 'invoice'), (QuoteSerializer, QuoteLineItem, 'quote'),
])
def test_the_serializer_alone_is_all_or_nothing(serializer_class, line_model, document, request):
    # Not every caller opens a transaction of its own, so the rule belongs to the serializer.
    parent = request.getfixturevalue(document)
    before = _stored(parent)
    serializer = serializer_class(parent, data={'notes': 'New notes', 'line_items': NEW_LINES}, partial=True)
    serializer.is_valid(raise_exception=True)

    with _second_line_fails(line_model), pytest.raises(LineError):
        serializer.save()

    assert _stored(parent) == before


# --- what a successful save does is unchanged ---

def test_invoice_create_still_writes_lines_audit_and_revenue_schedules(api, company):
    response = api.post(INVOICES, _invoice_payload(company), format='json')

    assert response.status_code == 201, response.content
    invoice = Invoice.objects.get()
    assert _descriptions(invoice) == ['New line 1', 'New line 2']
    assert AuditLog.objects.filter(model_name='Invoice', record_id=str(invoice.pk), action='CREATE').count() == 1
    assert sorted(RevenueRecognitionSchedule.objects.filter(invoice=invoice).values_list('amount', flat=True)) == [
        Decimal('100.00'), Decimal('300.00')]


def test_invoice_update_still_replaces_lines_and_revenue_schedules(api, invoice):
    response = api.patch(f'{INVOICES}{invoice.pk}/', {'notes': 'New notes', 'line_items': NEW_LINES}, format='json')

    assert response.status_code == 200, response.content
    invoice.refresh_from_db()
    assert invoice.notes == 'New notes'
    assert _descriptions(invoice) == ['New line 1', 'New line 2']
    assert AuditLog.objects.filter(model_name='Invoice', record_id=str(invoice.pk), action='UPDATE').count() == 1
    assert set(RevenueRecognitionSchedule.objects.filter(invoice=invoice)
               .values_list('invoice_line_item', flat=True)) == set(invoice.line_items.values_list('pk', flat=True))


def test_an_invoice_is_kept_when_only_the_revenue_schedule_fails(api, company):
    # The view logs that error and carries on; it must not take the saved invoice with it.
    with mock.patch('crm_app.services.revenue_recognition_service.RevenueRecognitionService'
                    '.generate_schedule_from_invoice', side_effect=LineError('forced')):
        response = api.post(INVOICES, _invoice_payload(company), format='json')

    assert response.status_code == 201, response.content
    assert _descriptions(Invoice.objects.get()) == ['New line 1', 'New line 2']


def test_quote_create_still_writes_lines_totals_activity_opportunity_and_audit(api, company):
    response = api.post(QUOTES, _quote_payload(company), format='json')

    assert response.status_code == 201, response.content
    quote = Quote.objects.get()
    assert _descriptions(quote) == ['New line 1', 'New line 2']
    assert (quote.subtotal, quote.total_value) == (Decimal('400.00'), Decimal('400.00'))
    assert quote.opportunity == Opportunity.objects.get()
    assert [activity.activity_type for activity in quote.activities.all()] == ['Created']
    assert AuditLog.objects.filter(model_name='Quote', record_id=str(quote.pk), action='CREATE').count() == 1


def test_quote_update_still_replaces_lines_activity_and_audit(api, quote):
    response = api.patch(f'{QUOTES}{quote.pk}/', {'line_items': NEW_LINES}, format='json')

    assert response.status_code == 200, response.content
    quote.refresh_from_db()
    assert _descriptions(quote) == ['New line 1', 'New line 2']
    assert [activity.activity_type for activity in quote.activities.all()] == ['Updated']
    assert AuditLog.objects.filter(model_name='Quote', record_id=str(quote.pk), action='UPDATE').count() == 1

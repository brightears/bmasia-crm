"""An invoice line's total is quantity x unit price plus tax, whatever number types the caller left in place.

A line created without tax_rate holds the model default, the int 0, until it is read back from the database.
`0 / 100` is a float, and Decimal x float raises TypeError, so the line could not be saved.
"""
import json
from datetime import date
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from crm_app.mcp import create_record, update_record
from crm_app.models import Company, Invoice, InvoiceLineItem, User

# 2 x 1500.00 = 3000.00 before tax; invoice lines are tax-inclusive.
TAX_CASES = [
    pytest.param({}, Decimal('3000.00'), id='no tax_rate'),
    pytest.param({'tax_rate': '0'}, Decimal('3000.00'), id='tax_rate 0'),
    pytest.param({'tax_rate': '7'}, Decimal('3210.00'), id='tax_rate 7'),
]

pytestmark = pytest.mark.django_db


@pytest.fixture
def company():
    return Company.objects.create(name='Line Total Resort', billing_entity='BMAsia Limited')


@pytest.fixture
def invoice(company):
    return Invoice.objects.create(company=company, invoice_number='INV-LINE-0001', status='Draft',
                                  issue_date=date(2026, 11, 1), due_date=date(2026, 12, 1),
                                  amount=Decimal('3000'), total_amount=Decimal('3000'))


@pytest.fixture
def api():
    user = User.objects.create_user(username='line-total', email='line-total@example.com',
                                    password='test-only-password', role='Admin', is_active=True)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _row(tax):
    return {'description': 'Music service', 'quantity': '2', 'unit_price': '1500.00', **tax}


def _saved_total(invoice):
    return InvoiceLineItem.objects.get(invoice=invoice).line_total


@pytest.mark.parametrize('tax, expected', TAX_CASES)
def test_line_created_with_a_new_invoice(api, company, tax, expected):
    response = api.post('/api/v1/invoices/', {
        'company': str(company.pk), 'invoice_number': 'INV-LINE-0002', 'issue_date': '2026-11-01',
        'due_date': '2026-12-01', 'amount': '3000.00', 'total_amount': '3000.00', 'line_items': [_row(tax)],
    }, format='json')
    assert response.status_code == 201, response.data
    assert _saved_total(Invoice.objects.get(pk=response.data['id'])) == expected


@pytest.mark.parametrize('tax, expected', TAX_CASES)
def test_line_replaced_by_an_invoice_update(invoice, tax, expected):
    InvoiceLineItem.objects.create(invoice=invoice, description='Old line', quantity=Decimal('1'),
                                   unit_price=Decimal('10'), tax_rate=Decimal('0'))
    out = update_record('invoice', str(invoice.pk), json.dumps({'line_items': [_row(tax)]}))
    assert json.loads(out)['updated'] is True, out
    assert _saved_total(invoice) == expected


@pytest.mark.parametrize('tax, expected', TAX_CASES)
def test_line_created_on_its_own(invoice, tax, expected):
    out = create_record('invoicelineitem', json.dumps({'invoice': str(invoice.pk), **_row(tax)}))
    assert InvoiceLineItem.objects.get(pk=json.loads(out)['id']).line_total == expected


def test_line_saved_from_plain_python_numbers(invoice):
    line = InvoiceLineItem.objects.create(invoice=invoice, description='Music service', quantity=1.5,
                                          unit_price='1000.00', tax_rate=7)
    assert line.line_total == Decimal('1605.00')
    assert _saved_total(invoice) == Decimal('1605.00')

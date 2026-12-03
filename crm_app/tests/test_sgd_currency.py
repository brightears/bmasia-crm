"""Quotes, contracts and invoices in Singapore dollars (SGD).

The fixture is shaped like the Marina Bay Sands renewal that had to be made
outside the CRM last year: 10 Soundtrack zones at SGD 500.00 each,
SGD 5,000.00 a year, issued by BMAsia Limited. All names and data are synthetic.

Each check also runs for USD, THB, EUR and GBP where that currency was already
allowed, so the output for the existing currencies is pinned as it was.
"""

from datetime import date
from decimal import Decimal
from io import BytesIO

import pytest
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from pypdf import PdfReader
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.test import APIClient

from crm_app.currency_format import currency_prefix, format_amount
from crm_app.models import Company, Contact, Contract, Invoice, Quote, QuoteLineItem, User
from crm_app.serializers import ContractSerializer, InvoiceSerializer, QuoteSerializer
from crm_app.services import contract_corrections_v2
from crm_app.services.email_service import EmailService


pytestmark = pytest.mark.django_db

SGD = ('SGD', 'SGD - Singapore Dollar')


def _text(pdf_bytes):
    return " ".join(" ".join(page.extract_text() or "" for page in PdfReader(BytesIO(pdf_bytes)).pages).split())


@pytest.fixture
def operator():
    return User.objects.create_user(
        username="sgd-operator", email="sgd-operator@example.com",
        password="test-only-password", role="Admin", is_active=True,
    )


@pytest.fixture
def client(operator):
    api = APIClient()
    api.force_authenticate(user=operator)
    return api


@pytest.fixture
def company():
    return Company.objects.create(
        name="Harbourfront Resort Fixture", legal_entity_name="Harbourfront Resort Fixture Pte. Ltd.",
        country="Singapore", address_line1="1 Fixture Avenue", city="Singapore",
        billing_entity="BMAsia Limited",
    )


def _quote(company, operator, currency):
    quote = Quote.objects.create(
        quote_number=f"HK-QT-SGD-{currency}", company=company, status="Draft",
        valid_from=date(2026, 12, 3), valid_until=date(2027, 1, 3),
        contract_duration_months=12,
        subtotal=Decimal("5000.00"), total_value=Decimal("5000.00"),
        currency=currency, created_by=operator,
    )
    QuoteLineItem.objects.create(
        quote=quote, product_service="soundtrack", description="Soundtrack Your Brand music zones",
        quantity=Decimal("10"), unit_price=Decimal("500.00"), line_total=Decimal("5000.00"),
    )
    return quote


def _contract(company, currency):
    contract = Contract.objects.create(
        company=company, contract_number=f"HK-CT-SGD-{currency}", contract_type="Annual",
        contract_category="standard", status="Draft", is_active=False,
        start_date=date(2027, 1, 18), end_date=date(2028, 1, 17),
        value=Decimal("5000.00"), total_value=Decimal("5000.00"),
        tax_rate=Decimal("0.00"), currency=currency, billing_frequency="Annually",
        property_name="Harbourfront Resort Fixture",
        customer_contact_name="Alex Example", customer_contact_email="alex@example.com",
        customer_contact_title="Director of Operations",
        customer_signatory_name="Alex Example", customer_signatory_title="Director of Operations",
        bmasia_signatory_name="Sam Signer", bmasia_signatory_title="Director",
        bmasia_contact_name="Taylor Reed", bmasia_contact_email="taylor.reed@example.com",
    )
    for n in range(1, 11):
        contract.service_locations.create(
            location_name=f"Zone {n}", platform="soundtrack", price=Decimal("500.00"),
        )
    return contract


# --- Choices and validation -------------------------------------------------

def test_quote_contract_and_invoice_offer_sgd_and_keep_their_other_currencies():
    assert Contract.CURRENCY_CHOICES == [('USD', 'USD - US Dollar'), ('THB', 'THB - Thai Baht'), SGD]
    assert Invoice.CURRENCY_CHOICES == [('USD', 'USD - US Dollar'), ('THB', 'THB - Thai Baht'), SGD]
    assert Quote.CURRENCY_CHOICES == [
        ('USD', 'USD - US Dollar'), ('THB', 'THB - Thai Baht'),
        ('EUR', 'EUR - Euro'), ('GBP', 'GBP - British Pound'), SGD,
    ]


@pytest.mark.parametrize("model", [Contract, Invoice, Quote])
def test_model_validation_accepts_sgd_and_still_refuses_an_unknown_code(model):
    field = model._meta.get_field('currency')
    field.run_validators('SGD')
    field.validate('SGD', None)
    with pytest.raises(ValidationError):
        field.validate('XYZ', None)


@pytest.mark.parametrize("serializer_class", [ContractSerializer, InvoiceSerializer, QuoteSerializer])
def test_api_validation_accepts_sgd_and_still_refuses_an_unknown_code(serializer_class):
    field = serializer_class().fields['currency']
    assert field.run_validation('SGD') == 'SGD'
    with pytest.raises(DRFValidationError):
        field.run_validation('XYZ')


def _successor_term(currency):
    return {
        'status': 'Active', 'start_date': '2027-01-18', 'end_date': '2028-01-17',
        'value': '5000.00', 'currency': currency, 'signed_date': '2026-12-20',
        'billing_frequency': 'Annual', 'auto_renew': None, 'service_type': None, 'price_per_zone': None,
        'notes': 'Synthetic renewal term.',
        'service_locations': [
            {'location_name': f'Zone {n}', 'platform': 'soundtrack', 'price': '500.00'} for n in range(1, 11)
        ],
    }


@pytest.mark.parametrize("currency", ['USD', 'THB', 'SGD'])
def test_contract_corrections_accept_every_contract_currency(currency):
    term = contract_corrections_v2._new_term(_successor_term(currency), 'new')
    assert term.currency == currency


def test_contract_corrections_still_refuse_a_currency_contracts_do_not_have():
    with pytest.raises(Exception, match='not a contract currency'):
        contract_corrections_v2._new_term(_successor_term('EUR'), 'new')


# --- How amounts are written --------------------------------------------------

@pytest.mark.parametrize("currency, expected", [
    ('USD', '$5,000.00'),
    ('THB', 'THB 5,000.00'),
    ('EUR', 'EUR 5,000.00'),
    ('GBP', 'GBP 5,000.00'),
    ('SGD', 'SGD 5,000.00'),
    ('JPY', 'JPY 5,000.00'),  # an unlisted code is written as a code, never as "$"
])
def test_amount_label_per_currency(currency, expected):
    assert format_amount(currency, Decimal('5000')) == expected


def test_the_older_documents_keep_their_dollar_sign_and_codes():
    assert [currency_prefix(c) for c in ('USD', 'THB', 'EUR', 'GBP', 'SGD')] == ['$', 'THB ', 'EUR ', 'GBP ', 'SGD ']
    assert currency_prefix(None) == '$'
    assert currency_prefix('sgd') == 'SGD '


# --- Quote PDF ----------------------------------------------------------------

@pytest.mark.parametrize("currency", ['USD', 'THB', 'EUR', 'GBP', 'SGD'])
def test_quote_pdf_prints_amounts_in_the_quote_currency(client, company, operator, currency):
    quote = _quote(company, operator, currency)

    response = client.get(f"/api/v1/quotes/{quote.id}/pdf/")

    assert response.status_code == 200, getattr(response, 'data', None)
    text = _text(response.content)
    assert f"{currency} 500.00" in text
    assert f"{currency} 5,000.00" in text
    for other in {'USD', 'THB', 'EUR', 'GBP', 'SGD'} - {currency}:
        assert f"{other} 5,000.00" not in text
    assert "$" not in text


# --- Contract PDF -------------------------------------------------------------

@pytest.mark.parametrize("currency", ['USD', 'THB', 'SGD'])
def test_contract_pdf_prints_amounts_in_the_contract_currency(client, company, currency, settings):
    settings.COMMERCIAL_DOCUMENT_V2_CONTRACT_LIVE = True
    contract = _contract(company, currency)

    response = client.get(f"/api/v1/contracts/{contract.pk}/pdf/")

    assert response.status_code == 200, getattr(response, 'data', None)
    text = _text(response.content)
    assert f"{currency} 5,000.00" in text
    assert f"{currency} 500.00" in text
    for other in {'USD', 'THB', 'SGD'} - {currency}:
        assert f"{other} 5,000.00" not in text
    assert "$" not in text


# --- Invoice PDF --------------------------------------------------------------

@pytest.mark.parametrize("currency", ['USD', 'THB', 'SGD'])
def test_invoice_pdf_prints_amounts_in_the_invoice_currency(client, company, currency):
    invoice = Invoice.objects.create(
        company=company, invoice_number=f"HK-IV-SGD-{currency}", status="Draft",
        issue_date=date(2027, 1, 18), due_date=date(2027, 2, 17),
        amount=Decimal("5000.00"), total_amount=Decimal("5000.00"), currency=currency,
    )

    response = client.get(f"/api/v1/invoices/{invoice.id}/pdf/")

    assert response.status_code == 200, getattr(response, 'data', None)
    text = _text(response.content)
    assert f"{currency} 5,000.00" in text
    assert "$" not in text


# --- Quote email --------------------------------------------------------------

@pytest.fixture
def mail_without_pdf(monkeypatch, settings):
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    from crm_app import views
    monkeypatch.setattr(
        views.QuoteViewSet, 'pdf',
        lambda self, request, pk=None: HttpResponse(b'%PDF-1.4 synthetic', content_type='application/pdf'),
    )


@pytest.mark.parametrize("currency", ['USD', 'THB', 'EUR', 'GBP', 'SGD'])
def test_quote_email_states_the_total_in_the_quote_currency(
    company, operator, currency, mail_without_pdf, mailoutbox,
):
    quote = _quote(company, operator, currency)
    contact = Contact.objects.create(company=company, name='Pat Example', email='pat@lagoon.test')
    quote.contact = contact
    quote.save(update_fields=['contact'])

    ok, _ = EmailService().send_quote_email(quote.pk, recipients=['pat@lagoon.test'])

    assert ok
    body = mailoutbox[-1].body
    assert f"Total Amount: {currency} 5,000.00" in body
    assert "$" not in body

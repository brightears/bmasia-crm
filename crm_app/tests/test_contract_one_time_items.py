"""A one-time charge on a contract is carried as a contract line item.

INC-20261216-f477df: two contract creates were refused on 16 Dec 2026 with
"Contract total does not reconcile with service-location pricing". Each had
Soundtrack zones plus one-time Soundtrack Players in contract.value, but the
players existed only in the free-text note: no line item, and
show_zone_pricing_detail left at its default (True). The pricing check then
compares the value with the zone prices alone and refuses, as designed.

A contract that went through on 14 Dec had the same amounts but was created
with show_zone_pricing_detail=False and the player in custom_service_items, so
the check did not apply. The check itself has not changed since July 2026.

The supported shape is contract line_items: one line for the subscription and
one per one-time item. The contract value is summed from the lines, the zone
rows keep their own prices, and the PDF prints each line and the total. These
tests pin both halves: the bare shape is still refused (the check for real
mismatches stays), and the line-item shape saves and prints correctly.

Amounts follow the two refused requests; names are made up.
"""
import base64
import json
from datetime import date
from decimal import Decimal
from io import BytesIO

import pytest
from pypdf import PdfReader
from rest_framework import serializers

from crm_app.mcp import create_record, generate_contract_pdf
from crm_app.models import Company, Contract, User


@pytest.fixture
def company(db):
    User.objects.create_user(
        username='one-time-reviewer', email='one-time@example.com',
        password='test-only-password', role='Admin', is_active=True,
    )
    return Company.objects.create(
        name='Example Island Resort', legal_entity_name='Example Island Holdings Pvt Ltd',
        city='Male', country='Maldives', billing_entity='BMAsia Limited',
    )


def _payload(company, **overrides):
    data = {
        'company': str(company.pk),
        'contract_type': 'Custom',
        'status': 'Draft',
        'currency': 'USD',
        'tax_rate': 0,
        'tax_amount': 0,
        'billing_frequency': 'One-time',
        'auto_renew': False,
        'lifecycle_type': 'new',
        'property_name': 'Example Island Resort',
        'start_date': '2026-12-25',
        'end_date': '2027-12-24',
        'value': 510.0,
        'total_value': 510.0,
        'price_per_zone': 260.0,
        'renewal_period_months': 12,
        'service_locations': [{
            'location_name': 'Example Island - Beach Restaurant',
            'platform': 'soundtrack',
            'price': 260.0,
            'sort_order': 1,
        }],
    }
    data.update(overrides)
    return data


def _pdf_text(contract):
    result = json.loads(generate_contract_pdf(str(contract.pk)))
    assert 'content_b64' in result, result
    reader = PdfReader(BytesIO(base64.b64decode(result['content_b64'])))
    return ' '.join(' '.join((page.extract_text() or '').split()) for page in reader.pages)


@pytest.mark.django_db
def test_one_time_player_only_in_value_is_still_refused(company):
    before = Contract.objects.count()

    with pytest.raises(serializers.ValidationError) as refused:
        create_record('contract', json.dumps(_payload(company)))

    message = str(refused.value.detail['service_locations'])
    assert 'does not reconcile with service-location pricing' in message
    assert '1 zone(s) total USD 260.00' in message
    assert 'contract.value is USD 510.00' in message
    assert 'A one-time charge (e.g. a player) belongs in line_items' in message
    assert Contract.objects.count() == before


@pytest.mark.django_db
def test_one_time_player_as_line_item_saves_and_prints(company):
    data = _payload(company, line_items=[
        {
            'product_service': 'Soundtrack subscription - 1 zone, 12 months',
            'description': '25 Dec 2026 to 24 Dec 2027',
            'quantity': 1,
            'unit_price': 260.0,
        },
        {
            'product_service': 'Soundtrack Player (one-time hardware)',
            'description': 'One-time charge, not part of the subscription fee.',
            'quantity': 1,
            'unit_price': 250.0,
        },
    ])

    result = json.loads(create_record('contract', json.dumps(data)))

    contract = Contract.objects.get(pk=result['id'])
    assert contract.value == Decimal('510.00')
    assert contract.total_value == Decimal('510.00')
    assert contract.line_items.count() == 2
    assert contract.service_locations.get().price == Decimal('260.00')

    text = _pdf_text(contract)
    assert 'USD 260.00' in text  # zone row and subscription line
    assert 'Soundtrack Player (one-time hardware) @ USD 250.00 = USD 250.00' in text
    assert 'Subtotal: USD 510.00' in text


@pytest.mark.django_db
def test_prorated_zones_plus_two_players_as_line_items_save(company):
    data = _payload(
        company,
        start_date='2026-11-25', end_date='2027-06-24',
        value=803.33, total_value=803.33, price_per_zone=151.67,
        service_locations=[
            {'location_name': 'Guest Gym', 'platform': 'soundtrack', 'sort_order': 1},
            {'location_name': 'Crab Bar', 'platform': 'soundtrack', 'sort_order': 2},
        ],
        line_items=[
            {
                'product_service': 'Soundtrack subscription - 2 zones, prorated 7 months',
                'quantity': 1,
                'unit_price': 303.33,
            },
            {
                'product_service': 'Soundtrack Player (one-time hardware)',
                'quantity': 2,
                'unit_price': 250.0,
            },
        ],
    )
    data.pop('renewal_period_months')

    result = json.loads(create_record('contract', json.dumps(data)))

    contract = Contract.objects.get(pk=result['id'])
    assert contract.value == Decimal('803.33')
    assert contract.total_value == Decimal('803.33')

    text = _pdf_text(contract)
    assert '2× Soundtrack Player (one-time hardware) @ USD 250.00 = USD 500.00' in text
    assert 'Subtotal: USD 803.33' in text

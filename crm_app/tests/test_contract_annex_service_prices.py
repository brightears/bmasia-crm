"""Annex 1 price lists print the contract's own per-zone price.

Centara Thailand template 18 hard-coded "Cost/Zone/Year: THB 14,000.00" for
Soundtrack in Annex 1, while clause 2.7 of TH-CT26952 charged THB 12,000.00 per
zone, so the same PDF showed two prices (Theo defect sd-68b370ab31211634).
Migration 0108 turns the two Annex prices into {{soundtrack_price_per_zone|...}}
and {{beatbreeze_price_per_zone|...}}. All fixtures are synthetic; the annex
excerpt keeps template 18's own layout.
"""
from datetime import date
from decimal import Decimal
from importlib import import_module
from io import BytesIO
from types import SimpleNamespace

import pytest
from pypdf import PdfReader

from crm_app.models import Company, Contract, ContractTemplate
from crm_app.views import ContractViewSet

migration = import_module('crm_app.migrations.0108_annex_prices_from_contract')

# Template 18's clause 2.7 and Annex 1, as stored (2026-03-06 version 1.0).
ANNEX_18 = (
    '2.7. Location(s) for Provision of Services &amp; Cost/Year<br/><br/>{{zones_table}}<br/><br/>'
    'Total Cost/Year: {{value}} + 7% VAT<br/><br/>'
    '<b>ANNEX 1: SERVICES &amp; FEES</b><br/><br/><b>Option 1: Soundtrack Your Brand</b><br/><br/>'
    'Item 1a — Basic Access to SYB Platform (self-managed):<br/>• 600 Music Channels<br/>'
    '• 100 Million Tracks<br/>• Dashboard to control all venues &amp; schedule music<br/>'
    'Cost/Zone/Year: THB 14,000.00 + 7% VAT<br/><br/>'
    'Item 1b — Technical Music Content Support (included):<br/>• Unlimited bespoke music playlist design<br/><br/>'
    '<b>Option 2: Licence Inclusive Music</b><br/><br/>'
    'i. Account Management &amp; Administration — THB 1,200.00/zone/year<br/>'
    'ii. Music Content Curation &amp; Production — THB 1,200.00/zone/year<br/>'
    'iii. Music Player Software &amp; Tech/Music Content Support — THB 4,800.00/zone/year<br/>'
    'iv. Provision of all rights inclusive music content — THB 4,800.00/zone/year<br/>'
    'v. Unlimited Special Event Playlists/Property/Annum — No Charge<br/>'
    'vi. Remote Online Installation — No Charge<br/>'
    'Total Cost/Zone/Year: THB 12,000.00 + 7% VAT<br/><br/>'
    '<b>Option 3: Additional Services (Where Requested)</b><br/><br/>'
    '5.2. Out-of-Scope Services Fee — THB 3,200.00/day<br/><br/>'
    'All fees exclude 7% VAT. The fees will remain unchanged for the duration of the agreement.<br/><br/>'
    '{{signature_blocks}}'
)


# --- migration ---------------------------------------------------------------

def test_migration_turns_both_annex_prices_into_tokens_and_nothing_else():
    migrated = migration.price_tokens(ANNEX_18)
    assert 'Cost/Zone/Year: {{soundtrack_price_per_zone|THB 14,000.00}} + 7% VAT' in migrated
    assert 'Total Cost/Zone/Year: {{beatbreeze_price_per_zone|THB 12,000.00}} + 7% VAT' in migrated
    # Only those two figures changed.
    assert migrated.replace('{{soundtrack_price_per_zone|THB 14,000.00}}', 'THB 14,000.00').replace(
        '{{beatbreeze_price_per_zone|THB 12,000.00}}', 'THB 12,000.00') == ANNEX_18
    # The breakdown lines, the out-of-scope fee and clause 2.7 stay literal.
    for literal in ('THB 1,200.00/zone/year', 'THB 4,800.00/zone/year', 'THB 3,200.00/day',
                    'Total Cost/Year: {{value}} + 7% VAT'):
        assert literal in migrated


def test_migration_is_idempotent_and_reversible():
    migrated = migration.price_tokens(ANNEX_18)
    assert migration.price_tokens(migrated) == migrated
    assert migration.fixed_prices(migrated) == ANNEX_18


@pytest.mark.parametrize('content', [
    # Ascott/Minor/Hilton style fees outside a price-list option are not touched.
    'Out-of-Scope Services Fee: THB 3,350.00/day<br/>re-activation fee of US$100.00.',
    # A Cost/Zone/Year line under some other heading is not touched.
    '<b>Option 3: Additional Services</b><br/>Cost/Zone/Year: THB 14,000.00',
    '',
])
def test_migration_leaves_other_templates_alone(content):
    assert migration.price_tokens(content) == content


def test_option_one_pattern_cannot_reach_into_option_two():
    # An Option 1 without its own Cost/Zone/Year line must not take Option 2's.
    content = ('<b>Option 1: Soundtrack Your Brand</b><br/>Basic access<br/>'
               '<b>Option 2: Licence Inclusive Music</b><br/>Cost/Zone/Year: THB 12,000.00')
    assert '{{soundtrack_price_per_zone' not in migration.price_tokens(content)


@pytest.mark.django_db
def test_migration_updates_stored_templates():
    from django.apps import apps as django_apps
    centara = ContractTemplate.objects.create(name='Centara Example', content=ANNEX_18)
    other = ContractTemplate.objects.create(name='Other Example', content='Fee: THB 3,350.00/day')
    before = centara.updated_at
    migration.forwards(django_apps, None)
    centara.refresh_from_db()
    other.refresh_from_db()
    assert '{{soundtrack_price_per_zone|THB 14,000.00}}' in centara.content
    assert centara.updated_at >= before
    assert other.content == 'Fee: THB 3,350.00/day'
    migration.backwards(django_apps, None)
    centara.refresh_from_db()
    assert centara.content == ANNEX_18


# --- price resolution --------------------------------------------------------

def _location(platform, price=None, name='Lobby'):
    return SimpleNamespace(platform=platform, price=None if price is None else Decimal(price),
                           location_name=name, custom_service_name='', sort_order=0)


class _Rows(list):
    def all(self):
        return self

    def exists(self):
        return bool(self)


def _fake_contract(rows, price_per_zone='12000.00', currency='THB'):
    return SimpleNamespace(
        service_locations=_Rows(rows), currency=currency,
        price_per_zone=None if price_per_zone is None else Decimal(price_per_zone),
    )


@pytest.mark.parametrize('rows, price_per_zone, expected_soundtrack, expected_beatbreeze', [
    # TH-CT26952: two Soundtrack zones at 12,000 (rows without their own price).
    ([_location('soundtrack'), _location('soundtrack')], '12000.00', 'THB 12,000.00', None),
    # A row's own price wins over the contract's price_per_zone.
    ([_location('soundtrack', '11000.00')], '12000.00', 'THB 11,000.00', None),
    # Different prices for the same service are all printed.
    ([_location('soundtrack', '12000.00'), _location('soundtrack', '10000.00')], None,
     'THB 10,000.00 / THB 12,000.00', None),
    # A zero-price zone next to a charged one does not add "THB 0.00".
    ([_location('soundtrack', '12000.00'), _location('soundtrack', '0')], None, 'THB 12,000.00', None),
    ([_location('soundtrack', '0')], None, 'Included', None),
    # Beat Breeze only.
    ([_location('beatbreeze')], '9000.00', None, 'THB 9,000.00'),
    # No known price: the template's own text is used.
    ([_location('soundtrack')], None, None, None),
])
def test_service_price_per_zone(rows, price_per_zone, expected_soundtrack, expected_beatbreeze):
    view = ContractViewSet()
    contract = _fake_contract(rows, price_per_zone)
    assert view._service_price_per_zone(contract, 'soundtrack') == expected_soundtrack
    assert view._service_price_per_zone(contract, 'beatbreeze') == expected_beatbreeze


def test_legacy_zones_use_the_contract_price_per_zone():
    view = ContractViewSet()
    contract = _fake_contract([], '13000.00')
    zones = _Rows([SimpleNamespace(platform='soundtrack', name='Lobby')])
    contract.get_active_zones = lambda: zones
    assert view._service_price_per_zone(contract, 'soundtrack') == 'THB 13,000.00'
    assert view._service_price_per_zone(contract, 'beatbreeze') is None


def test_tokens_fill_with_and_without_fallback_text():
    view = ContractViewSet()
    contract = _fake_contract([_location('soundtrack')], '12000.00')
    content = ('A {{soundtrack_price_per_zone|THB 14,000.00}} B {{beatbreeze_price_per_zone|THB 12,000.00}} '
               'C {{ soundtrack_price_per_zone }} D {{beatbreeze_price_per_zone}}.')
    assert view._fill_service_price_tokens(content, contract) == (
        'A THB 12,000.00 B THB 12,000.00 C THB 12,000.00 D .'
    )


# --- rendered PDF ------------------------------------------------------------

def _agreement(platform, price_per_zone):
    company = Company.objects.create(
        name='Example Resort Pattaya', legal_entity_name='Example Plaza Co., Ltd.', country='Thailand',
        city='Pattaya', address_line1='1 Example Road', billing_entity='BMAsia (Thailand) Co., Ltd.',
    )
    agreement = Contract.objects.create(
        company=company, contract_number='TH-CT-ANNEX-TEST', contract_type='Annual',
        contract_category='standard', status='Draft',
        start_date=date(2027, 1, 1), end_date=date(2027, 12, 31),
        value=Decimal(price_per_zone) * 2, total_value=Decimal(price_per_zone) * 2,
        tax_rate=Decimal('7.00'), currency='THB', billing_frequency='Annual',
        price_per_zone=Decimal(price_per_zone), show_zone_pricing_detail=True,
        property_name='Example Resort Pattaya',
        customer_contact_name='Example Contact', customer_contact_email='contact@example.com',
        customer_signatory_name='Example Signer', customer_signatory_title='General Manager',
        bmasia_signatory_name='Example Supplier Signer', bmasia_signatory_title='Director',
        preamble_template=ContractTemplate.objects.create(
            name='Centara Example', template_type='preamble', pdf_format='standard',
            content=migration.price_tokens(ANNEX_18),
        ),
    )
    agreement.service_locations.create(location_name='Lobby', platform=platform, sort_order=0)
    agreement.service_locations.create(location_name='Pool Bar', platform=platform, sort_order=1)
    return agreement


def _render(agreement):
    view = ContractViewSet()
    view.get_object = lambda: agreement
    view.request = SimpleNamespace(user=SimpleNamespace(is_authenticated=False), _bmasia_suppress_pdf_activity=True)
    response = view.pdf(view.request, pk=agreement.pk)
    assert response.status_code == 200, getattr(response, 'data', None)
    reader = PdfReader(BytesIO(response.content))
    return ' '.join(' '.join(page.extract_text() for page in reader.pages).split())


@pytest.mark.django_db
def test_soundtrack_contract_prints_its_own_price_in_annex_1():
    text = _render(_agreement('soundtrack', '12000.00'))
    # Clause 2.7 and Annex 1 agree; the old 14,000 is gone.
    assert 'THB 12,000.00' in text
    assert 'Cost/Zone/Year: THB 12,000.00 + 7% VAT Item 1b' in text
    assert '14,000' not in text
    assert '{{' not in text and 'price_per_zone' not in text
    # Option 2, not taken, keeps its list price.
    assert 'Total Cost/Zone/Year: THB 12,000.00 + 7% VAT' in text


@pytest.mark.django_db
def test_beat_breeze_contract_prints_its_own_price_and_soundtrack_keeps_the_list_price():
    text = _render(_agreement('beatbreeze', '10000.00'))
    assert 'Total Cost/Zone/Year: THB 10,000.00 + 7% VAT' in text
    assert 'Cost/Zone/Year: THB 14,000.00 + 7% VAT' in text


@pytest.mark.django_db
def test_analysis_substitution_resolves_the_tokens():
    agreement = _agreement('soundtrack', '12000.00')
    rendered = ContractViewSet()._substitute_template_variables(
        agreement.preamble_template.content, agreement, escape_for_paragraph=False,
    )
    assert 'price_per_zone' not in rendered
    assert 'Cost/Zone/Year: THB 12,000.00' in rendered

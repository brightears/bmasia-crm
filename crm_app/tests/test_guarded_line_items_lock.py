"""Line items read with query_data_collections must satisfy the update lock as returned.

A Draft quote's price change (line_items, totals and wording in one guarded
update) was refused with "Expected values no longer match" although the caller
sent the line exactly as the query tool returned it. The rows here come from the
real query tool, not from a hand-written copy of its shape. Invented data only.
"""
from datetime import date
from decimal import Decimal
import json

import pytest

from crm_app.mcp import _COLLECTION_MAP, _get_serializer_class, get_commercial_document_context, update_record
from crm_app.mcp_query_help import published_collections, published_fields
from crm_app.models import (
    Company, Contract, ContractLineItem, ContractServiceLocation, Invoice, InvoiceLineItem, Quote, QuoteLineItem,
)
from crm_app.tests.test_mcp_query_tool import run_query

pytestmark = pytest.mark.django_db

MISMATCH = 'Expected values no longer match; nothing was saved.'
LINE = {'product_service': 'Soundtrack Your Brand', 'description': 'Music for one zone',
        'quantity': '1.00', 'unit_price': '260.00'}


def _quote(*lines):
    company = Company.objects.create(name='Line lock hotel', billing_entity='BMAsia Limited')
    quote = Quote.objects.create(
        company=company, quote_number='HK-QT269901', status='Draft', currency='USD',
        valid_from=date(2026, 12, 1), valid_until=date(2026, 12, 31), terms_conditions='Two years at USD 190.',
    )
    for line in lines or ({'unit_price': Decimal('190.00')},):
        QuoteLineItem.objects.create(quote=quote, **{
            'product_service': 'Soundtrack Your Brand', 'description': 'Music for one zone',
            'quantity': Decimal('1'), **line})
    quote.refresh_from_db()
    return quote


def _read(collection, pk):
    return run_query(collection, [{'$match': {'id': str(pk)}}])[0]


def _read_lines(quote):
    return run_query('quotelineitem', [{'$match': {'quote': str(quote.pk)}}])


def _price_change(quote, expected_lines, patch_lines=(LINE,)):
    observed = _read('quote', quote.pk)
    patch = {'line_items': list(patch_lines), 'subtotal': '260.00', 'tax_amount': '0.00',
             'total_value': '260.00', 'terms_conditions': 'Two years at USD 260.'}
    expected = {key: observed[key] for key in patch if key != 'line_items'}
    expected['line_items'] = expected_lines
    return json.loads(update_record(
        'quote', str(quote.pk), json.dumps(patch),
        expected_version=observed['updated_at'], expected_values=json.dumps(expected),
    ))


def test_draft_quote_price_change_saves_with_the_lines_as_the_query_tool_returned_them():
    quote = _quote()

    result = _price_change(quote, _read_lines(quote))

    assert result.get('updated') is True, result
    quote.refresh_from_db()
    assert quote.total_value == Decimal('260.00')
    assert quote.terms_conditions == 'Two years at USD 260.'
    assert [line.unit_price for line in quote.line_items.all()] == [Decimal('260.00')]


def test_draft_quote_price_change_saves_with_the_lines_from_the_document_context():
    quote = _quote()
    record = json.loads(get_commercial_document_context('quote', str(quote.pk)))['record']

    assert _price_change(quote, record['line_items']).get('updated') is True


def test_the_query_tool_shows_a_list_value_so_a_rewrite_can_keep_it():
    # Rewriting line_items recreates the rows: a list value the caller cannot see would be lost.
    quote = _quote({'unit_price': Decimal('0'), 'unit_value': Decimal('120.00')})

    lines = _read_lines(quote)

    assert lines[0]['unit_value'] == 120.0
    assert _price_change(quote, lines, [{**LINE, 'unit_value': '120.00'}]).get('updated') is True
    assert quote.line_items.get().unit_value == Decimal('120.00')


@pytest.mark.parametrize('tamper', [
    {'unit_price': 200.0}, {'unit_value': 120.0}, {'quote_id': '00000000-0000-4000-8000-000000000000'},
    {'quote_id': None}, {'unknown_id': None},
    {'quote': '00000000-0000-4000-8000-000000000000'}, {'updated_at': '2020-01-01T00:00:00Z'},
    'unit_value', 'unit_price', 'description', 'row',
])
def test_the_line_lock_still_catches_real_differences(tamper):
    quote = _quote()
    lines = _read_lines(quote)
    if tamper == 'row':
        lines.pop()
    elif isinstance(tamper, str):
        del lines[0][tamper]
    else:
        lines[0].update(tamper)

    assert _price_change(quote, lines)['error'] == MISMATCH
    quote.refresh_from_db()
    assert quote.total_value == Decimal('190.00')
    assert quote.line_items.get().unit_price == Decimal('190.00')


def _contract_with_line():
    company = Company.objects.create(name='Line lock resort', billing_entity='BMAsia Limited')
    contract = Contract.objects.create(
        company=company, contract_number='DRAFT-LINE-LOCK', status='Draft', start_date=date(2026, 12, 1),
        end_date=date(2027, 11, 30), value=Decimal('190.00'), total_value=Decimal('190.00'))
    ContractLineItem.objects.create(contract=contract, product_service='Soundtrack Your Brand',
                                    description='Music', quantity=1, unit_price=Decimal('190.00'))
    return contract


def _invoice_with_line():
    company = Company.objects.create(name='Line lock spa', billing_entity='BMAsia Limited')
    invoice = Invoice.objects.create(
        company=company, invoice_number='INV-LINE-LOCK', status='Draft', issue_date=date(2026, 12, 1),
        due_date=date(2026, 12, 31), amount=Decimal('190.00'), total_amount=Decimal('190.00'))
    InvoiceLineItem.objects.create(invoice=invoice, product_service='Soundtrack Your Brand',
                                   description='Music', quantity=1, unit_price=Decimal('190.00'),
                                   tax_rate=Decimal('0'))
    return invoice


@pytest.mark.parametrize('collection, line_collection, build', [
    ('contract', 'contractlineitem', _contract_with_line),
    ('invoice', 'invoicelineitem', _invoice_with_line),
])
def test_contract_and_invoice_lines_lock_as_the_query_tool_returned_them(collection, line_collection, build):
    record = build()
    lines = run_query(line_collection, [{'$match': {collection: str(record.pk)}}])
    patch = {'line_items': [{**LINE, 'description': 'Music, two zones', 'tax_rate': '0.00'}]}

    result = json.loads(update_record(
        collection, str(record.pk), json.dumps(patch),
        expected_version=_read(collection, record.pk)['updated_at'],
        expected_values=json.dumps({'line_items': lines}),
    ))

    assert result.get('updated') is True, result
    assert record.line_items.get().description == 'Music, two zones'


@pytest.mark.parametrize('tamper, saved', [
    ({}, True), ({'price': 180.0}, False), ({'contract_id': None}, False), ({'unknown': None}, False),
])
def test_service_locations_lock_as_the_query_tool_returned_them(tamper, saved):
    contract = _contract_with_line()
    location = ContractServiceLocation.objects.create(
        contract=contract, location_name='Lobby', platform='soundtrack', sort_order=0, price=Decimal('190.00'))
    rows = run_query('contractservicelocation', [{'$match': {'contract': str(contract.pk)}}])
    assert {'contract_id', 'created_at', 'updated_at'} <= set(rows[0])
    rows[0].update(tamper)
    patch = {'service_locations': [{'id': str(location.pk), 'location_name': 'Main lobby',
                                    'platform': 'soundtrack', 'sort_order': 0, 'price': '190.00'}]}

    result = json.loads(update_record(
        'contract', str(contract.pk), json.dumps(patch),
        expected_version=_read('contract', contract.pk)['updated_at'],
        expected_values=json.dumps({'service_locations': rows}),
    ))

    assert result.get('updated') is saved, result
    assert saved or result['error'] == MISMATCH
    location.refresh_from_db()
    assert location.location_name == ('Main lobby' if saved else 'Lobby')


@pytest.mark.parametrize('collection', ['quotelineitem', 'contractlineitem', 'invoicelineitem',
                                        'servicelocation'])
def test_every_writable_line_field_is_published(collection):
    # The lock needs every writable field, so the query tool must return every one of them.
    fields = _get_serializer_class(_COLLECTION_MAP[collection][1])().fields
    writable = {name for name, field in fields.items() if not field.read_only and not field.write_only}

    published = {'servicelocation': 'contractservicelocation'}.get(collection, collection)
    assert writable <= set(published_fields(published_collections()[published]))

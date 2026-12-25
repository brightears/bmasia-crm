"""apply_contract_corrections v2 ``change_terms``: value, zone rows and per-zone price together.

All data is synthetic.
"""
import json
from datetime import date
from decimal import Decimal
from io import BytesIO

import pytest
from django.core import mail
from django.core.management.base import CommandError
from pypdf import PdfReader

from crm_app.models import (
    AuditLog, Contract, ContractDocument, ContractLineItem, ContractServiceLocation, DocumentAttachment, EmailLog,
    Invoice, User,
)
from crm_app.services.contract_player_boxes import (
    BEAT_BREEZE_YEARLY_EXCLUDES_PLAYERS, BEAT_BREEZE_YEARLY_VARIANTS,
)
from crm_app.services.contract_service_locations import row_tuple, rows_digest, service_location_pricing_mismatch
from crm_app.tests.test_apply_contract_corrections_v2 import (
    _audits, _company, _contract, _execute, _expected, _file, _run, _zone_link,
)
from crm_app.views import ContractViewSet

ISSUED = {'customer_copy': 'shows_new_terms', 'reason': 'Signed copy already states the new price'}
OUTDATED = {'customer_copy': 'shows_old_terms', 'reason': 'Zone removed in December, client told by phone'}


def _rows(c):
    return list(ContractServiceLocation.objects.filter(contract=c).order_by('sort_order', 'pk'))


def _subject(status='Draft', rows=3, price='100.00', per_zone='100.00', value='300.00', tax='7.00', **extra):
    """A priced contract. A DRAFT- number: nobody outside has a document for it."""
    value, tax = Decimal(value), Decimal(tax)
    amount = (value * tax / 100).quantize(Decimal('0.01'))
    extra.setdefault('contract_number', None)
    number = extra.pop('contract_number')
    c = _contract(_company(), status=status, value=value, tax_rate=tax, tax_amount=amount, total_value=value + amount,
                  price_per_zone=Decimal(per_zone) if per_zone else None, **extra)
    Contract.objects.filter(pk=c.pk).update(contract_number=number or f'DRAFT-{str(c.pk)[:8]}')
    for n in range(rows):
        ContractServiceLocation.objects.create(
            contract=c, location_name=f'Area {n}', platform='custom', custom_service_name='Beat Breeze',
            price=Decimal(price) if price else None, sort_order=n)
    c.refresh_from_db()
    return c


def _terms(c):
    rows = _rows(c)
    return {'value': str(c.value), 'currency': c.currency,
            'price_per_zone': str(c.price_per_zone) if c.price_per_zone is not None else None,
            'service_type': c.service_type or '',
            'service_locations': {'count': len(rows), 'digest': rows_digest([row_tuple(r) for r in rows])}}


def _entry(c, value, per_zone, rows, **extra):
    new = {'value': value, 'price_per_zone': per_zone, 'service_locations': rows}
    if 'service_type' in extra:
        new['service_type'] = extra.pop('service_type')
    return {'op': 'change_terms', 'class': 'V', 'group': extra.pop('group', 'V:1'), 'contract_id': str(c.pk),
            'expected': _expected(c), 'expected_terms': _terms(c), 'new_terms': new,
            'evidence': 'Fixture sheet / Tab / row 9', **extra}


def _all(c, **change):
    return [{'id': str(r.pk), **change} for r in _rows(c)]


def _pdf_text(c):
    from rest_framework.test import APIRequestFactory, force_authenticate
    user = User.objects.filter(username='pdf-fixture').first() or User.objects.create_user(
        username='pdf-fixture', password='x', role='Admin')
    request = APIRequestFactory().get('/')
    force_authenticate(request, user=user)
    response = ContractViewSet.as_view({'get': 'pdf'})(request, pk=str(c.pk))
    if response.status_code != 200:
        return response.status_code, ''
    body = response.content if hasattr(response, 'content') else b''.join(response.streaming_content)
    text = ' '.join(page.extract_text() for page in PdfReader(BytesIO(body)).pages)
    return 200, ' '.join(text.split())


def _state(c):
    c.refresh_from_db()
    fields = {f.attname: getattr(c, f.attname) for f in Contract._meta.concrete_fields if f.name != 'updated_at'}
    rows = [{f.attname: getattr(r, f.attname) for f in r._meta.concrete_fields if f.name != 'updated_at'}
            for r in _rows(c)]
    return fields, rows


# --- the combined change -----------------------------------------------------------------

@pytest.mark.parametrize('new_layout', [False, True])
def test_value_rows_and_per_zone_price_change_together_and_the_pdf_agrees(tmp_path, settings, new_layout):
    settings.COMMERCIAL_DOCUMENT_V2_CONTRACT_LIVE = new_layout
    c = _subject(per_zone='90.00')  # rows 3 x 100, value 300, but an old per-zone price
    old_text = _pdf_text(c)[1]
    assert '90.00' in old_text and '321.00' in old_text  # what the PDF says before
    entry = _entry(c, '360.00', '120.00', _all(c, price='120.00', platform='beatbreeze'))
    path = _file(tmp_path, [entry])

    before = _state(c)
    out = _run('--file', path)
    assert '[WOULD-APPLY] V change_terms' in out
    assert ('value USD 300.00 -> 360.00; price per zone 90.00 -> 120.00; '
            'zones 3 (Beat Breeze 3) -> 3 (beatbreeze 3); zone row prices changed; '
            'rows: 3 changed, 0 added, 0 removed; tax 25.20, total 385.20') in out
    assert _state(c) == before and not _audits().exists()

    out, journal = _execute(tmp_path, path)
    assert '[APPLIED]' in out
    c.refresh_from_db()
    assert (c.value, c.tax_amount, c.total_value, c.price_per_zone) == (
        Decimal('360.00'), Decimal('25.20'), Decimal('385.20'), Decimal('120.00'))
    assert [(r.platform, r.custom_service_name, r.price) for r in _rows(c)] == [('beatbreeze', '', Decimal('120.00'))] * 3
    assert service_location_pricing_mismatch(c) is None
    status, text = _pdf_text(c)
    assert status == 200 and '120.00' in text and '385.20' in text
    assert '100.00' not in text and '90.00' not in text and '300.00' not in text
    assert _audits(c.pk).count() == 1 and not mail.outbox

    assert '[ALREADY-APPLIED]' in _run('--file', path)
    assert 'WOULD-REVERT' in _run('--revert', journal)
    assert '[REVERTED]' in _run('--revert', journal, '--execute')
    assert _state(c) == before
    assert '[ALREADY-REVERTED]' in _run('--revert', journal, '--execute')


def test_rows_added_and_removed_and_brought_back_with_their_ids(tmp_path):
    c = _subject()
    rows = _rows(c)
    entry = _entry(c, '300.00', '100.00',
                   [{'id': str(rows[0].pk)}, {'id': str(rows[2].pk), 'location_name': 'Renamed'},
                    {'location_name': 'Pool', 'platform': 'soundtrack', 'price': None}],
                   remove_location_ids=[str(rows[1].pk)])
    path = _file(tmp_path, [entry])
    before = _state(c)
    out, journal = _execute(tmp_path, path)
    assert 'rows: 1 changed, 1 added, 1 removed' in out
    now = _rows(c)
    assert [(r.location_name, r.sort_order) for r in now] == [('Area 0', 0), ('Renamed', 2), ('Pool', 3)]
    assert '[ALREADY-APPLIED]' in _run('--file', path)
    _run('--revert', journal, '--execute')
    assert _state(c) == before


def test_first_rows_for_a_contract_whose_value_is_not_zones_times_price(tmp_path):
    """The lines the products tool refuses: no rows yet and a value the PDF guard would block."""
    c = _subject(rows=0, per_zone='99.00', value='260.00')
    row = {'location_name': 'Lobby', 'platform': 'beatbreeze', 'price': None}
    assert '[SKIPPED:service_location_pricing_mismatch]' in _run(
        '--file', _file(tmp_path, [_entry(c, '260.00', '99.00', [row])]))
    out, _ = _execute(tmp_path, _file(tmp_path, [_entry(c, '260.00', '260.00', [row])], 'ok.json'))
    assert '[APPLIED]' in out and service_location_pricing_mismatch(Contract.objects.get(pk=c.pk)) is None


def test_uneven_total_needs_row_prices_and_no_per_zone_price(tmp_path):
    c = _subject(rows=0, per_zone='33.00', value='100.00', tax='0')
    rows = [{'location_name': n, 'platform': 'beatbreeze', 'price': p}
            for n, p in (('A', '33.33'), ('B', '33.33'), ('C', '33.34'))]
    out = _run('--file', _file(tmp_path, [_entry(c, '100.00', '33.33', rows)]))
    assert '[SKIPPED:price_per_zone_contradicts_rows]' in out
    out, _ = _execute(tmp_path, _file(tmp_path, [_entry(c, '100.00', None, rows)], 'ok.json'))
    assert '[APPLIED]' in out


# --- refusals ----------------------------------------------------------------------------

@pytest.mark.parametrize('value, per_zone, price, reason', [
    ('360.00', '100.00', '100.00', 'service_location_pricing_mismatch'),
    ('360.00', '100.00', '120.00', 'price_per_zone_contradicts_rows'),
    ('300.00', '120.00', '100.00', 'price_per_zone_contradicts_rows'),
])
def test_figures_that_do_not_agree_are_refused(tmp_path, value, per_zone, price, reason):
    c = _subject()
    before = _state(c)
    out, _ = _execute(tmp_path, _file(tmp_path, [_entry(c, value, per_zone, _all(c, price=price))]))
    assert f'[SKIPPED:{reason}]' in out and _state(c) == before


def test_some_zones_priced_and_others_not_is_refused(tmp_path):
    c = _subject()
    rows = _all(c, price=None)
    rows[0]['price'] = '300.00'
    assert '[SKIPPED:zone_price_missing]' in _run('--file', _file(tmp_path, [_entry(c, '300.00', None, rows)]))


@pytest.mark.parametrize('change, reason', [
    (lambda c: Contract.objects.filter(pk=c.pk).update(value=301), 'value_changed'),
    (lambda c: Contract.objects.filter(pk=c.pk).update(currency='THB'), 'currency_differs'),
    (lambda c: Contract.objects.filter(pk=c.pk).update(price_per_zone=99), 'price_per_zone_changed'),
    (lambda c: Contract.objects.filter(pk=c.pk).update(status='Cancelled'), 'status_changed'),
    (lambda c: ContractServiceLocation.objects.filter(contract=c).update(price=99), 'service_locations_changed'),
    (lambda c: ContractServiceLocation.objects.filter(contract=c).first().delete(), 'service_locations_changed'),
])
def test_a_contract_that_no_longer_holds_the_expected_terms_is_refused(tmp_path, change, reason):
    c = _subject()
    path = _file(tmp_path, [_entry(c, '360.00', '120.00', _all(c, price='120.00'))])
    change(c)  # queryset writes, so updated_at stays: only the expected terms can notice
    assert f'[SKIPPED:{reason}]' in _run('--file', path)


def test_every_row_must_be_accounted_for(tmp_path):
    c, other = _subject(), _subject()
    rows = _all(c)
    assert '[SKIPPED:rows_not_accounted_for]' in _run(
        '--file', _file(tmp_path, [_entry(c, '200.00', '100.00', rows[:2])]))
    assert '[SKIPPED:row_not_on_contract]' in _run(
        '--file', _file(tmp_path, [_entry(c, '300.00', '100.00', rows[:2] + _all(other)[:1])]))


def test_line_items_discounts_and_odd_totals_are_left_to_a_person(tmp_path):
    items, discount, odd = _subject(), _subject(), _subject()
    ContractLineItem.objects.create(contract=items, product_service='Music', quantity=3, unit_price=100)
    Contract.objects.filter(pk=discount.pk).update(discount_percentage=10)
    Contract.objects.filter(pk=odd.pk).update(total_value=300)
    for c, reason in ((items, 'has_line_items'), (discount, 'has_discount'), (odd, 'totals_not_plain')):
        entry = _entry(c, '360.00', '120.00', _all(c, price='120.00'))
        assert f'[SKIPPED:{reason}]' in _run('--file', _file(tmp_path, [entry]))
        platform_only = _entry(c, '300.00', '100.00', _all(c, platform='beatbreeze'))
        assert '[WOULD-APPLY]' in _run('--file', _file(tmp_path, [platform_only]))


def test_custom_text_that_states_an_old_amount(tmp_path):
    c = _subject(payment_custom='Two instalments of USD 1,150.00', value='2300.00', rows=2, price='1150.00',
                 per_zone='1150.00')
    entry = _entry(c, '2000.00', '1000.00', _all(c, price='1000.00'))
    assert '[SKIPPED:custom_text_states_old_amount]' in _run('--file', _file(tmp_path, [entry]))
    out = _run('--file', _file(tmp_path, [{**entry, 'custom_text_checked': 'Describes last year'}]))
    assert '[WOULD-APPLY]' in out and 'Custom text is not changed: payment_custom (states an old amount' in out


def test_expired_contracts_are_not_changed(tmp_path):
    c = _subject(status='Expired')
    assert '[SKIPPED:transition_not_allowed]' in _run(
        '--file', _file(tmp_path, [_entry(c, '360.00', '120.00', _all(c, price='120.00'))]))


def test_player_box_variant_rules_hold(tmp_path):
    c = _subject()
    # The variant that charges for player boxes needs a Player Box line item.
    variant = (BEAT_BREEZE_YEARLY_VARIANTS - {BEAT_BREEZE_YEARLY_EXCLUDES_PLAYERS}).pop()
    entry = _entry(c, '300.00', '100.00', _all(c), service_type=variant)
    assert '[SKIPPED:player_box_variant]' in _run('--file', _file(tmp_path, [entry]))


@pytest.mark.parametrize('edit, message', [
    (lambda e: e['new_terms'].pop('price_per_zone'), 'missing keys'),
    (lambda e: e['new_terms'].update(value=300), 'decimal string'),
    (lambda e: e['new_terms'].update(service_locations=[]), 'want 1-200 rows'),
    (lambda e: e['new_terms']['service_locations'][0].update(zone='x'), 'unknown keys'),
    (lambda e: e['new_terms']['service_locations'].append(dict(e['new_terms']['service_locations'][0])), 'named twice'),
    (lambda e: e['new_terms']['service_locations'].append({'location_name': 'New'}), 'missing keys'),
    (lambda e: e['new_terms']['service_locations'].append(
        {'location_name': 'New', 'platform': 'custom', 'price': None}), 'needs custom_service_name'),
    (lambda e: e['expected_terms']['service_locations'].update(digest='abc'), 'sha256'),
    (lambda e: e.update(issued_document={'customer_copy': 'maybe', 'reason': 'x'}), 'customer_copy'),
    (lambda e: e.update(issued_document={'customer_copy': 'shows_new_terms', 'reason': ' '}), 'reason'),
])
def test_malformed_entries_stop_the_command(tmp_path, edit, message):
    entry = _entry(_subject(), '300.00', '100.00', [])
    entry['new_terms']['service_locations'] = _all(Contract.objects.get(pk=entry['contract_id']))
    edit(entry)
    with pytest.raises(CommandError, match=message):
        _run('--file', _file(tmp_path, [entry]))


# --- a contract the customer already has ---------------------------------------------------

def _document(c):
    return ContractDocument.objects.create(contract=c, document_type='other', title='Signed copy', is_signed=True,
                                           file='contract_documents/fixture.pdf')


@pytest.mark.parametrize('make', [
    lambda: _subject(status='Active'),
    lambda: _subject(status='Sent'),
    lambda: _subject(contract_number='HK-CT-FIXTURE-1'),
    lambda: _subject(signed_date=date(2025, 1, 5)),
    lambda: _subject(sent_date=date(2025, 1, 5)),
    lambda: _document(_subject()).contract,
    lambda: DocumentAttachment.objects.create(
        **(lambda c: {'company': c.company, 'contract': c})(_subject()), name='Copy', document_type='contract',
        file='documents/fixture.pdf').contract,
    lambda: EmailLog.objects.create(
        **(lambda c: {'company': c.company, 'contract': c})(_subject()), from_email='a@example.com', to_email='b@example.com',
                                    subject='Contract', body_html='', body_text='').contract,
], ids=['active', 'sent', 'final-number', 'signed', 'sent-date', 'contract-document', 'attachment', 'emailed'])
def test_an_issued_contract_needs_an_explicit_statement(tmp_path, make):
    c = make()
    before = _state(c)
    entry = _entry(c, '360.00', '120.00', _all(c, price='120.00'))
    out, _ = _execute(tmp_path, _file(tmp_path, [entry]))
    assert '[SKIPPED:issued_document_needs_reason]' in out and _state(c) == before
    assert '[WOULD-APPLY]' in _run('--file', _file(tmp_path, [{**entry, 'issued_document': ISSUED}]))


@pytest.mark.parametrize('issued, words', [
    (ISSUED, "The file says the customer's copy already shows the new terms."),
    (OUTDATED, "WARNING: the file says the customer's copy shows the OLD terms"),
])
def test_the_change_to_an_issued_contract_is_on_record_and_its_documents_stay(tmp_path, issued, words):
    c = _subject(status='Active', signed_date=date(2025, 1, 5), notes='First line')
    stored = _document(c)
    stored_before = ContractDocument.objects.filter(pk=stored.pk).values().get()
    before = _state(c)
    entry = _entry(c, '360.00', '120.00', _all(c, price='120.00'), issued_document=issued)
    path = _file(tmp_path, [entry])
    out = _run('--file', path)
    assert 'ISSUED DOCUMENT (status Active, signed 2025-01-05, 1 stored document(s))' in out and words in out
    out, journal = _execute(tmp_path, path)
    assert words in out
    c.refresh_from_db()
    first, line = c.notes.splitlines()
    assert first == 'First line' and issued['reason'] in line and 'value USD 300.00 -> 360.00' in line
    assert (c.status, c.signed_date, c.contract_number) == ('Active', date(2025, 1, 5), before[0]['contract_number'])
    assert ContractDocument.objects.filter(pk=stored.pk).values().get() == stored_before
    record = _audits(c.pk).get().additional_data['issued_document']
    assert record['customer_copy'] == issued['customer_copy'] and record['reason'] == issued['reason']
    assert json.load(open(journal))['groups'][0]['ops'][0]['issued_document'] == record
    assert not mail.outbox
    _run('--revert', journal, '--execute')
    assert _state(c) == before


def test_recording_a_sent_date_in_the_same_group_makes_the_draft_issued(tmp_path):
    c = _subject()
    entry = _entry(c, '360.00', '120.00', _all(c, price='120.00'))
    sent = {'op': 'set_sent_date', 'class': 'V', 'group': 'V:1', 'contract_id': str(c.pk), 'expected': _expected(c),
            'expected_sent_date': None, 'sent_date': '2025-01-02', 'evidence': 'Fixture mail'}
    assert '[SKIPPED:issued_document_needs_reason]' in _run('--file', _file(tmp_path, [entry, sent]))
    note = {'op': 'add_note', 'class': 'V', 'group': 'V:1', 'contract_id': str(c.pk), 'expected': _expected(c),
            'text': 'Checked by a person', 'evidence': 'Fixture mail'}
    before = _state(c)
    out, journal = _execute(tmp_path, _file(tmp_path, [{**entry, 'issued_document': OUTDATED}, sent, note]))
    assert out.count('[APPLIED]') == 3
    c.refresh_from_db()
    assert c.notes.splitlines()[-1] == 'Checked by a person' and len(c.notes.splitlines()) == 2
    assert _run('--revert', journal, '--execute').count('[REVERTED]') == 3
    assert _state(c) == before


# --- revert guards and atomicity -------------------------------------------------------------

@pytest.mark.parametrize('touch', [
    lambda c: ContractServiceLocation.objects.filter(contract=c).update(price=1),
    lambda c: Contract.objects.filter(pk=c.pk).update(value=1),
    lambda c: Contract.objects.get(pk=c.pk).save(),
])
def test_revert_refuses_when_something_changed_since(tmp_path, touch):
    c = _subject()
    _, journal = _execute(tmp_path, _file(tmp_path, [_entry(c, '360.00', '120.00', _all(c, price='120.00'))]))
    touch(c)
    before = _state(c)
    assert '[SKIPPED:changed_since_apply]' in _run('--revert', journal, '--execute')
    assert _state(c) == before


def test_a_refusal_in_the_group_undoes_everything(tmp_path):
    a, b = _subject(), _subject()
    good = _entry(a, '360.00', '120.00', _all(a, price='120.00'))
    bad = _entry(b, '360.00', '100.00', _all(b))
    before = _state(a)
    out, _ = _execute(tmp_path, _file(tmp_path, [good, bad]))
    assert out.count('[SKIPPED:service_location_pricing_mismatch]') == 2
    assert _state(a) == before and not AuditLog.objects.filter(model_name='Contract').exists()


def test_zone_links_are_named_but_not_changed(tmp_path):
    c = _subject()
    _, link = _zone_link(c)
    rows = _all(c)
    out, _ = _execute(tmp_path, _file(tmp_path, [
        _entry(c, '200.00', '100.00', rows[:2], remove_location_ids=[rows[2]['id']])]))
    assert '1 active zone link(s) are not changed.' in out
    link.refresh_from_db()
    assert link.is_active and link.end_date is None


def test_not_before_works_with_change_terms(tmp_path):
    c = _subject()
    entry = {**_entry(c, '360.00', '120.00', _all(c, price='120.00')), 'not_before': '2999-01-01'}
    out, _ = _execute(tmp_path, _file(tmp_path, [entry]))
    assert '[NOT-YET]' in out and 'not yet, from 2999-01-01' in out
    c.refresh_from_db()
    assert c.value == Decimal('300.00')


@pytest.mark.parametrize('wrong', [{'tax_amount': 0}, {'total_value': Decimal('360.00')}])
def test_right_value_with_a_wrong_tax_or_total_is_not_called_already_applied(tmp_path, wrong):
    c = _subject()
    path = _file(tmp_path, [_entry(c, '360.00', '120.00', _all(c, price='120.00'))])
    _execute(tmp_path, path)
    assert '[ALREADY-APPLIED]' in _run('--file', path)
    Contract.objects.filter(pk=c.pk).update(**wrong)
    assert '[SKIPPED:updated_at_changed]' in _run('--file', path)


def _invoice(c, number):
    return Invoice.objects.create(company=c.company, contract=c, invoice_number=number, issue_date=date(2025, 2, 1),
                                  due_date=date(2025, 3, 1), amount=1, total_amount=1)


def test_new_money_terms_are_not_reverted_once_they_were_invoiced(tmp_path):
    c = _subject()
    _invoice(c, 'TEST-INV-OLD')  # an invoice from before the change does not matter
    _, journal = _execute(tmp_path, _file(tmp_path, [_entry(c, '360.00', '120.00', _all(c, price='120.00'))]))
    assert '[WOULD-REVERT]' in _run('--revert', journal)
    new = _invoice(c, 'TEST-INV-NEW')
    before = _state(c)
    assert '[SKIPPED:invoiced_since_apply]' in _run('--revert', journal, '--execute')
    assert _state(c) == before
    new.delete()
    assert '[REVERTED]' in _run('--revert', journal, '--execute')


def test_a_change_of_platform_alone_can_be_reverted_after_an_invoice(tmp_path):
    c = _subject()
    _, journal = _execute(tmp_path, _file(tmp_path, [_entry(c, '300.00', '100.00', _all(c, platform='beatbreeze'))]))
    _invoice(c, 'TEST-INV-NEW')
    assert '[REVERTED]' in _run('--revert', journal, '--execute')


@pytest.mark.parametrize('text, named', [
    ('Music for 3 zones on site', True), ('3 music zones', True), ('Three (3) Zones', True),
    ('Payable within 3 months', False), ('13 zones worldwide', False)])
def test_custom_text_with_the_old_zone_count_is_named(tmp_path, text, named):
    c = _subject(custom_terms=text)
    rows = _all(c)
    out = _run('--file', _file(tmp_path, [
        _entry(c, '200.00', '100.00', rows[:2], remove_location_ids=[rows[2]['id']])]))
    assert '[WOULD-APPLY]' in out
    assert ('ATTENTION: custom text mentions the old zone count (3): custom_terms' in out) is named

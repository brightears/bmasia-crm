"""A contract PDF never prints the contract's status in the CRM.

Norbert, 23 Dec 2026: the status is for our own records and must not be on the
contract a client receives. The standard agreement used to print "ACTIVE
CONTRACT", "EXPIRED" or "SIGNED" above the signatures, a master agreement
listed the status of each participation agreement, and a participation
agreement printed the status of its master.

Every PDF here is made the way the website and the agents make it. All names
are invented.
"""
from datetime import date
from decimal import Decimal
import re

import pytest

from crm_app.models import Company, Contract, ContractTemplate, CorporatePdfTemplate, User
from crm_app.tests.test_contract_layout_regressions import _compact, _render

pytestmark = pytest.mark.django_db

# "Signed" is no longer a choice, but older code and records know it.
STATUSES = [key for key, _label in Contract.CONTRACT_STATUS_CHOICES] + ['Signed']
SUPPLIER, CUSTOMER = 'Casey Provider', 'Alex Morgan'
STATUS_LABEL = re.compile(
    r'✓|⚠|\bACTIVE CONTRACT\b|\bEXPIRED\b|\bSIGNED\b|Agreement Status|Contract Status', re.I)


@pytest.fixture(autouse=True)
def reviewer():
    return User.objects.create_user(username='status-label-reviewer', role='Admin', is_active=True)


def _company(name, **extra):
    return Company.objects.create(
        name=name, legal_entity_name=f'{name} Co., Ltd.', address_line1='1 Example Road',
        city='Bangkok', country='Thailand', billing_entity='BMAsia (Thailand) Co., Ltd.', **extra)


def _contract(company, number, **extra):
    contract = Contract.objects.create(**{**dict(
        company=company, contract_number=number, contract_type='Annual', contract_category='standard',
        status='Sent', start_date=date(2026, 8, 1), end_date=date(2027, 7, 31),
        value=Decimal('8000'), price_per_zone=Decimal('8000'), tax_rate=Decimal('7'),
        currency='THB', billing_frequency='Annual',
        customer_contact_name='Jordan Example', customer_contact_email='jordan@example.com',
        bmasia_contact_name='Example Coordinator', bmasia_contact_email='coordinator@example.com',
        bmasia_contact_title='Example Title',
        bmasia_signatory_name=SUPPLIER, bmasia_signatory_title='Director',
        customer_signatory_name=CUSTOMER, customer_signatory_title='General Manager',
    ), **extra})
    contract.service_locations.create(location_name='Lobby', platform='soundtrack', price=Decimal('8000'))
    Contract.objects.filter(pk=contract.pk).update(tax_amount=Decimal('560'), total_value=Decimal('8560'))
    contract.refresh_from_db()
    return contract


def _standard():
    contract = _contract(_company('Example Hotel'), 'EXAMPLE-STANDARD')
    return contract, contract


def _full_template():
    template = ContractTemplate.objects.create(
        pk=901, name='Example full agreement', template_type='preamble', pdf_format='standard',
        content='<b>1. Example term</b><br/>The Parties agree to this example wording.<br/><br/>'
                '{{zones_table}}<br/><br/>{{signature_blocks}}')
    contract = _contract(_company('Example Hotel'), 'EXAMPLE-TEMPLATE', preamble_template=template)
    return contract, contract


def _master():
    contract = _contract(_company('Example Group'), 'EXAMPLE-MASTER', contract_category='corporate_master')
    return contract, contract


def _participation():
    contract = _contract(_company('Example Hotel'), 'EXAMPLE-PA-1', contract_category='participation')
    return contract, contract


def _corporate_format():
    parent = _company('Example Corporate Parent', is_corporate_parent=True)
    corporate_format = next(
        key for key, _label in CorporatePdfTemplate.TEMPLATE_FORMAT_CHOICES if key.endswith('_hpa'))
    CorporatePdfTemplate.objects.create(
        name='Example corporate layout', template_format=corporate_format, company=parent,
        warranty_text='Example warranty.', legal_terms='Example legal terms.')
    contract = _contract(_company('Example Hotel', parent_company=parent), 'EXAMPLE-CORPORATE',
                         contract_category='participation')
    return contract, contract


def _master_listing_a_participation():
    master, _ = _master()
    participation, _ = _participation()
    Contract.objects.filter(pk=participation.pk).update(master_contract=master)
    return master, participation


def _participation_under_a_master():
    participation, _ = _participation()
    master, _ = _master()
    Contract.objects.filter(pk=participation.pk).update(master_contract=master)
    return participation, master


@pytest.mark.parametrize('build', [
    _standard, _full_template, _master, _participation, _corporate_format,
    _master_listing_a_participation, _participation_under_a_master,
], ids=lambda build: build.__name__.strip('_'))
def test_contract_pdf_is_the_same_in_every_status_and_keeps_its_signatures(build):
    """`build` returns the contract to print and the contract whose status changes."""
    printed, changing = build()
    texts = {}
    for status in STATUSES:
        # update(): the status only, without the numbering and dates save() adds.
        Contract.objects.filter(pk=changing.pk).update(status=status)
        pages = [_compact(page.extract_text() or '') for page in _render(printed).pages]
        text = ' '.join(pages)
        assert not STATUS_LABEL.search(text), (status, STATUS_LABEL.findall(text))
        signing = [page for page in pages if SUPPLIER in page and CUSTOMER in page]
        assert len(signing) == 1, (status, pages)
        assert signing[0].count('____') and 'Date: ____' in signing[0], (status, signing[0])
        texts[status] = pages
        # The record keeps its status.
        assert Contract.objects.get(pk=changing.pk).status == status
    assert all(pages == texts['Sent'] for pages in texts.values()), texts


def test_master_agreement_still_lists_its_participation_agreements():
    master, participation = _master_listing_a_participation()
    text = _compact(' '.join(page.extract_text() or '' for page in _render(master).pages))
    assert 'Agreement Number Venue Period' in text
    assert f'{participation.contract_number} Example Hotel Aug 2026 - Jul 2027' in text


def test_participation_agreement_still_names_its_master():
    participation, master = _participation_under_a_master()
    text = _compact(' '.join(page.extract_text() or '' for page in _render(participation).pages))
    assert f'Master Agreement Number: {master.contract_number}' in text
    assert 'Corporate Parent: Example Group Co., Ltd.' in text

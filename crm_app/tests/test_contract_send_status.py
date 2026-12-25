"""Sending a contract by email: only a Draft becomes Sent. All data is invented."""
from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.http import HttpResponse
from rest_framework.test import APIClient

from crm_app.models import AuditLog, Company, Contact, Contract
from crm_app.services.email_service import EmailService
from crm_app.views import ContractViewSet

pytestmark = pytest.mark.django_db
KEPT = ['Active', 'Renewed', 'Expired', 'Cancelled']


@pytest.fixture(autouse=True)
def pdf(monkeypatch):
    monkeypatch.setattr(ContractViewSet, 'pdf', lambda self, request, pk=None: HttpResponse(b'%PDF-synthetic'))


def make(status, **extra):
    company = Company.objects.create(name='Harbour View Hotel', billing_entity='BMAsia Limited')
    Contact.objects.create(company=company, name='Kim Sample', email='kim@example.test')
    return Contract.objects.create(
        company=company, contract_number='HK-CT99001', start_date=date(2099, 1, 1), end_date=date(2099, 12, 31),
        value=Decimal('100.00'), status=status, is_active=status == 'Active', **extra)


def send(contract):
    return EmailService().send_contract_email(contract.pk, ['kim@example.test'], subject='Contract', body='Text')


def test_a_draft_becomes_sent(mailoutbox):
    contract = make('Draft')
    assert send(contract)[0] is True
    contract.refresh_from_db()
    assert contract.status == 'Sent' and contract.sent_date
    assert len(mailoutbox) == 1


@pytest.mark.parametrize('status', KEPT)
def test_any_other_contract_keeps_its_status_and_dates(status, mailoutbox):
    contract = make(status)
    before = Contract.objects.values().get(pk=contract.pk)
    assert send(contract)[0] is True
    assert Contract.objects.values().get(pk=contract.pk) == before
    assert len(mailoutbox) == 1


def test_a_sent_contract_stays_sent_with_its_first_date():
    contract = make('Sent', sent_date=date(2098, 12, 1))
    send(contract)
    contract.refresh_from_db()
    assert (contract.status, contract.sent_date) == ('Sent', date(2098, 12, 1))


def test_a_contract_signed_while_the_email_goes_out_stays_active(monkeypatch):
    contract = make('Draft')

    def sign_meanwhile(self, request, pk=None):
        Contract.objects.filter(pk=contract.pk).update(status='Active', is_active=True, signed_date=date(2098, 12, 5))
        return HttpResponse(b'%PDF-synthetic')
    monkeypatch.setattr(ContractViewSet, 'pdf', sign_meanwhile)
    send(contract)
    contract.refresh_from_db()
    assert (contract.status, contract.signed_date) == ('Active', date(2098, 12, 5))


def test_a_failed_email_leaves_a_draft_a_draft(monkeypatch):
    contract = make('Draft')

    def fail(self, fail_silently=False):
        raise OSError('synthetic')
    monkeypatch.setattr('crm_app.services.email_service.EmailMultiAlternatives.send', fail)
    assert send(contract)[0] is False
    contract.refresh_from_db()
    assert (contract.status, contract.sent_date) == ('Draft', None)


@pytest.mark.parametrize('status, after, logged', [
    ('Draft', 'Sent', {'old': 'Draft', 'new': 'Sent'}), ('Active', 'Active', None)])
def test_the_api_returns_and_logs_what_really_happened(status, after, logged):
    contract = make(status)
    client = APIClient()
    client.force_authenticate(get_user_model().objects.create(username='sam', role='Admin'))
    response = client.post(f'/api/v1/contracts/{contract.pk}/send/', {
        'recipients': ['kim@example.test'], 'subject': 'Contract', 'body': 'Text'}, format='json')
    assert response.status_code == 200 and response.data['status'] == after
    entry = AuditLog.objects.get(record_id=str(contract.pk), changes__action='Email sent')
    assert entry.changes.get('status') == logged

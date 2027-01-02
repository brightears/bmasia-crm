"""Points from the independent review of the January 2027 screen fixes. All data is invented."""
import threading
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.contrib.admin.sites import AdminSite
from django.core.mail import EmailMultiAlternatives
from django.db import connection, transaction
from django.http import HttpResponse
from django.urls import get_resolver
from rest_framework.test import APIClient

from crm_app.models import (
    AuditLog, Company, Contact, Contract, DocumentSequence, Invoice, RevenueRecognitionSchedule, User,
)
from crm_app.services.contract_number import give_final_number
from crm_app.services.email_service import EmailService
from crm_app.views import ContractViewSet

TO = ['kim@example.test']


def client(role='Admin'):
    made = APIClient()
    made.force_authenticate(User.objects.create_user(username=f'review-{role}', password='test-only-password', role=role))
    return made


@pytest.fixture
def api(db):
    return client()


@pytest.fixture
def company(db):
    made = Company.objects.create(name='Harbour View Hotel', billing_entity='BMAsia Limited')
    Contact.objects.create(company=made, name='Kim Sample', email=TO[0], receives_invoice_emails=True)
    return made


@pytest.fixture
def pdf(monkeypatch):
    # The router reads the PDF route off the real method: load the URLs before it is replaced.
    get_resolver().url_patterns
    monkeypatch.setattr(ContractViewSet, 'pdf', lambda self, request, pk=None: HttpResponse(b'%PDF-synthetic'))


def contract(company, status='Draft', year=2027, **extra):
    fields = {'start_date': date(year, 1, 1), 'end_date': date(year, 12, 31), 'value': Decimal('100'),
              'currency': 'USD', 'is_active': status == 'Active', **extra}
    return Contract.objects.create(company=company, status=status, **fields)


def invoice(company, status='Sent', number='HK270001', **extra):
    return Invoice.objects.create(company=company, invoice_number=number, status=status, issue_date=date(2027, 1, 2),
                                  due_date=date(2027, 2, 1), amount=Decimal('100'), total_amount=Decimal('100'), **extra)


def schedule(row, status='active'):
    return RevenueRecognitionSchedule.objects.create(
        invoice=row, invoice_number=row.invoice_number, invoice_date=row.issue_date, client_name='Harbour View Hotel',
        billing_entity='bmasia_hk', currency='USD', amount=Decimal('100'), service_period_start=date(2027, 1, 1),
        service_period_end=date(2027, 12, 31), duration_months=Decimal('12'), status=status)


def next_number():
    found = DocumentSequence.objects.filter(region='HK', doc_type='CT').first()
    return found.next_sequence if found else None


# --- 1. a text prepared while the contract was still a draft ---------------------------------------

def test_a_retry_after_a_failed_mail_carries_the_real_number(company, pdf, mailoutbox, monkeypatch):
    row = contract(company)
    draft = row.contract_number
    text = {'subject': f'Contract {draft}', 'body': f'Contract {draft} replaces DRAFT-9876 and DRAFT-00015.'}

    def refused(self, fail_silently=False):
        raise OSError('mail server is down')
    with monkeypatch.context() as broken:
        broken.setattr(EmailMultiAlternatives, 'send', refused)
        assert EmailService().send_contract_email(row.pk, TO, **text)[0] is False
    row.refresh_from_db()
    number = row.contract_number
    assert number.startswith('HK-CT') and row.status == 'Draft'

    assert EmailService().send_contract_email(row.pk, TO, **text)[0] is True
    row.refresh_from_db()
    assert row.contract_number == number
    assert mailoutbox[0].subject == f'Contract {number}'
    # Only its own number: the drafts of other contracts stay as they were written.
    assert mailoutbox[0].body == f'Contract {number} replaces DRAFT-9876 and DRAFT-00015.'


def test_a_window_opened_before_mark_as_sent_carries_the_real_number(api, company, pdf, mailoutbox):
    row = contract(company)
    draft = row.contract_number
    assert api.patch(f'/api/v1/contracts/{row.pk}/', {'status': 'Sent'}, format='json').status_code == 200
    row.refresh_from_db()
    assert EmailService().send_contract_email(row.pk, TO, subject=f'Contract {draft}', body=f'See {draft}.')[0] is True
    assert (mailoutbox[0].subject, mailoutbox[0].body) == (f'Contract {row.contract_number}', f'See {row.contract_number}.')


# --- 2. an edit that read the contract before it got its number ------------------------------------

@pytest.mark.parametrize('status', ['Draft', 'Sent'])
def test_a_save_never_puts_a_temporary_number_back(company, status):
    row = contract(company)
    stale = Contract.objects.get(pk=row.pk)
    with transaction.atomic():
        numbered, refusal = give_final_number(row)
    assert refusal is None
    used = next_number()
    stale.status, stale.notes = status, 'Edited meanwhile'
    stale.save()
    row.refresh_from_db()
    assert row.contract_number == stale.contract_number == numbered.contract_number
    assert row.notes == 'Edited meanwhile' and next_number() == used


@pytest.mark.django_db(transaction=True)
@pytest.mark.skipif(connection.vendor != 'postgresql', reason='row locks need PostgreSQL')
def test_mark_as_sent_during_the_pdf_waits_and_keeps_the_number(monkeypatch, mailoutbox):
    made = Company.objects.create(name='Harbour View Hotel', billing_entity='BMAsia Limited')
    row = contract(made)
    started, problems = threading.Event(), []

    def mark_as_sent():
        try:
            stale = Contract.objects.get(pk=row.pk)
            started.set()
            stale.status = 'Sent'
            stale.save()
        except Exception as exc:  # shown by the assertion below
            problems.append(repr(exc))
        finally:
            started.set()
            connection.close()
    other = threading.Thread(target=mark_as_sent)

    def render(self, request, pk=None):
        other.start()
        assert started.wait(10)
        other.join(0.5)  # it waits for this send, so it is still running
        return HttpResponse(b'%PDF-synthetic')
    monkeypatch.setattr(ContractViewSet, 'pdf', render)
    assert EmailService().send_contract_email(row.pk, TO, subject='Contract', body='See attached.')[0] is True
    other.join(10)
    row.refresh_from_db()
    assert problems == [] and not other.is_alive()
    assert mailoutbox[0].attachments[0][0] == f'Contract_{row.contract_number}.pdf'
    assert next_number() == int(row.contract_number[-3:]) + 1


# --- 3 and 9. which contract can be the previous one -----------------------------------------------

def link(api, row, previous):
    return api.patch(f'/api/v1/contracts/{row.pk}/', {'renewed_from': str(previous.pk)}, format='json')


@pytest.mark.parametrize('year', [2027, 2028])
def test_a_contract_that_does_not_start_earlier_is_not_the_previous_one(api, company, year):
    running = contract(company, 'Active', year)
    row = contract(company, 'Active', 2027)
    response = link(api, row, running)
    assert response.status_code == 400 and 'not before this contract' in str(response.data['renewed_from'])
    running.refresh_from_db()
    assert running.status == 'Active' and running.is_active


def test_moving_the_start_before_the_previous_contract_is_refused(api, company):
    row = contract(company, year=2028, renewed_from=contract(company, 'Active', 2027))
    url = f'/api/v1/contracts/{row.pk}/'
    assert api.patch(url, {'start_date': '2026-01-01'}, format='json').status_code == 400
    assert api.patch(url, {'start_date': '2028-02-01'}, format='json').status_code == 200


@pytest.mark.parametrize('status, answer', [
    ('Draft', 400), ('Sent', 400), ('Active', 400), ('Renewed', 400), ('Expired', 400), ('Cancelled', 200)])
def test_a_contract_has_one_renewal(api, company, status, answer):
    old = contract(company, 'Active', 2026)
    first = contract(company, status, 2027, renewed_from=old)
    row = contract(company, 'Draft', 2027)
    response = link(api, row, old)
    assert response.status_code == answer, response.data
    if answer == 400:
        assert first.contract_number in str(response.data['renewed_from'])
        new = {'company': str(company.pk), 'start_date': '2027-01-01', 'end_date': '2027-12-31', 'value': '100',
               'currency': 'USD', 'status': 'Draft', 'renewed_from': str(old.pk)}
        assert api.post('/api/v1/contracts/', new, format='json').status_code == 400
        # A pair that exists already stays editable.
        assert api.patch(f'/api/v1/contracts/{first.pk}/', {'notes': 'Called', 'renewed_from': str(old.pk)},
                         format='json').status_code == 200


@pytest.mark.parametrize('kind, answer', [('addon', 200), ('renewal', 400), ('', 400)])
def test_an_addon_does_not_block_linking_the_renewal(api, company, kind, answer):
    old = contract(company, 'Active', 2026)
    extra = contract(company, 'Active', 2027, renewed_from=old)
    Contract.objects.filter(pk=extra.pk).update(lifecycle_type=kind)
    response = link(api, contract(company, 'Draft', 2027), old)
    assert response.status_code == answer, response.data


@pytest.mark.parametrize('kind, answer', [('addon', 201), ('renewal', 409), ('', 409)])
def test_an_addon_does_not_block_duplicate_for_renewal(api, company, kind, answer):
    old = contract(company, 'Active', 2026)
    extra = contract(company, 'Active', 2027, renewed_from=old)
    Contract.objects.filter(pk=extra.pk).update(lifecycle_type=kind)
    response = api.post(f'/api/v1/contracts/{old.pk}/duplicate_for_renewal/')
    assert response.status_code == answer, response.data


# --- 4. the receipt ----------------------------------------------------------------------------------

@pytest.fixture
def receipt_pdf(monkeypatch):
    from crm_app.views import InvoiceViewSet
    monkeypatch.setattr(InvoiceViewSet, 'receipt_pdf', lambda self, request, pk=None: HttpResponse(b'%PDF-synthetic'))


def test_a_payment_is_recorded_but_the_receipt_waits_for_the_number(api, company, receipt_pdf, mailoutbox):
    row = invoice(company, number='INV-HK-2027-0001')
    response = api.post(f'/api/v1/invoices/{row.pk}/mark_paid/', {'send_receipt': True}, format='json')
    assert response.status_code == 200 and response.data['receipt_number']
    assert response.data['receipt_email_refusal']['code'] == 'number_needed'
    assert 'the receipt was not sent' in response.data['receipt_email_status']
    url = f'/api/v1/invoices/{row.pk}/send-receipt/'
    response = api.post(url, {'recipients': TO}, format='json')
    assert response.status_code == 409 and response.data['code'] == 'number_needed'
    row.refresh_from_db()
    assert row.status == 'Paid' and not row.receipt_sent and mailoutbox == []

    assert api.patch(f'/api/v1/invoices/{row.pk}/', {'invoice_number': 'HK270001'}, format='json').status_code == 200
    assert api.post(url, {'recipients': TO}, format='json').status_code == 200
    assert 'HK270001' in mailoutbox[0].body


def test_a_payment_without_an_email_needs_no_number(api, company, mailoutbox):
    row = invoice(company, number='INV-HK-2027-0001')
    response = api.post(f'/api/v1/invoices/{row.pk}/mark_paid/', {}, format='json')
    assert response.status_code == 200 and response.data['receipt_email_status'] == 'not_requested'
    assert response.data['receipt_email_refusal'] is None and mailoutbox == []


# --- 5 and 6. revenue of a cancelled invoice ---------------------------------------------------------

def cancel_by(how, row, api):
    if how == 'serializer':  # what the agents' update_record saves through
        from crm_app.serializers import InvoiceSerializer
        serializer = InvoiceSerializer(row, data={'status': 'Cancelled'}, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
    elif how == 'admin':
        from crm_app.admin import InvoiceAdmin
        row.status = 'Cancelled'
        InvoiceAdmin(Invoice, AdminSite()).save_model(SimpleNamespace(user=None), row, None, True)
    else:
        assert api.post(f'/api/v1/invoices/{row.pk}/cancel/').status_code == 200


def reopen(row):
    from crm_app.admin import InvoiceAdmin
    admin = InvoiceAdmin(Invoice, AdminSite())
    admin.message_user = lambda *args, **kwargs: None
    user = User.objects.filter(username='review-Admin').first()
    admin.bulk_reopen_cancelled(SimpleNamespace(user=user, META={}), Invoice.objects.filter(pk=row.pk))


@pytest.mark.parametrize('how', ['serializer', 'admin', 'screen'])
def test_cancelling_stops_revenue_and_reopening_restores_only_that(api, company, how):
    row = invoice(company)
    rows = {status: schedule(row, status) for status in ('active', 'modified', 'cancelled')}
    for _ in range(2):  # the second round starts from a clean slate
        cancel_by(how, Invoice.objects.get(pk=row.pk), api)
        assert set(row.recognition_schedules.values_list('status', flat=True)) == {'cancelled'}
        reopen(row)
        row.refresh_from_db()
        assert row.status == 'Sent'
        for status, made in rows.items():
            made.refresh_from_db()
            assert made.status == status


def test_what_finance_cancels_after_a_reopening_stays_cancelled(api, company):
    row = invoice(company)
    first, second = schedule(row), schedule(row)
    cancel_by('screen', row, api)
    reopen(row)
    RevenueRecognitionSchedule.objects.filter(pk=first.pk).update(status='cancelled')
    cancel_by('screen', row, api)
    reopen(row)
    first.refresh_from_db()
    second.refresh_from_db()
    assert (first.status, second.status) == ('cancelled', 'active')


def test_an_invoice_entered_as_cancelled_gets_no_revenue(company):
    from crm_app.models import InvoiceLineItem
    from crm_app.services.revenue_recognition_service import RevenueRecognitionService
    row = invoice(company, 'Cancelled')
    InvoiceLineItem.objects.create(invoice=row, description='Music', quantity=1, unit_price=Decimal('100'), line_total=Decimal('100'),
                                   service_period_start=date(2027, 1, 1), service_period_end=date(2027, 12, 31))
    assert RevenueRecognitionService().generate_schedule_from_invoice(row) == []
    assert not row.recognition_schedules.exists()


# --- 7. who cancels ------------------------------------------------------------------------------------

@pytest.mark.parametrize('role, answer', [('Admin', 200), ('Finance', 200), ('Sales', 403), ('Tech', 403), ('Music', 403)])
def test_finance_and_admin_cancel_an_invoice(company, role, answer):
    row = invoice(company)
    assert client(role).post(f'/api/v1/invoices/{row.pk}/cancel/').status_code == answer
    row.refresh_from_db()
    assert row.status == ('Cancelled' if answer == 200 else 'Sent')


# --- 8. no end date -------------------------------------------------------------------------------------

def test_a_draft_without_an_end_date_is_refused_before_it_gets_a_number(api, company, pdf, mailoutbox):
    row = contract(company, end_date=None)
    draft, used = row.contract_number, next_number()
    response = api.post(f'/api/v1/contracts/{row.pk}/send/', {'recipients': TO}, format='json')
    assert response.status_code == 409 and response.data['code'] == 'end_date_needed'
    assert 'no end date' in response.data['error']
    row.refresh_from_db()
    assert row.contract_number == draft and next_number() == used and mailoutbox == []
    assert not AuditLog.objects.filter(record_id=str(row.pk)).exists()

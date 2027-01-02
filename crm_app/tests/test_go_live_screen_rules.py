"""Rules behind the screens used from January 2027: numbers, terms, links, cancelling, sender, values.

All data is invented. Mail goes to Django's in-memory outbox only.
"""
from datetime import date
from decimal import Decimal
from unittest import mock

import pytest
from django.conf import settings
from django.http import HttpResponse
from rest_framework.test import APIClient

from crm_app.dates import renewal_start, term_end
from crm_app.models import (
    AuditLog, Company, Contact, Contract, DocumentSequence, Invoice, Quote, RevenueRecognitionSchedule, User,
)
from crm_app.services.email_service import EmailService
from crm_app.services.invoice_status import number_refusal
from crm_app.views import ContractViewSet

pytestmark = pytest.mark.django_db
TO = {'recipients': ['kim@example.test']}


@pytest.fixture
def user():
    return User.objects.create_user(username='go-live', email='go-live@example.test', password='test-only-password',
                                    role='Admin', first_name='Sam', last_name='Sample')


@pytest.fixture
def api(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


@pytest.fixture
def company():
    company = Company.objects.create(name='Harbour View Hotel', billing_entity='BMAsia Limited')
    Contact.objects.create(company=company, name='Kim Sample', email='kim@example.test')
    return company


def contract(company, status='Draft', **extra):
    fields = {'start_date': date(2027, 1, 1), 'end_date': date(2027, 12, 31), 'value': Decimal('100.00'),
              'currency': 'USD', 'is_active': status == 'Active', **extra}
    return Contract.objects.create(company=company, status=status, **fields)


def invoice(company, status='Draft', number='HK270001', **extra):
    return Invoice.objects.create(company=company, invoice_number=number, status=status, issue_date=date(2027, 1, 2),
                                  due_date=date(2027, 2, 1), amount=Decimal('100'), total_amount=Decimal('100'),
                                  **extra)


# --- 1. the number the client sees -----------------------------------------------------------

@pytest.mark.parametrize('number', ['', None, 'DRAFT-0001', 'draft-0001', 'DRAFT', 'INV-TH-2027-0001', 'INV-HK-2027-0012',
                                    'inv-hk-2027-0012', ' INV-TH-2027-0001 ', 'INV-20260212-264'])
def test_a_number_of_the_crm_is_not_sent(number):
    assert 'QuickBooks' in number_refusal(number)


@pytest.mark.parametrize('number', ['HK270001', 'TH270012', 'INV-TEST-1', '1042'])
def test_a_number_from_quickbooks_is_sent(number):
    assert number_refusal(number) is None


@pytest.mark.parametrize('number', ['DRAFT-0001', 'INV-HK-2027-0001'])
@pytest.mark.parametrize('status', ['Draft', 'Sent', 'Overdue'])
def test_an_invoice_with_a_temporary_number_is_refused(api, company, mailoutbox, number, status):
    row = invoice(company, status, number)
    response = api.post(f'/api/v1/invoices/{row.pk}/send/', TO, format='json')
    assert response.status_code == 409 and response.data['code'] == 'number_needed'
    assert number in response.data['error']
    ok, message = EmailService().send_invoice_email(row.pk, recipients=['kim@example.test'])
    assert ok is False and number in message
    row.refresh_from_db()
    assert row.status == status and mailoutbox == []


def test_the_suggested_number_is_one_the_send_refuses(api):
    for entity, prefix in (('BMAsia Limited', 'INV-HK-'), ('BMAsia (Thailand) Co., Ltd.', 'INV-TH-')):
        response = api.get('/api/v1/invoices/next-number/', {'entity': entity})
        assert response.status_code == 200, response.data
        assert response.data['invoice_number'].startswith(prefix)
        assert number_refusal(response.data['invoice_number'])


@pytest.fixture
def pdf(monkeypatch):
    """The contract PDF, recording the number the client would read in it."""
    seen = []

    def render(self, request, pk=None):
        seen.append(Contract.objects.get(pk=pk).contract_number)
        return HttpResponse(b'%PDF-synthetic')
    monkeypatch.setattr(ContractViewSet, 'pdf', render)
    return seen


def test_a_draft_contract_is_sent_with_its_real_number(api, company, pdf, mailoutbox):
    row = contract(company)
    draft = row.contract_number
    assert draft.startswith('DRAFT-')
    response = api.post(f'/api/v1/contracts/{row.pk}/send/', {
        **TO, 'subject': f'Contract {draft} from BMAsia', 'body': f'Please find contract {draft} attached.',
    }, format='json')
    assert response.status_code == 200, response.data
    row.refresh_from_db()
    number = row.contract_number
    assert number.startswith('HK-CT') and row.status == 'Sent' and row.sent_date
    mail = mailoutbox[0]
    assert pdf == [number] and mail.subject == f'Contract {number} from BMAsia'
    assert mail.body == f'Please find contract {number} attached.'
    html = mail.alternatives[0][0]
    assert number in html and 'DRAFT' not in html
    assert mail.attachments[0][0] == f'Contract_{number}.pdf'
    log = AuditLog.objects.get(record_id=str(row.pk), changes__action='Number given before sending')
    assert log.changes['contract_number'] == {'old': draft, 'new': number}
    # One number only: becoming Sent does not take a second.
    assert DocumentSequence.objects.get(region='HK', doc_type='CT').next_sequence == int(number[-3:]) + 1


def test_the_default_text_carries_the_real_number(company, pdf, mailoutbox):
    row = contract(company)
    assert EmailService().send_contract_email(row.pk, ['kim@example.test'])[0] is True
    assert 'HK-CT' in mailoutbox[0].subject and 'DRAFT' not in mailoutbox[0].subject + mailoutbox[0].body


def test_no_number_is_used_when_the_pdf_fails(company, monkeypatch, mailoutbox):
    row = contract(company)
    draft = row.contract_number
    monkeypatch.setattr(ContractViewSet, 'pdf', lambda self, request, pk=None: HttpResponse(status=409))
    assert EmailService().send_contract_email(row.pk, ['kim@example.test'])[0] is False
    row.refresh_from_db()
    assert row.contract_number == draft and mailoutbox == []
    assert not AuditLog.objects.filter(record_id=str(row.pk)).exists()


def test_a_resend_keeps_the_number(company, pdf, mailoutbox):
    row = contract(company)
    for _ in range(2):
        assert EmailService().send_contract_email(row.pk, ['kim@example.test'])[0] is True
    assert pdf[0] == pdf[1] and len(mailoutbox) == 2


def test_a_cancelled_draft_is_not_sent(api, company, pdf, mailoutbox):
    row = contract(company)
    Contract.objects.filter(pk=row.pk).update(status='Cancelled')
    response = api.post(f'/api/v1/contracts/{row.pk}/send/', TO, format='json')
    assert response.status_code == 409 and response.data['code'] == 'number_needed'
    assert pdf == [] and mailoutbox == []


def test_a_quote_has_its_real_number_from_the_start(company):
    quote = Quote.objects.create(company=company, valid_from=date(2027, 1, 1), valid_until=date(2027, 2, 1))
    assert quote.quote_number.startswith('HK-QT')


# --- 2. terms ---------------------------------------------------------------------------------

@pytest.mark.parametrize('start, months, end', [
    (date(2027, 1, 1), 12, date(2027, 12, 31)),
    (date(2027, 1, 15), 12, date(2028, 1, 14)),
    (date(2027, 3, 1), 12, date(2028, 2, 29)),   # ends in a leap year
    (date(2028, 3, 1), 12, date(2029, 2, 28)),
    (date(2028, 2, 29), 12, date(2029, 2, 28)),  # no 29 Feb a year later
    (date(2028, 2, 29), 48, date(2032, 2, 28)),
    (date(2027, 1, 31), 1, date(2027, 2, 28)),
    (date(2027, 1, 31), 12, date(2028, 1, 30)),
    (date(2027, 8, 31), 1, date(2027, 9, 30)),
    (date(2027, 2, 1), 1, date(2027, 2, 28)),
    (date(2027, 1, 1), 24, date(2028, 12, 31)),
])
def test_a_term_ends_the_day_before_its_anniversary(start, months, end):
    assert term_end(start, months) == end


@pytest.mark.parametrize('old_end, start, end', [
    (date(2027, 12, 31), date(2028, 1, 1), date(2028, 12, 31)),
    (date(2027, 2, 28), date(2027, 3, 1), date(2028, 2, 29)),
    (date(2028, 2, 28), date(2028, 2, 29), date(2029, 2, 28)),
    (date(2028, 2, 29), date(2028, 3, 1), date(2029, 2, 28)),
    (date(2027, 4, 30), date(2027, 5, 1), date(2028, 4, 30)),
])
def test_a_renewal_follows_without_a_gap_or_an_overlap(api, company, old_end, start, end):
    row = contract(company, 'Active', start_date=date(2026, 1, 1), end_date=old_end)
    response = api.post(f'/api/v1/contracts/{row.pk}/duplicate_for_renewal/')
    assert response.status_code == 201, response.data
    new = Contract.objects.get(pk=response.data['new_contract']['id'])
    assert renewal_start(old_end) == start and (new.start_date, new.end_date) == (start, end)


def test_a_contract_made_from_a_quote_has_the_same_term(company):
    from crm_app.services.quote_conversion import convert_quote_to_contract
    quote = Quote.objects.create(company=company, status='Accepted', currency='USD', valid_from=date(2027, 1, 1),
                                 valid_until=date(2027, 2, 1), total_value=Decimal('100'))
    made = convert_quote_to_contract(quote)[0]
    assert (made.start_date, made.end_date) == (date(2027, 1, 1), date(2027, 12, 31))


# --- 3. the previous contract -------------------------------------------------------------------

def new_contract(company, **extra):
    return {'company': str(company.pk), 'start_date': '2028-01-01', 'end_date': '2028-12-31', 'value': '100.00',
            'currency': 'USD', 'status': 'Draft', **extra}


def test_a_new_contract_is_linked_to_the_one_before(api, company):
    old = contract(company, 'Active')
    response = api.post('/api/v1/contracts/', new_contract(company, renewed_from=str(old.pk)), format='json')
    assert response.status_code == 201, response.data
    new = Contract.objects.get(pk=response.data['id'])
    assert new.renewed_from_id == old.pk
    assert api.patch(f'/api/v1/contracts/{new.pk}/', {'status': 'Active'}, format='json').status_code == 200
    old.refresh_from_db()
    assert old.status == 'Renewed'


def test_the_previous_contract_is_of_the_same_company(api, company):
    other = contract(Company.objects.create(name='Somewhere Else'), 'Active')
    response = api.post('/api/v1/contracts/', new_contract(company, renewed_from=str(other.pk)), format='json')
    assert response.status_code == 400 and 'same company' in str(response.data['renewed_from'])
    mine = contract(company)
    response = api.patch(f'/api/v1/contracts/{mine.pk}/', {'renewed_from': str(other.pk)}, format='json')
    assert response.status_code == 400
    mine.refresh_from_db()
    assert mine.renewed_from_id is None


def test_a_contract_does_not_renew_itself_or_its_own_renewal(api, company):
    first = contract(company, 'Active')
    second = contract(company, renewed_from=first)
    third = contract(company, renewed_from=second)
    for previous in (first, second, third):
        response = api.patch(f'/api/v1/contracts/{first.pk}/', {'renewed_from': str(previous.pk)}, format='json')
        assert response.status_code == 400, previous
        assert 'renewed_from' in response.data


def test_moving_a_linked_contract_to_another_company_is_refused(api, company):
    row = contract(company, renewed_from=contract(company, 'Active'))
    other = Company.objects.create(name='Somewhere Else')
    assert api.patch(f'/api/v1/contracts/{row.pk}/', {'company': str(other.pk)}, format='json').status_code == 400
    cleared = {'company': str(other.pk), 'renewed_from': None}
    assert api.patch(f'/api/v1/contracts/{row.pk}/', cleared, format='json').status_code == 200


def test_an_old_wrong_link_does_not_block_other_edits(api, company):
    row = contract(company, renewed_from=contract(Company.objects.create(name='Somewhere Else')))
    response = api.patch(f'/api/v1/contracts/{row.pk}/', {'notes': 'Called', 'renewed_from': str(row.renewed_from_id)},
                         format='json')
    assert response.status_code == 200, response.data


# --- 4. cancelling an invoice ---------------------------------------------------------------------

@pytest.mark.parametrize('status', ['Draft', 'Sent', 'Overdue'])
def test_an_unpaid_invoice_is_cancelled_and_logged(api, company, status):
    row = invoice(company, status)
    response = api.post(f'/api/v1/invoices/{row.pk}/cancel/')
    assert response.status_code == 200 and response.data['status'] == 'Cancelled'
    row.refresh_from_db()
    assert row.status == 'Cancelled' and not row.is_overdue and row.days_overdue == 0
    log = AuditLog.objects.get(model_name='Invoice', record_id=str(row.pk))
    assert log.changes == {'status': {'old': status, 'new': 'Cancelled'}, 'action': 'Invoice cancelled'}


@pytest.mark.parametrize('status', ['Paid', 'Refunded', 'Cancelled'])
def test_a_paid_refunded_or_cancelled_invoice_is_left_alone(api, company, status):
    row = invoice(company, status, **({'paid_date': date(2027, 1, 3)} if status == 'Paid' else {}))
    before = Invoice.objects.values().get(pk=row.pk)
    response = api.post(f'/api/v1/invoices/{row.pk}/cancel/')
    assert response.status_code == 409 and response.data['code'] == 'not_cancellable'
    assert Invoice.objects.values().get(pk=row.pk) == before
    assert not AuditLog.objects.filter(record_id=str(row.pk)).exists()


@pytest.mark.parametrize('how', ['action', 'patch'])
def test_a_cancelled_invoice_brings_no_revenue_and_is_not_owed(api, company, how):
    linked = contract(company, 'Active')
    response = api.post('/api/v1/invoices/', {
        'company': str(company.pk), 'contract': str(linked.pk), 'invoice_number': 'HK270009', 'status': 'Sent',
        'issue_date': '2027-01-02', 'due_date': '2027-02-01', 'amount': '1200.00', 'tax_amount': '0', 'currency': 'USD',
        'total_amount': '1200.00', 'line_items': [{
            'product_service': 'Soundtrack Your Brand', 'description': 'Music', 'quantity': '1',
            'unit_price': '1200.00', 'tax_rate': '0', 'line_total': '1200.00',
            'service_period_start': '2027-01-01', 'service_period_end': '2027-12-31'}],
    }, format='json')
    assert response.status_code == 201, response.data
    url = f"/api/v1/invoices/{response.data['id']}/"
    schedules = RevenueRecognitionSchedule.objects.filter(invoice_id=response.data['id'])
    assert schedules.filter(status='active').exists()
    if how == 'action':
        assert api.post(f'{url}cancel/').status_code == 200
    else:
        assert api.patch(url, {'status': 'Cancelled'}, format='json').status_code == 200
    assert api.patch(url, {'notes': 'Issued twice'}, format='json').status_code == 200  # a later edit revives nothing
    assert set(schedules.values_list('status', flat=True)) == {'cancelled'}
    row = next(r for r in api.get('/api/v1/contracts/').data['results'] if r['id'] == str(linked.pk))
    detail = api.get(f'/api/v1/contracts/{linked.pk}/').data
    assert Decimal(str(row['outstanding_amount'] or 0)) == Decimal(str(detail['outstanding_amount'] or 0)) == 0


# --- 5. who the mail comes from -------------------------------------------------------------------

def test_the_sender_shown_is_the_sender_used(api, user, company, pdf, mailoutbox):
    shown = api.get('/api/v1/users/mail_sender/').data
    shared = settings.EMAIL_SENDERS['admin']
    assert shown == {'from_email': f"{shared['display']} <{shared['email']}>", 'own_mailbox': False}
    api.post(f'/api/v1/contracts/{contract(company).pk}/send/', TO, format='json')
    assert mailoutbox[0].from_email == shown['from_email']


def test_a_user_with_a_mailbox_sees_their_own_address_and_no_secret(api, user, company, pdf):
    user.smtp_email, user.smtp_password = 'sam@example.test', 'test-only-value'
    user.save()
    response = api.get('/api/v1/users/mail_sender/')
    assert response.data == {'from_email': 'sam@example.test', 'own_mailbox': True}
    with mock.patch('crm_app.services.email_service.EmailMultiAlternatives') as message:
        api.post(f'/api/v1/contracts/{contract(company).pk}/send/', TO, format='json')
    assert message.call_args.kwargs['from_email'] == 'sam@example.test'


# --- 6. active contract value ---------------------------------------------------------------------

def test_a_cancelled_contract_is_not_active_value(api, company):
    contract(company, 'Active', value=Decimal('100'))
    gone = contract(company, 'Active', value=Decimal('900'))
    assert api.patch(f'/api/v1/contracts/{gone.pk}/', {'status': 'Cancelled'}, format='json').status_code == 200
    detail = api.get(f'/api/v1/companies/{company.pk}/').data
    row = next(r for r in api.get('/api/v1/companies/').data['results'] if r['id'] == str(company.pk))
    for data in (detail, row):
        assert Decimal(str(data['total_contract_value'])) == 100
        assert data['active_contracts_count'] == 1
        assert [Decimal(str(v['total'])) for v in data['active_contract_value_by_currency']] == [100]
    stats = api.get('/api/v1/dashboard/stats/').data
    assert stats['active_contracts'] == 1 and Decimal(str(stats['contracts_value'])) == 100

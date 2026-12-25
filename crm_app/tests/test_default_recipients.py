"""Default recipients: a contact whose email setting for that kind of email is off is never chosen.

Four situations per sender: (i) the company has a preferred contact (billing,
primary or decision maker) whose setting is on, (ii) it has one whose setting is
off: nobody, never someone else instead, (iii) it has none, but the other contacts'
settings are on, (iv) none, and every contact's setting is off: nobody.
The last test compares every pair of contacts with the choice made before these rules.
No email is sent by these tests: the resolvers are called directly, and the
senders are only called where they return before building or sending anything.
"""
import pytest

from crm_app.models import Company, Contact
from crm_app.services import recipients
from crm_app.services.email_service import EmailService

FLAGS = ['receives_notifications', 'receives_renewal_emails', 'receives_seasonal_emails', 'receives_payment_emails',
         'receives_quarterly_emails', 'receives_soundtrack_alerts', 'receives_quote_emails',
         'receives_contract_emails', 'receives_invoice_emails']


@pytest.fixture
def company(db):
    return Company.objects.create(name='Example Recipient Hotel', billing_entity='BMAsia Limited')


def contact(company, email, **fields):
    return Contact.objects.create(company=company, name=email.split('@')[0], email=email, **fields)


def all_off():
    return {flag: False for flag in FLAGS}


SENDERS = {
    # name: (resolver, preferred contact fields, kind)
    'invoice': (recipients.invoice_recipients, {'contact_type': 'Billing'}, 'invoice'),
    'receipt': (recipients.receipt_recipients, {}, 'receipt'),
    'quote': (recipients.quote_recipients, {}, 'quote'),
    'contract': (recipients.contract_recipients, {}, 'contract'),
    'manual_renewal': (recipients.manual_renewal_recipients, {'contact_type': 'Decision Maker'}, 'renewal'),
}


@pytest.mark.parametrize('name', sorted(SENDERS))
def test_preferred_contact_is_chosen_when_its_setting_is_on(company, name):
    resolver, preferred, _ = SENDERS[name]
    contact(company, 'billing@example.test', **preferred)
    contact(company, 'other@example.test')
    expected = ['billing@example.test'] if preferred else ['billing@example.test', 'other@example.test']
    assert sorted(resolver(company)) == sorted(expected)


@pytest.mark.parametrize('name', sorted(SENDERS))
def test_without_a_preferred_contact_the_contacts_with_the_setting_on_are_chosen(company, name):
    resolver, _, _ = SENDERS[name]
    contact(company, 'a@example.test')
    contact(company, 'b@example.test')
    assert sorted(resolver(company)) == ['a@example.test', 'b@example.test']


@pytest.mark.parametrize('name', sorted(SENDERS))
def test_a_contact_with_the_setting_off_is_never_a_fallback(company, name):
    resolver, preferred, _ = SENDERS[name]
    contact(company, 'off@example.test', **all_off())
    assert resolver(company) == []
    contact(company, 'on@example.test')
    assert resolver(company) == ['on@example.test']


@pytest.mark.parametrize('name', sorted(SENDERS))
def test_a_preferred_contact_with_the_setting_off_is_not_replaced(company, name):
    resolver, preferred, _ = SENDERS[name]
    if not preferred:
        pytest.skip('no preferred contact for this sender')
    off = contact(company, 'preferred-off@example.test', **preferred, **all_off())
    contact(company, 'other@example.test')
    assert resolver(company) == []
    contact(company, 'preferred-on@example.test', **preferred)
    assert resolver(company) == ['preferred-on@example.test']
    Contact.objects.filter(company=company, contact_type=off.contact_type).update(is_active=False)
    assert resolver(company) == ['other@example.test']  # no preferred contact left


def test_the_refusal_names_the_billing_contact_when_that_is_the_reason(company):
    contact(company, 'other@example.test', receives_invoice_emails=False)
    assert str(recipients.no_recipient_message(company, 'invoice')).startswith('No contact of Example')
    contact(company, 'billing@example.test', contact_type='Billing', receives_invoice_emails=False)
    message = recipients.no_recipient_message(company, 'invoice')
    assert str(message) == 'No billing contact of Example Recipient Hotel is set to receive invoice emails.'
    assert message.body()['code'] == 'no_recipient'
    assert str(recipients.no_recipient_message(company, 'receipt')).startswith('No contact of Example')


def test_the_refusal_says_when_the_address_is_what_is_missing(company):
    """A billing contact without an address stops the default; the reason is the address, not the setting."""
    name = 'Example Recipient Hotel'
    contact(company, 'other@example.test')
    blank = contact(company, '', contact_type='Billing')
    assert recipients.invoice_recipients(company) == []
    assert recipients.no_recipient_message(company, 'invoice') == f'No billing contact of {name} has an email address.'
    contact(company, 'second@example.test', contact_type='Billing', receives_invoice_emails=False)
    assert recipients.no_recipient_message(company, 'invoice') == (
        f'No billing contact of {name} with invoice emails switched on has an email address.')
    Contact.objects.filter(pk=blank.pk).update(receives_invoice_emails=False)
    assert recipients.no_recipient_message(company, 'invoice') == (
        f'No billing contact of {name} is set to receive invoice emails.')
    Contact.objects.filter(company=company).exclude(pk=blank.pk).delete()
    assert recipients.no_recipient_message(company, 'quote') == f'No contact of {name} has an email address.'


def test_a_company_without_contacts_gets_the_plain_reason(company):
    assert recipients.no_recipient_message(company, 'invoice') == (
        'No contact of Example Recipient Hotel is set to receive invoice emails.')


@pytest.mark.parametrize('stored', ['invoice reminders', {'invoice': True}, 7, None])
def test_only_a_list_of_notification_types_counts(company, stored):
    odd = Contact(company=company, contact_type='Other', notification_types=stored)
    assert recipients._wants(odd, 'invoice') is False
    odd.notification_types = ['invoice']
    assert recipients._wants(odd, 'invoice') is True


def test_inactive_contacts_are_never_chosen(company):
    contact(company, 'gone@example.test', is_active=False)
    assert recipients.invoice_recipients(company) == []


@pytest.mark.parametrize('sender, record', [
    ('send_invoice_email', 'invoice'), ('send_receipt_email', 'invoice'),
    ('send_quote_email', 'quote'), ('send_contract_email', 'contract'),
    ('send_manual_renewal_reminder', 'contract'),
])
def test_senders_report_a_clear_no_recipient_message_and_send_nothing(company, sender, record, monkeypatch):
    from datetime import date
    from decimal import Decimal

    from django.core import mail

    from crm_app.models import Contract, Invoice, Quote

    contact(company, 'off@example.test', **all_off())
    if record == 'invoice':
        obj = Invoice.objects.create(company=company, invoice_number='INV-RECIP-1', amount=Decimal('10'),
                                     total_amount=Decimal('10'), issue_date=date(2026, 11, 1),
                                     due_date=date(2026, 12, 1), receipt_number='RC-RECIP-1')
    elif record == 'quote':
        obj = Quote.objects.create(company=company, quote_number='QT-RECIP-1', valid_from=date(2026, 11, 1),
                                   valid_until=date(2026, 12, 1))
    else:
        obj = Contract.objects.create(company=company, contract_number='CT-RECIP-1', status='Active',
                                      start_date=date(2026, 1, 1), end_date=date(2026, 12, 31),
                                      value=Decimal('10'), currency='THB')
    ok, message = getattr(EmailService(), sender)(obj.pk)
    assert ok is False
    assert 'No contact of Example Recipient Hotel is set to receive' in message
    assert mail.outbox == []


# ------------------------------------------------------------------ automated senders (suspended crons)


@pytest.mark.parametrize('resolver, preferred, flag', [
    (recipients.renewal_reminder_contacts, {'contact_type': 'Primary'}, 'receives_renewal_emails'),
    (recipients.payment_reminder_contacts, {'contact_type': 'Billing'}, 'receives_payment_emails'),
    (recipients.quarterly_checkin_contacts, {'contact_type': 'Primary'}, 'receives_quarterly_emails'),
])
def test_reminders_need_the_setting_and_the_master_switch(company, resolver, preferred, flag):
    chosen = contact(company, 'chosen@example.test', **preferred)
    contact(company, 'flag-off@example.test', **preferred, **{flag: False})
    contact(company, 'master-off@example.test', **preferred, receives_notifications=False)
    contact(company, 'unsubscribed@example.test', **preferred, unsubscribed=True)
    contact(company, 'not-preferred@example.test')
    assert resolver(company) == [chosen]


@pytest.mark.parametrize('kind, flag', [('quote', 'receives_quote_emails'), ('contract', 'receives_contract_emails')])
def test_followups_go_to_the_first_contact_or_to_nobody(company, kind, flag):
    first = contact(company, 'a@example.test')
    contact(company, 'b@example.test')
    assert recipients.followup_contact(company, kind) == first
    Contact.objects.filter(pk=first.pk).update(**{flag: False})
    assert recipients.followup_contact(company, kind) is None


def test_prospect_enrolment_never_moves_to_another_contact(company):
    primary = contact(company, 'primary@example.test', is_primary=True, receives_notifications=False)
    other = contact(company, 'other@example.test')
    everyone = Contact.objects.filter(company=company)
    assert recipients.prospect_contact(everyone) is None
    assert recipients.prospect_contact(everyone, named=other) == other
    Contact.objects.filter(pk=primary.pk).update(receives_notifications=True, unsubscribed=True)
    assert recipients.prospect_contact(everyone) is None
    Contact.objects.filter(pk=primary.pk).update(unsubscribed=False)
    assert recipients.prospect_contact(everyone) == primary
    Contact.objects.filter(pk=primary.pk).update(is_active=False)
    assert recipients.prospect_contact(everyone) == other


@pytest.mark.parametrize('fields, reason', [
    ({'receives_notifications': False}, 'email switched off'),
    ({'unsubscribed': True}, 'unsubscribed'),
    ({'email': ''}, 'no email address'),
])
def test_a_skipped_enrolment_is_logged_by_id_only(company, caplog, fields, reason):
    primary = contact(company, 'primary@example.test', is_primary=True)
    everyone = Contact.objects.filter(company=company)
    with caplog.at_level('INFO', logger='crm_app.services.recipients'):
        assert recipients.prospect_contact(everyone) == primary
        assert caplog.messages == []
        Contact.objects.filter(pk=primary.pk).update(**fields)
        assert recipients.prospect_contact(everyone) is None
    assert caplog.messages == [f'Prospect enrolment skipped contact {primary.pk} of company {company.pk}: {reason}']


# ------------------------------------------------------------------ live effects named in the PR


def test_mark_paid_says_why_the_receipt_was_not_emailed(company, caplog):
    """Mark as paid with "email receipt" reads the invoice setting; nobody set means a clear reason, not an error."""
    from datetime import date
    from decimal import Decimal

    from django.core import mail
    from rest_framework.test import APIClient

    from crm_app.models import Invoice, User

    contact(company, 'accounts@example.test', contact_type='Billing', receives_invoice_emails=False)
    invoice = Invoice.objects.create(company=company, invoice_number='INV-RECIP-2', status='Sent',
                                     amount=Decimal('10'), total_amount=Decimal('10'), currency='THB',
                                     issue_date=date(2026, 11, 1), due_date=date(2026, 12, 1))
    operator = User.objects.create_user(username='recipient-tester', email='recipient-tester@example.test',
                                        password='test-only-password', role='Admin', is_active=True)
    client = APIClient()
    client.force_authenticate(user=operator)
    with caplog.at_level('ERROR'):
        response = client.post(f'/api/v1/invoices/{invoice.pk}/mark_paid/',
                               {'paid_date': '2026-11-10', 'send_receipt': True}, format='json')
    assert response.status_code == 200
    assert response.data['receipt_email_status'] == 'failed: ' + recipients.no_recipient_message(company, 'receipt')
    assert mail.outbox == []
    assert not [r for r in caplog.records if 'Receipt email failed' in r.getMessage()]
    invoice.refresh_from_db()
    assert invoice.status == 'Paid'


def test_contact_types_set_off_by_the_0084_migration_lose_the_invoice_default(company):
    """Migration 0084 switched invoices off for Decision Maker and Technical contacts, and quotes and contracts
    off for Billing and Technical contacts; a company with only such contacts has no default for those kinds."""
    decision_maker = contact(company, 'owner@example.test', contact_type='Decision Maker',
                             receives_invoice_emails=False)
    contact(company, 'it@example.test', contact_type='Technical', receives_invoice_emails=False,
            receives_quote_emails=False, receives_contract_emails=False)
    assert recipients.invoice_recipients(company) == []
    assert recipients.receipt_recipients(company) == []
    assert recipients.quote_recipients(company) == [decision_maker.email]
    billing = contact(company, 'billing@example.test', contact_type='Billing', receives_quote_emails=False,
                      receives_contract_emails=False)
    assert recipients.invoice_recipients(company) == [billing.email]
    assert recipients.contract_recipients(company) == [decision_maker.email]


def test_a_contact_created_from_a_proposal_receives_nothing_by_default(company):
    new = contact(company, 'ap@lookalike.example.net', is_primary=False, **all_off())
    for resolver, _, _ in SENDERS.values():
        assert new.email not in resolver(company)
    assert recipients.renewal_reminder_contacts(company) == []
    assert recipients.payment_reminder_contacts(company) == []
    assert recipients.followup_contact(company, 'quote') is None
    assert recipients.prospect_contact(Contact.objects.filter(company=company)) is None


# ------------------------------------------------------------------ nobody new, for any pair of contacts


def _before(contacts):
    """Who each sender chose before contact settings were honoured (main at 5dee448), as a set of ids."""
    active = [c for c in contacts if c.is_active and c.email is not None]
    automated = [c for c in contacts if c.is_active and c.receives_notifications and not c.unsubscribed]

    def ids(rows):
        return {c.pk for c in rows}

    def typed(rows, wants, *types):
        return [c for c in rows if c.contact_type in types or wants in c.notification_types]

    primary = [c for c in contacts if c.is_active and c.is_primary]
    return {
        'quote': ids(active), 'contract': ids(active),
        'invoice': ids(typed(active, 'invoice', 'Billing') or active),
        'receipt': ids([c for c in active if c.receives_invoice_emails or c.contact_type == 'Billing'] or active),
        'manual_renewal': ids(typed(active, 'renewal', 'Primary', 'Decision Maker') or active),
        'renewal_reminder': ids(typed(automated, 'renewal', 'Primary', 'Decision Maker')),
        'payment_reminder': ids(typed(automated, 'payment', 'Billing')),
        'quarterly': ids(typed(automated, 'quarterly', 'Primary')),
        'quote_followup': ids(automated[:1]), 'contract_followup': ids(active[:1]),
        'prospect': ids(primary[:1] or [c for c in active if c.email][:1]),
    }


def _after(company, everyone):
    by_email = {c.email: c.pk for c in everyone}

    def ids(rows):
        return {row.pk for row in rows if row is not None}

    found = {name: {by_email[e] for e in resolver(company)} for name, (resolver, _, _) in SENDERS.items()}
    found.update(
        renewal_reminder=ids(recipients.renewal_reminder_contacts(company)),
        payment_reminder=ids(recipients.payment_reminder_contacts(company)),
        quarterly=ids(recipients.quarterly_checkin_contacts(company)),
        quote_followup=ids([recipients.followup_contact(company, 'quote')]),
        contract_followup=ids([recipients.followup_contact(company, 'contract')]),
        prospect=ids([recipients.prospect_contact(Contact.objects.filter(company=company))]),
    )
    return found


def test_no_email_type_ever_reaches_someone_who_was_not_mailed_before(company):
    from itertools import combinations_with_replacement, product

    on_off = (True, False)
    states = [{'contact_type': kind.split('+')[0], 'is_primary': kind == 'Primary', 'is_active': active,
               'notification_types': ['invoice', 'renewal', 'payment', 'quarterly'] if '+' in kind else [],
               'unsubscribed': not master, 'receives_notifications': master,
               **{flag: setting for flag in FLAGS if flag != 'receives_notifications'}}
              for kind, setting, master, active in product(
                  ('Primary', 'Billing', 'Decision Maker', 'Technical', 'Technical+types'), on_off, on_off, on_off)]
    pairs = 0
    for first, second in combinations_with_replacement(states, 2):
        Contact.objects.filter(company=company).delete()
        contact(company, 'a@example.test', **first)
        contact(company, 'b@example.test', **second)
        everyone = list(company.contacts.all())
        before, after = _before(everyone), _after(company, everyone)
        assert set(before) == set(after)
        for sender in before:
            assert after[sender] <= before[sender], (sender, first, second)
        pairs += 1
    assert pairs == 820

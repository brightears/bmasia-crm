"""What never reaches the model, what a person has to look at, and what is blanked."""
import json

import pytest
from django.test import override_settings

from agent_inbox.models import Activity
from case_routing.models import CaseEvidence, RoutedCase
from crm_app.models import Company, Contact, EmailLog
from mail_capture.models import CaptureMailbox, CaptureRule, CompanyDomain, MailConversation, MailMatch
from mail_to_crm import runner
from mail_to_crm.blanking import REMOVED, blank, visible
from mail_to_crm.models import MailReadState
from mail_to_crm.tests.conftest import MAILBOX, OURS
from mail_to_crm.tests.fake import FakeModel, NoModel, answer, case, contact_change, new_contact, note

PLAIN = 'The music in the lobby has stopped.'


def state_after(model=None):
    runner.run(model or NoModel())
    row = MailReadState.objects.get()
    return row.status, row.reason


# ------------------------------------------------------------------ never read


def test_a_never_listed_mailbox_keeps_the_message_out_even_with_another_copy(ready, mail, mailbox):
    owner = CaptureMailbox.objects.create(email=f'owner@{OURS}', enabled=True, body_mode='body')
    mail(PLAIN, copies=(mailbox, owner))
    assert state_after() == ('skipped', 'never_mailbox')


@pytest.mark.parametrize('kind, value, action', [
    ('address', 'ann.sample@riverside.example.com', 'skip'), ('domain', 'riverside.example.com', 'private'),
    ('domain', 'riverside.example.com', 'headers_only')])
def test_never_rules(ready, mail, kind, value, action):
    mail(PLAIN)
    CaptureRule.objects.create(kind=kind, value=value, action=action)
    assert state_after() == ('skipped', 'never_rule')


@pytest.mark.parametrize('key', ['private', 'headers_only'])
def test_private_labels(ready, mail, mailbox, key):
    mailbox.enforced_label_ids = {key: ['Label_7']}
    mailbox.save()
    mail(PLAIN, labels=('INBOX', 'Label_7'))
    assert state_after() == ('skipped', 'private_label')


@pytest.mark.parametrize('why', ['not_listed', 'disabled', 'headers', 'promotions', 'nothing_listed'])
def test_only_allowed_mailboxes_are_read(ready, mail, mailbox, why):
    mail(PLAIN, labels=('CATEGORY_PROMOTIONS',) if why == 'promotions' else ('INBOX',))
    if why == 'disabled':
        CaptureMailbox.objects.update(enabled=False)
    if why == 'headers':
        CaptureMailbox.objects.update(body_mode='headers')
    if why == 'nothing_listed':
        with override_settings(MAIL_TO_CRM_MAILBOXES=[]):
            assert runner.candidates() == []
            with pytest.raises(runner.NotReady):
                runner.run(NoModel())
        return
    with override_settings(MAIL_TO_CRM_MAILBOXES=[f'other@{OURS}'] if why == 'not_listed' else [MAILBOX]):
        runner.run(NoModel())
    # A label can be taken off again, so that one is looked at again; the others are not even looked up.
    stored = list(MailReadState.objects.values_list('status', 'reason'))
    assert stored == ([('skipped', 'mailbox_not_allowed')] if why == 'promotions' else [])


@pytest.mark.parametrize('fields, reason', [
    ({'sender': f'boss@{OURS}', 'to': (MAILBOX,), 'direction': 'outbound'}, 'internal'),
    ({'sender': 'no-reply@riverside.example.com'}, 'automated'),
    ({'sender': 'mailer-daemon@riverside.example.com'}, 'automated'),
    ({'sender': 'newsletter@riverside.example.com'}, 'automated'),
    ({'subject': 'Automatic reply: Music'}, 'automated'),
    ({'subject': 'Out of office'}, 'automated'),
    ({'subject': 'Undeliverable: Music'}, 'automated'),
    ({'body': 'Our spring offers.\nClick here to unsubscribe.'}, 'automated'),
    ({'body': 'Our spring offers.\nUnsubscribe'}, 'automated'),
    ({'subject': 'Salary for March'}, 'confidential'),
    ({'subject': 'HR question'}, 'confidential'),
    ({'subject': 'Shareholder meeting'}, 'confidential'),
    ({'subject': 'Bank statement March'}, 'confidential'),
    ({'subject': 'Your password'}, 'confidential'),
    ({'subject': 'เงินเดือน'}, 'confidential'),
    ({'body': 'About my salary: can we talk?'}, 'confidential'),
    ({'body': 'Here is the employment contract.'}, 'confidential'),
])
def test_internal_automated_and_confidential_mail(ready, mail, fields, reason):
    mail(**{'body': PLAIN, **fields})
    assert state_after() == ('skipped', reason)


def test_mail_the_crm_sent_itself(ready, mail, company):
    log = EmailLog.objects.create(company=company, to_email='ann.sample@riverside.example.com', subject='x', body_html='x')
    mail(PLAIN, email_log=log, direction='outbound', sender=MAILBOX, to=('ann.sample@riverside.example.com',))
    assert state_after() == ('skipped', 'sent_by_crm')


@pytest.mark.parametrize('fields', [{'subject': 'Need 24 hr support'}, {'body': 'The password is not working.'}])
def test_ordinary_mail_is_not_skipped_by_mistake(ready, mail, fields):
    mail(**{'body': PLAIN, **fields})
    assert state_after(FakeModel()) == ('done', 'no_findings')


@pytest.mark.parametrize('body, topic', [
    ('We want to unsubscribe from the service at the end of May.', 'renewal'),
    ('Please change the bank transfer date of the invoice.', 'finance')])
def test_mail_that_sounds_like_a_newsletter_or_the_bank_reaches_somebody(ready, mail, body, topic):
    mail(body)
    assert state_after(FakeModel())[0] == 'done'
    assert RoutedCase.objects.get().topic == topic


# ------------------------------------------------------------------ for a person


def test_a_mail_without_a_clear_company_creates_nothing_and_is_listed(ready, mail):
    mail(PLAIN, matched=())
    assert state_after() == ('for_person', 'no_company')


def test_a_mail_matched_to_two_companies(ready, mail, company):
    mail(PLAIN, matched=(company, Company.objects.create(name='Example Garden Hotel')))
    assert state_after() == ('for_person', 'several_companies')


def test_people_of_two_companies_on_one_mail(ready, mail):
    other = Company.objects.create(name='Example Garden Hotel')
    Contact.objects.create(company=other, name='Dora Model', email='dora.model@garden.example.com')
    mail(PLAIN, to=(MAILBOX, 'dora.model@garden.example.com'))
    assert state_after() == ('for_person', 'several_companies')


@pytest.mark.parametrize('body, status', [
    ('Please cancel the service at Example Garden Hotel.', 'for_person'),
    ('Please cancel the service at Example Riverside Hotel Annex.', 'for_person'),
    ('Please call us at Example Riverside Hotel, part of Example Holiday Group.', 'done'),
    ('The example garden hotels are nice.', 'done'),
])
def test_a_mail_that_names_another_company(ready, mail, company, body, status):
    group = Company.objects.create(name='Example Holiday Group')
    company.parent_company = group
    company.save()
    Company.objects.create(name='Example Garden Hotel')
    Company.objects.create(name='Example Riverside Hotel Annex')
    mail(body)
    model = NoModel() if status == 'for_person' else FakeModel()
    assert state_after(model) == (status, 'several_companies' if status == 'for_person' else 'no_findings')


def test_a_mixed_or_ambiguous_thread_and_an_open_or_refused_match(ready, mail, company):
    message = mail(PLAIN)
    for field, value in (('is_mixed', True), ('link_state', 'ambiguous')):
        MailConversation.objects.update(is_mixed=False, link_state='auto')
        MailConversation.objects.update(**{field: value})
        assert state_after() == ('for_person', 'several_companies')
    MailConversation.objects.update(is_mixed=False, link_state='auto')
    MailMatch.objects.update(status='rejected')
    assert state_after() == ('for_person', 'company_not_certain')
    MailMatch.objects.update(status='auto')
    other = Company.objects.create(name='Example Garden Hotel')
    proposed = MailMatch.objects.create(message=message, target_type='company', target_id=str(other.pk),
                                        method='doc_number', confidence='low', status='proposed')
    assert state_after() == ('for_person', 'company_not_certain')
    # a person refuses the second company: now it is clear, and the mail is read
    proposed.status = 'rejected'
    proposed.save()
    assert state_after(FakeModel()) == ('done', 'no_findings')


@pytest.mark.parametrize('fields, reason', [
    ({'direction': 'claimed_internal', 'sender': f'boss@{OURS}', 'to': ('ann.sample@riverside.example.com',)}, 'sender_not_certain'),
    ({'message_id_synthetic': True}, 'no_message_id'),
    ({'body': 'Long. ' * 4000}, 'too_long'),
])
def test_other_mail_for_a_person(ready, mail, fields, reason):
    mail(**{'body': PLAIN, **fields})
    assert state_after() == ('for_person', reason)


def test_waiting_mail_is_counted_once_and_read_once_it_is_clear(ready, mail, company):
    message = mail(PLAIN, matched=())
    assert runner.run(NoModel()).messages_for_person == 1
    assert runner.run(NoModel()).messages_for_person == 0
    MailMatch.objects.create(message=message, target_type='company', target_id=str(company.pk), method='manual',
                             confidence='high', status='confirmed')
    assert runner.run(FakeModel()).messages_done == 1


def test_an_unknown_sender_can_open_a_case_but_change_nothing(ready, mail, ann):
    """For example matched by an invoice number that somebody quotes."""
    body = 'Our invoice is wrong. My number is +66 2 111 2222. We have ten rooms. New here: Eve Dummy, eve@elsewhere.example.com.'
    mail(body, sender='stranger@elsewhere.example.com', sender_name='Stranger')
    run = runner.run(FakeModel(answer(
        contact_changes=[contact_change('mobile', '+66 2 111 2222', 'My number is +66 2 111 2222.')],
        new_contacts=[new_contact('Eve Dummy', 'eve@elsewhere.example.com', 'New here: Eve Dummy, eve@elsewhere.example.com.')],
        notes=[note('Ten rooms.', 'We have ten rooms.')],
        cases=[case('finance', 'The invoice is wrong.', 'Our invoice is wrong.')])))
    assert run.changes_applied == run.changes_waiting == 0 and run.cases_opened == 1
    assert 'The sender is not known in the CRM' in CaseEvidence.objects.get().summary


@pytest.mark.parametrize('domain, known', [('riverside.example.com', True), ('freemail.example.com', False), ('spa.example.com', True)])
def test_who_counts_as_known(ready, mail, ann, company, domain, known):
    from mail_to_crm.screening import is_known_sender
    CompanyDomain.objects.create(company=company, domain='spa.example.com')
    Contact.objects.create(company=company, name='Fay Test', email='fay.test@freemail.example.com')
    with override_settings(CAPTURE_EXTRA_FREEMAIL_DOMAINS=['freemail.example.com']):
        assert is_known_sender(mail(PLAIN, sender=f'colleague@{domain}'), company) is known


# ------------------------------------------------------------------ blanking


@pytest.mark.parametrize('text, secret', [
    ('Password: Blue Horse 22', 'Blue Horse 22'),
    ('Password:\nBlueHorse', 'BlueHorse'),
    ('The Wi-Fi password for the bar is BlueHorse. Thanks', 'BlueHorse'),
    ('the pw is blue', 'blue'),
    ('user: hotel, pass: blue', 'blue'),
    ('We changed the password to Blue22 today', 'Blue22'),
    ('password Blue22 works again', 'Blue22'),
    ('the password “blue horse” works', 'blue horse'),
    ('Blue22 is the new password', 'Blue22'),
    ('Password | Blue22', 'Blue22'),
    ('PIN code 4711', '4711'),
    ('Your verification code is 482913.', '482913'),
    ('The door code: 4711#', '4711'),
    ('รหัสผ่าน: blue22', 'blue22'),
    ('รหัสผ่านคือ blue22', 'blue22'),
    ('TeamViewer ID 123 456 789', '123 456 789'),
    ('Please use AnyDesk:\n987 654 321\nk3j2h1', '987 654 321'),
    ('Please use AnyDesk:\n987 654 321\nk3j2h1', 'k3j2h1'),
    ('Card 4111 1111 1111 1111, thanks', '4111 1111 1111 1111'),
    ('IBAN DE89 3704 0044 0532 0130 00', '0532'),
    ('Account number: 123-4-56789-0', '56789'),
    ('เลขที่บัญชี 123-4-56789-0', '56789'),
    ('Passport no. AB1234567', '1234567'),
    ('https://user:blue22@files.example.com/x', 'blue22'),
    ('https://files.example.com/x?id=1&access_token=blue22', 'blue22'),
    ('key sk-invented-0123456789abcdef', '0123456789abcdef'),
    ('-----BEGIN PRIVATE KEY-----\nABCDEF\n-----END PRIVATE KEY-----', 'ABCDEF'),
    ('eyJhbGciOiJub25l.eyJhIjoxfQ.c2ln', 'eyJhIjoxfQ'),
    ('Pass\u200bword: blue22', 'blue22'),
])
def test_secrets_are_blanked(text, secret):
    cleaned = blank(visible(text))
    assert secret not in cleaned and REMOVED in cleaned


@pytest.mark.parametrize('text', [
    'The password is not working since Monday.',
    'My new number is +66 2 111 2222 or 02 111 2222.',
    'Invoice INV-2099-0001 of 12 January 2099, 3 zones, 10.30 am.',
    'The account is fine and the passage on page 12 is clear.',
    'Zone "Lobby" in https://player.example.com/zones?id=12 is offline.',
])
def test_ordinary_text_stays(text):
    assert blank(visible(text)) == text


def test_secrets_reach_neither_the_model_nor_the_database(ready, mail):
    from django.apps import apps
    mail('The player is offline. TeamViewer 123 456 789, password: Blue22\nPlease connect.')
    model = FakeModel(answer(cases=[
        case('technical', 'The player is offline.', 'The player is offline.'),
        case('technical', 'Connect.', f'TeamViewer {REMOVED}, password: {REMOVED}')]))
    run = runner.run(model)
    assert run.cases_opened == 1 and run.codes['dropped_quote_has_removed_text'] == 1
    assert '123 456 789' not in model.seen[0] and 'Blue22' not in model.seen[0]
    assert REMOVED in Activity.objects.get().body
    for table in apps.get_models():
        if table._meta.app_label in ('agent_inbox', 'case_routing', 'crm_app', 'mail_to_crm') and table._meta.managed:
            for row in table.objects.values():
                assert 'Blue22' not in str(row), table


def test_the_model_sees_labels_and_no_ids(ready, mail, company, ann, deal):
    message = mail(PLAIN)
    model = FakeModel()
    runner.run(model)
    given = json.loads(model.seen[0])
    assert given['contacts'] == [{'label': 'c1', 'name': 'Ann Sample', 'title': 'Manager'}]
    assert given['open_deals'][0]['label'] == 'd1'
    for row in (company, ann, deal, message):
        assert str(row.pk) not in model.seen[0]

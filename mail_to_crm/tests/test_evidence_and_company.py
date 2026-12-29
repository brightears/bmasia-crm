"""Who a mail comes from, whose words it holds, and which company it is about."""
import pytest
from django.test import override_settings

from agent_inbox.models import ChangeProposal
from case_routing.models import CaseEvidence
from crm_app.models import Company, Contact
from mail_capture.models import CompanyDomain
from mail_to_crm import conf, runner
from mail_to_crm.models import MailReadState
from mail_to_crm.tests.conftest import ANN, MAILBOX
from mail_to_crm.tests.fake import FakeModel, NoModel, answer, case, contact_change, new_contact

PLAIN = 'The music in the lobby has stopped.'
PHONE = 'My new direct number is +66 2 111 2222.'


def state_after(model=None):
    runner.run(model or NoModel())
    row = MailReadState.objects.get()
    return row.status, row.reason


# ------------------------------------------------------------------ the sender


@pytest.mark.parametrize('passed, proven', [
    (['riverside.example.com'], True), (['mail.riverside.example.com'], True),
    ([], False), (None, False), (['attacker.example.com'], False), (['com'], False),
    (['notriverside.example.com'], False),
])
def test_without_a_signature_of_the_senders_domain_nothing_is_automatic(ready, mail, ann, passed, proven):
    mail(f'{PHONE}\n{PLAIN}', dkim_pass_domains=passed)
    run = runner.run(FakeModel(answer(contact_changes=[contact_change('mobile', '+66 2 111 2222', PHONE)],
                                      cases=[case('technical', 'Music stopped.', PLAIN)])))
    ann.refresh_from_db()
    assert (run.changes_applied, run.changes_waiting, bool(ann.mobile)) == ((1, 0, True) if proven else (0, 1, False))
    assert run.cases_opened == 1
    assert ('not proven' in CaseEvidence.objects.get().summary) is not proven
    if not proven:
        assert 'not proven' in ChangeProposal.objects.get().wait_detail


def test_our_own_sent_mail_needs_no_signature(ready, mail, deal):
    from mail_to_crm.tests.fake import deal_step
    mail('Attached is the quotation.', sender=MAILBOX, to=(ANN,), direction='outbound')
    run = runner.run(FakeModel(answer(deal_steps=[deal_step('Attached is the quotation.', 'Quotation Sent')])))
    assert run.changes_applied == 1


def test_a_new_contact_at_another_domain_waits(ready, mail, company):
    quote = 'Please write to Eve Dummy, eve@elsewhere.example.com, from now on.'
    mail(quote)
    run = runner.run(FakeModel(answer(new_contacts=[new_contact('Eve Dummy', 'eve@elsewhere.example.com', quote)])))
    assert (run.changes_applied, run.changes_waiting) == (0, 1)
    assert Contact.objects.filter(name='Eve Dummy').count() == 0


@pytest.mark.parametrize('numbers', [[], [''], ['+66 2']])
def test_without_our_own_phone_numbers_it_does_not_start(ready, numbers):
    with override_settings(AGENT_INBOX_OWN_PHONE_NUMBERS=numbers):
        assert any('AGENT_INBOX_OWN_PHONE_NUMBERS' in text for text in conf.problems())
        with pytest.raises(runner.NotReady):
            runner.run(NoModel())


# ------------------------------------------------------------------ the company


@pytest.mark.parametrize('name, body, listed', [
    ('Seaview', 'Please cancel the service at Seaview.', True),                        # one telling word
    ('Seaview Hotel & Spa', 'please cancel the service at seaview', True),
    ('Zuma', 'The same goes for Zuma.', True), ('Zuma', 'zuma is a word here.', False),  # short: as a name only
    ('Hotel Placeholder Bay', 'Please cancel Placeholder Bay.', True),                 # without what it is
    ('The Placeholder Bay Resort Co., Ltd.', 'It is about Placeholder Bay too.', True),
    ('W Hotel', 'It is about W Hotel too.', True), ('W Hotel', 'It is about the hotel too.', False),
    ('โรงแรมตัวอย่างทะเล', 'ขอยกเลิกที่โรงแรมตัวอย่างทะเลค่ะ', True),
    ('Garden', 'The garden is quiet. Garden doors open.', False),                       # an everyday word
    ('Riverside', 'All good at Riverside.', False),                                     # a part of our own name
    ('Riverside Bar', 'All good at Riverside Bar.', True),
])
def test_names_of_other_companies(ready, mail, name, body, listed):
    Company.objects.create(name=name)
    mail(body)
    expected = ('for_person', 'several_companies') if listed else ('done', 'no_findings')
    assert state_after(NoModel() if listed else FakeModel()) == expected


def test_the_legal_name_counts_too(ready, mail):
    Company.objects.create(name='Garden', legal_entity_name='Specimen Leisure Co., Ltd.')
    mail('The invoice is for Specimen Leisure.')
    assert state_after() == ('for_person', 'several_companies')


@pytest.mark.parametrize('how', ['contact', 'domain'])
@pytest.mark.parametrize('where', ['text', 'copied'])
def test_an_address_of_another_company(ready, mail, company, how, where):
    other = Company.objects.create(name='Garden')
    if how == 'contact':
        Contact.objects.create(company=other, name='Dora Model', email='dora.model@garden.example.com')
    else:
        CompanyDomain.objects.create(company=other, domain='garden.example.com')
    if where == 'text':
        mail('Please ask zoe@garden.example.com about it.')
    else:
        mail(PLAIN, to=(MAILBOX, 'zoe@garden.example.com'))
    assert state_after() == ('for_person', 'several_companies')


def test_addresses_that_say_nothing(ready, mail, company):
    other = Company.objects.create(name='Garden')
    Contact.objects.create(company=other, name='Dora Model', email='dora.model@freemail.example.com')
    Contact.objects.create(company=other, name='Gus Model', email='gus.model@riverside.example.com')  # one domain, two companies
    mail('Write to fay@freemail.example.com, ben@riverside.example.com, us@office.example.com or x@unknown.example.com.')
    with override_settings(CAPTURE_EXTRA_FREEMAIL_DOMAINS=['freemail.example.com']):
        assert state_after(FakeModel()) == ('done', 'no_findings')


@pytest.mark.parametrize('fields', [
    {'subject': 'Fwd: Music'}, {'subject': 'WG: Musik'}, {'subject': 'ส่งต่อ: เพลง'},
    {'body': 'FYI\n\n---------- Forwarded message ---------'}, {'body': 'Zur Info\n---------- Weitergeleitete Nachricht ---------'},
])
def test_a_forwarded_mail_goes_to_a_person(ready, mail, fields):
    mail(**{'body': PLAIN, **fields})
    assert state_after() == ('for_person', 'forwarded')


def test_an_answer_to_a_forwarded_mail_is_read(ready, mail):
    mail(PLAIN, subject='RE: FW: Music')
    assert state_after(FakeModel()) == ('done', 'no_findings')

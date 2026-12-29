"""Wording and markup that the first rules got wrong: slow or odd input, private and ordinary mail, secrets, a model's "no"."""
import subprocess
import sys

import pytest

from agent_inbox.models import ChangeProposal
from agent_inbox.policy import CLICK_BECAUSE_MAX
from agent_inbox.serializers import ChangeProposalSerializer
from case_routing.models import CaseEvidence, RoutedCase
from crm_app.models import Contact
from mail_capture.parse import FLAG_BODY_LEFT_OUT, FLAG_BODY_QUOTED_FIRST, FLAG_BODY_UNCLEAR
from mail_to_crm import reading, runner, screening
from mail_to_crm.blanking import REMOVED, blank, blank_under, visible
from mail_to_crm.models import MailReadState
from mail_to_crm.tests.fake import FakeModel, NoModel, about, answer, case, contact_change, deal_step, new_contact

MOBILE = 'My mobile is +66 2 111 2222.'


def state_after(model=None):
    runner.run(model or NoModel())
    row = MailReadState.objects.get()
    return row.status, row.reason


def reasons():
    return [ChangeProposalSerializer(row).data['wait_detail'] for row in ChangeProposal.objects.all()]


# ------------------------------------------------------------------ slow and odd input


SLOW = {
    'label and blanks': "''.join(word + ' ' * 60000 + 'x' for word in ('user', 'password', 'login', 'wifi', '\u0e23\u0e2b\u0e31\u0e2a'))",
    'label and lines': "'password' + chr(10) * 60000 + 'x'", 'labels': "'\u0e23\u0e2b\u0e31\u0e2a' * 15000",
    'one long word': "'aB1' * 21000", 'digits': "'1' * 65000", 'addresses': "'://a:' * 13000", 'questions': "'?a=' * 20000",
}


@pytest.mark.parametrize('text', SLOW.values(), ids=SLOW)
def test_no_text_takes_long(text):
    """In a process of its own, because the old rules would not come back."""
    code = ('from mail_to_crm.blanking import blank, visible; from mail_to_crm import screening as s; '
            f'text = {text}; blank(text); '
            '[rule.search(visible(text)) for rule in (s._NEWSLETTER, s._CONFIDENTIAL_BODY, s._CONFIDENTIAL_SUBJECT, s._FORWARD_BODY)]')
    start = "import os, django; os.environ['DJANGO_SETTINGS_MODULE'] = 'bmasia_crm.settings'; django.setup(); "
    subprocess.run([sys.executable, '-W', 'ignore', '-c', start + code], check=True, timeout=25, capture_output=True)


@pytest.mark.parametrize('text', ['de89 3704 0044 0532 01\u212a0 00', 'de89 3704 0044 0532 01\u017f0 00', 'de\u0e51\u0e52 3704 0044 0532'])
def test_letters_that_only_look_like_ascii(text):
    assert '3704' in blank(text)


def test_an_iban_in_small_letters_still_goes():
    assert blank('to de89 3704 0044 0532 0130 00 please') == f'to {REMOVED} please'


def test_a_failure_while_screening_is_the_failure_of_one_message(ready, mail, monkeypatch):
    message = mail(MOBILE)

    def fail(*args):
        raise ValueError('x')

    monkeypatch.setattr(screening, 'screen', fail)
    assert state_after() == ('retry', 'error_ValueError')
    assert MailReadState.objects.get().message_id == message.pk


# ------------------------------------------------------------------ private mail, and mail that only sounds private


@pytest.mark.parametrize('body', [
    'Ich verdiene nur 1.500 im Monat.', 'Ich habe meine Stelle gekündigt.', 'Ich möchte kündigen, mein letzter Arbeitstag ist Freitag.',
    'My pay is 45,000 a month.', 'ป่วย ขอหยุดงานวันนี้ค่ะ', 'ค่าจ้างเดือนนี้ยังไม่ได้'])
def test_private_mail_is_not_read(ready, mail, body):
    mail(body)
    assert state_after() == ('skipped', 'confidential')


@pytest.mark.parametrize('fields', [
    {'body': 'Your salary survey: we like the new playlist.'}, {'subject': 'Bewerbung um Musikpartner'},
    {'body': 'The medical records archive has no music.'}, {'subject': 'Abwesenheit der Musik'},
    {'subject': 'Security code for the player'}, {'subject': 'Neue Zugangsdaten'}])
def test_ordinary_mail_is_read(ready, mail, fields):
    mail(**{'body': 'The music plays.', **fields})
    assert state_after(FakeModel()) == ('done', 'no_findings')


@pytest.mark.parametrize('subject', ['Abwesenheitsnotiz: Musik', 'Abwesenheit', 'Abwesenheit vom 5. bis 9. Januar', 'Nicht im Büro bis Montag'])
def test_an_absence_notice_is_skipped(ready, mail, subject):
    mail('Ich bin bald wieder da.', subject=subject)
    assert state_after() == ('skipped', 'automated')


@pytest.mark.parametrize('body', [
    'Newsletter abbestellen', '> Hier abmelden <', 'Um den Newsletter abzubestellen, klicken Sie hier.',
    'Klicken Sie hier, um sich vom Newsletter abzumelden.', 'Wenn Sie keine E-Mails mehr erhalten möchten, klicken Sie bitte hier.',
    'Unsubscribe here', 'Unsubscribe from this list', 'You can opt out of these emails.'])
def test_a_newsletter_is_skipped(ready, mail, body):
    mail(f'Unsere Angebote im Januar.\n{body}')
    assert state_after() == ('skipped', 'automated')


@pytest.mark.parametrize('body', [
    'Wir möchten unser Abo hier abbestellen.', 'Ich lehne ab. Bitte den Dienst abbestellen, hier im Haus wird nichts gebraucht.',
    'We unsubscribe from this service in March.', 'We opt out of this contract.', 'We want to unsubscribe the hotel here in town.'])
def test_a_cancellation_is_no_newsletter(ready, mail, body):
    mail(body)
    runner.run(FakeModel())
    assert RoutedCase.objects.get().topic == 'renewal'


# ------------------------------------------------------------------ secrets


@pytest.mark.parametrize('text, secret', [
    ('Pass ist blauwal', 'blauwal'), ('Der Code lautet 4711', '4711'), ('Passwort neu blauwal', 'blauwal'),
    ('das neue Passwort wäre blauwal', 'blauwal'), ('Kennwort-blauwal', 'blauwal'), ('our password will change to blauwal', 'blauwal'),
    ('Passwort\nblauwal', 'blauwal'), ('TIN 1234567890', '1234567890'), ('บัตร 1234', '1234'),
    ('Password:' + ' ' * 500 + 'blauwal', 'blauwal')])
def test_more_ways_to_write_a_secret(text, secret):
    cleaned = blank(visible(text))
    assert secret not in cleaned and REMOVED in cleaned


@pytest.mark.parametrize('text', [
    'Login: please help us', 'The password-protected player is fine.', 'Der Reisepass ist abgelaufen.', 'I forgot my password\nThanks',
    'Passwort-Änderung geht nicht', 'The dress code is casual.'])
def test_no_secret_no_blanking(text):
    assert blank(visible(text)) == text


def test_a_code_that_only_the_subject_announces():
    body = 'Hello\n\n4711\n\nPlease use it in the lobby today, 88-Ab-12 is the old one.'
    cleaned = blank_under('Security code for the player', body)
    assert '4711' not in cleaned and '88-Ab-12' not in cleaned and 'Please use it in the lobby' in cleaned
    assert blank_under('Music in the lobby', body) == body


def test_such_a_code_does_not_reach_the_model(ready, mail):
    mail('4711\nPlease type it in today.', subject='Security code for the player')
    model = FakeModel()
    runner.run(model)
    assert '4711' not in model.seen[0] and 'Please type it in' in model.seen[0]


# ------------------------------------------------------------------ the model says "no", the words of the mail do not


@pytest.mark.parametrize('body, topic', [
    ('We want to cancel the music service at the end of March.', 'renewal'), ('ขอยกเลิกบริการค่ะ', 'renewal'),
    ('Wir kündigen zum 31. März.', 'renewal'), ('Bitte das Abo zum Sommer abbestellen.', 'renewal'),
    ('The new price of THB 12,000 is accepted.', 'sales'), ('We agreed on twelve thousand per zone.', 'sales'),
    ('Please send the contract again.', 'renewal'), ('Please delete our data.', 'unclear')])
def test_a_plain_no_is_not_believed(ready, mail, body, topic):
    mail(body)
    assert runner.run(FakeModel()).cases_opened == 1
    row = CaseEvidence.objects.get()
    assert row.topic == topic and reading.SAID_NO in row.summary


@pytest.mark.parametrize('body', ['We have to cancel the meeting on Friday.', 'Please cancel my visit. The music is fine.'])
def test_a_cancelled_meeting_is_no_cancellation(ready, mail, body):
    mail(body)
    assert runner.run(FakeModel()).cases_opened == 0


def test_the_subject_counts_too(ready, mail):
    mail('See above. Thank you.', subject='We want to cancel the music service')
    assert runner.run(FakeModel()).cases_opened == 1


def test_a_case_that_says_it_already_is_enough(ready, mail):
    body = 'We want to cancel the music service.'
    mail(body)
    assert runner.run(FakeModel(answer(cases=[case('renewal', 'They want to cancel.', body)]))).cases_opened == 1
    assert reading.SAID_NO not in CaseEvidence.objects.get().summary


@pytest.mark.parametrize('said', ['no', 'cancel_or_end'])
def test_nothing_changes_by_itself_from_such_a_mail(ready, mail, ann, deal, said):
    mail(f'Cancel all from May. {MOBILE} Call us on 2099-01-15.')
    run = runner.run(FakeModel(answer(
        money_or_contract=about(said, '', 'Cancel all from May.'),
        contact_changes=[contact_change('mobile', '+66 2 111 2222', MOBILE)],
        deal_steps=[deal_step('Call us on 2099-01-15.', stage='Contract Sent')])))
    assert (run.changes_applied, run.changes_waiting, run.cases_opened) == (0, 2, 1), run.codes
    ann.refresh_from_db()
    assert not ann.mobile and all(reading.MONEY_IN_MAIL in why for why in reasons())


def test_other_mail_still_changes_by_itself(ready, mail, ann):
    mail(MOBILE)
    run = runner.run(FakeModel(answer(contact_changes=[contact_change('mobile', '+66 2 111 2222', MOBILE)])))
    assert (run.changes_applied, run.changes_waiting, run.cases_opened) == (1, 0, 0), run.codes


# ------------------------------------------------------------------ title and department


@pytest.mark.parametrize('field', ['title', 'department'])
@pytest.mark.parametrize('value', ['Pays 12,000 per zone', 'Contract ends 31 March', 'cancel all from May', 'Head Chef'])
def test_a_title_or_department_always_waits(ready, mail, ann, field, value):
    mail(f'I am now {value}.')
    run = runner.run(FakeModel(answer(contact_changes=[contact_change(field, value, f'I am now {value}.')])))
    assert (run.changes_applied, run.changes_waiting) == (0, 1), run.codes
    assert reading.FREE_WORDS_UNCHECKED in reasons()[0]


@pytest.mark.parametrize('more, waits', [({}, False), ({'title': 'agreed 12,000 per zone'}, True), ({'department': 'Kitchen'}, True)])
def test_a_new_contact_with_one_of_them_waits(ready, mail, more, waits):
    mail('New here: Eve Dummy, eve@riverside.example.com, agreed 12,000 per zone, Kitchen.' if 'title' in more
         else 'New here: Eve Dummy, eve@riverside.example.com, Kitchen.')
    quote = 'New here: Eve Dummy, eve@riverside.example.com'
    runner.run(FakeModel(answer(new_contacts=[new_contact('Eve Dummy', 'eve@riverside.example.com', quote, **more)])))
    assert Contact.objects.filter(email='eve@riverside.example.com').exists() is not waits
    assert len(reasons()) == 1 and (reading.FREE_WORDS_UNCHECKED in reasons()[0]) is waits


# ------------------------------------------------------------------ what a reader of the mail may not have seen


@pytest.mark.parametrize('flag, cases', [(FLAG_BODY_UNCLEAR, 0), (FLAG_BODY_LEFT_OUT, 1), (FLAG_BODY_QUOTED_FIRST, 1)])
def test_words_that_may_not_have_been_seen_change_nothing(ready, mail, ann, flag, cases):
    mail(MOBILE, flags=[flag])
    run = runner.run(FakeModel(answer(contact_changes=[contact_change('mobile', '+66 2 111 2222', MOBILE)])))
    assert (run.changes_applied, run.changes_waiting, run.cases_opened) == (0, 1, cases), run.codes
    assert reading.NOT_SEEN in reasons()[0]
    if cases:
        row = CaseEvidence.objects.get()
        assert row.topic == 'unclear' and reading.NOT_ALL_READ in row.summary


def test_all_reasons_at_once_fit():
    every = reading._reasons(reading.NOT_PROVEN, reading.WORDS_UNCHECKED, reading.OTHER_DOMAIN, reading.MONEY_IN_MAIL, reading.NOT_SEEN)
    assert every.startswith(f'{reading.NOT_PROVEN}; {reading.WORDS_UNCHECKED}') and len(every) <= CLICK_BECAUSE_MAX

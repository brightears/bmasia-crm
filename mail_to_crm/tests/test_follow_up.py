"""Mail without text, the switch that lets changes wait, limits without proof, doubts, and a summary that always comes.
Every name and address is invented."""
import json
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command
from django.test import override_settings
from django.utils import timezone

from case_routing.models import CaseEvidence, RoutedCase
from crm_app.models import Company
from mail_capture.models import MailMatch, UnmatchedSender
from mail_to_crm import runner, screening
from mail_to_crm.models import MailReadRun, MailReadState
from mail_to_crm.reading import NOT_ALL_READ, CaseFinding, case_topic_for, says_cancel
from mail_to_crm.summary import limit_code
from mail_to_crm.tests.conftest import ANN, MAILBOX, OURS
from mail_to_crm.tests.fake import FakeModel, NoModel, answer, case, contact_change

PLAIN = 'The music in the lobby has stopped.'
CANCEL = 'We want to cancel the service in May.'
STRANGER = 'stranger@elsewhere.example.com'


def silent():
    return answer(cases=[case('technical', 'Music stopped.', PLAIN)])


def summaries():
    return RoutedCase.objects.filter(matter_key__startswith='mail-summary:')


def text():
    return summaries().get().evidence.order_by('created_at').last().summary


def tomorrow(monkeypatch, days=1):
    day = timezone.localdate() + timedelta(days=days)
    monkeypatch.setattr('mail_to_crm.summary.timezone.localdate', lambda *args: day)


# ------------------------------------------------------------------ S1: mail without text


@pytest.mark.parametrize('body', [None, '', '   \n'])
def test_mail_of_a_customer_without_text_is_listed(ready, mail, body):
    message = mail(body, subject='Picture of the lobby')
    run = runner.run(NoModel())
    state = MailReadState.objects.get()
    assert (state.status, state.reason, run.calls) == ('for_person', 'no_text', 0)
    assert 'No text stored' in text() and f'Message {message.pk}.' in text() and 'Picture' not in text()
    assert summaries().get().ticket.priority == 'medium'


@pytest.mark.parametrize('subject, word', [('Cancellation letter', 'CANCELLING'), ('Kündigung', 'CANCELLING'), ('Invoice 12', 'INVOICE')])
def test_its_subject_can_make_it_important(ready, mail, subject, word):
    mail(None, subject='Picture of the lobby')
    message = mail(None, subject=subject)
    runner.run(NoModel())
    lines = [line for line in text().splitlines() if line.startswith('- ')]
    assert word in lines[0] and f'Message {message.pk}.' in lines[0] and subject not in text()
    assert summaries().get().ticket.priority == 'high'


def test_mail_that_fits_several_companies_is_listed_without_text(ready, mail, company):
    """Capture stores no text for it at all, so it used to show up nowhere."""
    other = Company.objects.create(name='Example Garden Hotel')
    message = mail(None, matched=(company, other))
    message.conversation.link_state = 'ambiguous'
    message.conversation.save()
    MailMatch.objects.update(status='proposed')
    runner.run(NoModel())
    assert MailReadState.objects.get().reason == 'no_text_several'
    assert 'More than one company fits' in text() and f'Message {message.pk}.' in text()


@pytest.mark.parametrize('fields', [
    {'subject': 'Salary for March'}, {'sender': f'no-reply@riverside.example.com'}, {'labels': ('CATEGORY_PROMOTIONS',)},
    {'headers_only_rule': True}, {'sender': MAILBOX, 'to': (ANN,), 'direction': 'outbound'}])
def test_private_automatic_and_our_own_mail_without_text_stays_out(ready, mail, fields):
    mail(None, **fields)
    runner.run(NoModel())
    assert MailReadState.objects.get().status == 'skipped' and RoutedCase.objects.count() == 0


def test_stored_mail_without_company_or_text_is_only_counted(ready, mail):
    unknown = [mail(None, sender=STRANGER, matched=()) for _ in range(3)]
    important = mail(None, sender=STRANGER, matched=(), subject='We cancel the contract')
    runner.run(NoModel())
    assert f'{MAILBOX}: 3 emails' in text()
    assert not any(f'Message {message.pk}.' in text() for message in unknown)
    assert f'Message {important.pk}.' in text() and 'CANCELLING' in text()
    runner.run(NoModel())
    assert CaseEvidence.objects.count() == 1


def test_a_known_contact_without_a_matched_company_is_listed(ready, mail, ann):
    message = mail(None, matched=())
    runner.run(NoModel())
    assert MailReadState.objects.get().reason == 'no_text' and f'Message {message.pk}.' in text()


def test_counted_mail_is_listed_once_its_company_is_known(ready, mail, company):
    message = mail(None, sender=STRANGER, matched=())
    runner.run(NoModel())
    assert f'Message {message.pk}.' not in text()
    MailMatch.objects.create(message=message, target_type='company', target_id=str(company.pk), method='manual',
                             confidence='high', status='confirmed')
    runner.run(NoModel())
    assert f'Message {message.pk}.' in text()
    runner.run(NoModel())
    assert CaseEvidence.objects.count() == 2


def test_mail_is_read_when_its_text_is_stored_later(ready, mail):
    ours, theirs = mail(None, sender=MAILBOX, to=(ANN,), direction='outbound'), mail(None)
    assert runner.run(NoModel()).calls == 0
    for message in (ours, theirs):
        message.body_text = 'Thank you, all good here.'
        message.save()
    assert runner.run(FakeModel()).messages_done == 2


def test_mail_without_text_that_grew_too_old_is_named_for_that(ready, mail):
    late = grown_old()
    mail(None, sent_at=late), mail(None, sent_at=late, sender=STRANGER, matched=())
    runner.run(NoModel())
    assert '1 x No text stored' in text() and f'{MAILBOX}: 1 email' in text() and 'Not read within' not in text()


def queued(address, *subjects, mailbox=MAILBOX, status='open'):
    now = timezone.now()
    keys = [f'{address}-{number}' for number, _ in enumerate(subjects)]
    return UnmatchedSender.objects.create(
        address=address, domain=address.rpartition('@')[2], display_name='Private Person', first_seen=now, last_seen=now,
        message_count=len(keys), message_keys=[[key, mailbox] for key in keys], mailboxes=[mailbox], status=status,
        samples=[{'k': key, 'm': mailbox, 's': subject} for key, subject in zip(keys, subjects)], reason='unknown',
        expires_at=now + timedelta(days=30))


def test_addresses_that_match_no_company_are_counted_and_important_subjects_listed(ready, mailbox, monkeypatch):
    queued('one@elsewhere.example.com', 'Dinner on Friday')
    queued('two@elsewhere.example.com', 'Hello', 'Holiday')
    asks = queued('three@elsewhere.example.com', 'Hello', 'Please cancel our contract')
    queued('newsletter@elsewhere.example.com', 'Special price today')
    queued('four@elsewhere.example.com', 'Salary and invoice')
    queued('five@elsewhere.example.com', 'Cancel the service', status='ignored')
    queued('six@elsewhere.example.com', 'Cancel the service', mailbox=f'owner@{OURS}')
    runner.run(NoModel())
    told = text()
    assert f'{MAILBOX}: 5 addresses' in told and f'owner@{OURS}' not in told
    lines = [line for line in told.splitlines() if line.startswith('- ')]
    assert len(lines) == 1 and 'CANCELLING' in lines[0] and f'Entry {asks.pk}' in lines[0]
    for private in ('elsewhere', 'Private Person', 'Dinner', 'Please cancel', 'Salary'):
        assert private not in told

    queued('seven@elsewhere.example.com', 'Hello')
    runner.run(NoModel())
    assert CaseEvidence.objects.count() == 1  # once a day
    tomorrow(monkeypatch)
    runner.run(NoModel())
    newest = CaseEvidence.objects.order_by('created_at').last().summary
    assert f'{MAILBOX}: 1 address' in newest and str(asks.pk) not in newest  # only what is new


# ------------------------------------------------------------------ S2: only the word False switches it off


def test_only_the_word_false_turns_the_waiting_off():
    """The real settings file, loaded once per value."""
    values = ['', ' ', '0', 'no', 'off', 'n', 'True', 'fals', 'False', 'false', 'FALSE', None]
    code = (
        'import importlib, json, os, sys\n'
        'name, found = "MAIL_TO_CRM_ALL_CHANGES_WAIT", []\n'
        'import bmasia_crm.settings as settings\n'
        f'for value in json.loads({json.dumps(json.dumps(values))}):\n'
        '    os.environ.pop(name, None)\n'
        '    if value is not None: os.environ[name] = value\n'
        '    found.append(getattr(importlib.reload(settings), name))\n'
        'print("FOUND", json.dumps(found))\n')
    root = Path(screening.__file__).resolve().parent.parent
    done = subprocess.run([sys.executable, '-W', 'ignore', '-c', code], cwd=root, capture_output=True, text=True, timeout=120,
                          env=dict(os.environ))
    assert done.returncode == 0, done.stderr[-600:]
    found = json.loads(done.stdout.split('FOUND ')[1])
    assert dict(zip(map(str, values), found)) == {str(value): str(value).lower() != 'false' for value in values}


# ------------------------------------------------------------------ S3: a known sender without proof


def test_a_known_sender_without_proof_has_the_limits_too(ready, mail):
    for _ in range(4):
        mail(PLAIN, dkim_pass_domains=[])
    run = runner.run(FakeModel(silent()))
    assert (run.cases_opened, run.messages_for_person) == (3, 1), run.codes
    assert 'over the daily limit' in text()


def test_its_mail_is_one_case_as_well(ready, mail):
    invoice = 'Please send the invoice for January again.'
    mail(f'{PLAIN}\n{invoice}', dkim_pass_domains=[])
    run = runner.run(FakeModel(answer(cases=[
        case('technical', 'Music stopped.', PLAIN), case('finance', 'Wants the invoice again.', invoice)])))
    assert run.cases_opened == 1 and RoutedCase.objects.get().topic == 'finance'


def test_a_known_and_proven_sender_is_not_held_back_by_the_others(ready, mail):
    """Unknown senders have used up the company's limit, and somebody forged the customer's own address."""
    for number in range(2):
        mail(PLAIN, sender=f'stranger-{number}@elsewhere.example.com', sender_name='Stranger')
    mail(PLAIN, dkim_pass_domains=[])
    proven = [mail(PLAIN) for _ in range(3)]
    with override_settings(MAIL_TO_CRM_UNKNOWN_PER_COMPANY='2', MAIL_TO_CRM_UNKNOWN_PER_SENDER='1'):
        run = runner.run(FakeModel(silent()))
    assert (run.cases_opened, run.messages_for_person) == (5, 1), run.codes
    assert MailReadState.objects.filter(pk__in=[message.pk for message in proven], status='done').count() == 3


# ------------------------------------------------------------------ S4: a doubt is named, and more wordings


@pytest.mark.parametrize('cases, code', [
    ([('unclear', 'x')], 'limit_not_sure'), ([('technical', 'x'), ('unclear', NOT_ALL_READ)], 'limit_not_sure'),
    ([('finance', 'x'), ('unclear', 'x')], 'limit_not_sure'), ([('renewal', 'x'), ('unclear', 'x')], 'limit_contract'),
    ([('technical', 'x')], 'limit_other'),
])
def test_a_doubt_is_named(cases, code):
    assert limit_code([CaseFinding(topic, words, 'medium', '') for topic, words in cases]) == code


@pytest.mark.parametrize('words', [
    'Please take us off the service.', 'Please take our hotel off your service.', 'We are going with somebody else.',
    'We decided to go with another provider.', 'This will be our last month.', 'May is our last month with you.',
    'No more billing please.', 'Please send no further invoices.', 'Please stop billing us.', 'Please do not charge us anymore.',
    'Wir möchten den Anbieter wechseln.', 'Wir wechseln zu einem anderen Anbieter.', 'Ein Anbieterwechsel ist beschlossen.',
    'Wir möchten nicht weitermachen.', 'Wir machen ab Mai nicht weiter.', 'Hiermit widerrufen wir den Auftrag.', 'Widerruf',
    'ขอเลิกค่ะ', 'ไม่เอาแล้วค่ะ', 'เราจะเปลี่ยนไปใช้เจ้าอื่น',
])
def test_these_words_mean_leaving(words):
    assert says_cancel(words) and case_topic_for(words) == 'renewal'


@pytest.mark.parametrize('words', [
    'Last month the music was great.', 'The player stopped twice in the last month.', 'Please take the song off the playlist.',
    'For dinner we go with somebody else as the singer of the evening jazz.', 'There are no more songs in the list.',
    'Sie können Ihre Einwilligung jederzeit widerrufen.', 'Der Player macht nicht weiter.', 'Bitte die Playlist wechseln.',
    'เพลงนี้ไม่เอาแล้วค่ะ', 'วันนี้ขอเลิกงานเร็วค่ะ',
])
def test_these_words_do_not(words):
    assert not says_cancel(words)


# ------------------------------------------------------------------ S5: one message never blocks the summary


def grown_old(days=15):
    earlier = MailReadRun.objects.create(outcome='ok')
    MailReadRun.objects.filter(pk=earlier.pk).update(started_at=timezone.now() - timedelta(days=20))
    return timezone.now() - timedelta(days=days)


def test_a_message_that_breaks_the_check_does_not_block_the_summary(ready, mail, monkeypatch, caplog):
    late = grown_old()
    bad, good = mail('This one breaks it.', sent_at=late), mail(PLAIN, sent_at=late)
    real = screening.screen

    def broken(message, rules):
        if message.pk == bad.pk:
            raise ValueError('This one breaks it.')
        return real(message, rules)

    monkeypatch.setattr(screening, 'screen', broken)
    run = runner.run(NoModel())
    assert run.outcome == 'ok' and run.codes['daily_summary'] == 1 and run.codes['too_old_not_checked'] == 1
    assert f'Message {good.pk}.' in text() and f'Message {bad.pk}.' in text()  # it is named, or nobody would hear of it
    assert 'breaks' not in caplog.text and 'breaks' not in text()
    runner.run(NoModel())
    assert CaseEvidence.objects.count() == 1


def test_a_message_that_cannot_be_remembered_does_not_block_the_summary(ready, mail, monkeypatch):
    late = grown_old()
    bad, good = mail(PLAIN, sent_at=late), mail(PLAIN, sent_at=late)
    real = runner._Run._settle

    def broken(self, message, *args, **kwargs):
        real(self, message, *args, **kwargs)
        if message.pk == bad.pk:
            raise ValueError('lobby')

    monkeypatch.setattr(runner._Run, '_settle', broken)
    run = runner.run(NoModel())
    assert run.codes == {'daily_summary': 1, 'too_old': 1, 'too_old_failed': 1, 'too_old_failed_named': 1} and run.messages_for_person == 1
    assert f'Message {good.pk}.' in text() and not MailReadState.objects.filter(pk=bad.pk).exists()


def test_the_command_fails_when_the_summary_did(ready, mail, monkeypatch):
    mail(PLAIN, matched=())
    monkeypatch.setattr(runner, 'ClaudeModel', lambda *args: NoModel())

    def broken(*args):
        raise RuntimeError('lobby')

    with monkeypatch.context() as patch:
        patch.setattr(runner, 'write_summary', broken)
        with pytest.raises(CommandError, match='daily summary') as caught:
            call_command('read_captured_mail')
        assert 'lobby' not in str(caught.value)
    call_command('read_captured_mail')


# ------------------------------------------------------------------ S7


def test_variants_of_an_address_are_one_sender(ready, mail):
    for sender in ('stranger@elsewhere.example.com', 'Stranger@Elsewhere.example.com', 'stranger+a@elsewhere.example.com',
                   'STRANGER+b@elsewhere.example.com'):
        mail(PLAIN, sender=sender, sender_name='Stranger')
    run = runner.run(FakeModel(silent()))
    assert (run.cases_opened, run.messages_for_person) == (3, 1), run.codes


def test_a_limited_mail_that_also_held_changes_has_a_code(ready, mail, ann):
    number = 'My new direct number is +66 2 111 2222.'
    mail(PLAIN, dkim_pass_domains=[])
    mail(f'{number}\n{PLAIN}', dkim_pass_domains=[])
    both = {**silent(), 'contact_changes': [contact_change('mobile', '+66 2 111 2222', number)]}
    with override_settings(MAIL_TO_CRM_UNKNOWN_PER_SENDER='1'):
        run = runner.run(FakeModel(silent(), both))
    assert run.codes['limit_other'] == 1 and run.codes['limit_held_changes'] == 1
    assert run.changes_applied == run.changes_waiting == 0


def test_a_mail_is_listed_again_only_when_it_became_more_important(ready, mail):
    message = mail(PLAIN, matched=())
    runner.run(NoModel())
    assert CaseEvidence.objects.count() == 1
    going = runner._Run(MailReadRun.objects.create(), ready, NoModel(), runner.conf.limits())
    going._settle(message, 'for_person', 'several_companies')  # another reason, as important as before
    runner.write_summary(ready, going.run)
    going._settle(message, 'retry', 'timeout', attempt=True)
    going._settle(message, 'gave_up', 'timeout')
    runner.write_summary(ready, going.run)
    assert CaseEvidence.objects.count() == 1
    going._settle(message, 'for_person', 'limit_contract')
    runner.write_summary(ready, going.run)
    assert CaseEvidence.objects.count() == 2 and 'CANCELLING' in text()


def test_important_lines_come_first(ready, mail):
    ordinary = [mail(PLAIN, matched=()) for _ in range(3)]
    mail(PLAIN, sender=STRANGER, sender_name='Stranger')
    held = mail(CANCEL, sender=STRANGER, sender_name='Stranger')
    with override_settings(MAIL_TO_CRM_UNKNOWN_PER_SENDER='1'):
        runner.run(FakeModel(silent(), answer(cases=[case('renewal', 'Wants to cancel.', CANCEL)])))
    lines = [line for line in text().splitlines() if line.startswith('- ')]
    assert len(lines) == 4 and f'Message {held.pk}.' in lines[0]
    assert all(f'Message {message.pk}.' in '\n'.join(lines[1:]) for message in ordinary)


def test_important_lines_keep_their_place_when_there_are_too_many(ready, mail, monkeypatch):
    monkeypatch.setattr('mail_to_crm.summary.LISTED', 2)
    for _ in range(3):
        mail(None)
    important = mail(None, subject='Cancellation')
    runner.run(NoModel())
    assert f'Message {important.pk}.' in text() and '2 more did not fit' in text()

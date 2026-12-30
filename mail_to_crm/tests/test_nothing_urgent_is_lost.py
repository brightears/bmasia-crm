"""What the review before switch-on found: subjects of unknown addresses, letters in attachments, and a summary that
names everything once. Every name and address is invented."""
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.db import DatabaseError, connection
from django.test import override_settings
from django.utils import timezone

from case_routing.models import CaseEvidence, RoutedCase
from mail_capture.models import UnmatchedSender
from mail_to_crm import runner, summary
from mail_to_crm.models import MailReadRun, MailReadState
from mail_to_crm.reading import case_topic_for, says_cancel
from mail_to_crm.tests.conftest import ANN, MAILBOX, OURS
from mail_to_crm.tests.fake import FakeModel, NoModel, answer, case, contact_change
from mail_to_crm.tests.test_follow_up import CANCEL, PLAIN, STRANGER, grown_old, queued, silent, summaries, text, tomorrow

PDF = {'filename': 'Letter.pdf', 'mime_type': 'application/pdf', 'size': 90000}
SEE = 'Please see the attached letter.'


def writes_again(row, subject):
    """What capture does when the address sends another mail."""
    row.refresh_from_db()
    key = f'{row.address}-{len(row.message_keys)}'
    row.message_keys = [*row.message_keys, [key, MAILBOX]]
    row.samples = [*row.samples, {'k': key, 'm': MAILBOX, 's': subject}]
    row.last_seen = timezone.now()
    row.save()


def lines():
    return [line for line in text().splitlines() if line.startswith('- ')]


def close_the_case():
    ticket = summaries().get().ticket
    ticket.status = 'resolved'
    ticket.save()


# ------------------------------------------------------------------ F1, F4: only what is new, and the urgent at once


def test_an_old_cancellation_raises_no_new_case_when_the_address_writes_again(ready, mailbox, monkeypatch):
    row = queued('one@elsewhere.example.com', 'Please cancel our contract')
    runner.run(NoModel())
    assert summaries().get().ticket.priority == 'high' and 'CANCELLING' in text()
    close_the_case()
    writes_again(row, 'Hello')
    runner.run(NoModel())
    assert summaries().count() == 1
    tomorrow(monkeypatch)
    runner.run(NoModel())
    newest = summaries().get(ticket__status='assigned')
    said = newest.evidence.get().summary
    assert 'CANCELLING' not in said and f'{MAILBOX}: 1 address' in said and newest.ticket.priority == 'medium'


def test_a_cancellation_later_the_same_day_does_not_wait(ready, mailbox):
    row = queued('one@elsewhere.example.com', 'Hello')
    other = queued('two@elsewhere.example.com', 'Hello')
    runner.run(NoModel())
    assert not lines()
    close_the_case()
    writes_again(row, 'Please cancel our contract')
    writes_again(other, 'Invoice 12')
    runner.run(NoModel())
    newest = summaries().get(ticket__status='assigned')
    said = newest.evidence.get().summary
    assert newest.ticket.priority == 'high' and f'Entry {row.pk}' in said and 'CANCELLING' in said
    assert str(other.pk) not in said and f'{MAILBOX}: ' not in said  # invoices and counts wait until tomorrow
    runner.run(NoModel())
    assert CaseEvidence.objects.count() == 2


def test_what_waits_until_tomorrow_is_named_then(ready, mailbox, monkeypatch):
    row = queued('one@elsewhere.example.com', 'Hello')
    runner.run(NoModel())
    writes_again(row, 'Invoice 12')
    runner.run(NoModel())
    assert CaseEvidence.objects.count() == 1
    tomorrow(monkeypatch)
    runner.run(NoModel())
    assert f'Entry {row.pk}' in CaseEvidence.objects.order_by('created_at').last().summary


# ------------------------------------------------------------------ F2: everything is named, once


def test_entries_that_do_not_fit_are_named_next_time_newest_first(ready, mailbox, monkeypatch):
    monkeypatch.setattr(summary, 'SENDERS_LISTED', 2)
    rows = [queued(f'sender-{number}@elsewhere.example.com', 'Please cancel our contract') for number in range(5)]
    for number, row in enumerate(rows):
        UnmatchedSender.objects.filter(pk=row.pk).update(last_seen=timezone.now() - timedelta(hours=10 - number))
    named = []
    for more in (3, 1, 0):
        runner.run(NoModel())
        said = CaseEvidence.objects.order_by('created_at').last().summary
        assert (f'{more} more entries' in said) is bool(more) and ('more entries' in said) is bool(more)
        named += [row for row in reversed(rows) if f'Entry {row.pk}' in said]
    assert named == list(reversed(rows))
    runner.run(NoModel())
    assert CaseEvidence.objects.count() == 3  # nothing twice


def test_contract_entries_come_before_the_others(ready, mailbox, monkeypatch):
    monkeypatch.setattr(summary, 'SENDERS_LISTED', 2)
    shared = queued('one@group.example.com', 'Hello')
    UnmatchedSender.objects.filter(pk=shared.pk).update(reason='shared_domain')
    money = queued('two@elsewhere.example.com', 'Invoice 12')
    contract = queued('three@elsewhere.example.com', 'Please cancel our contract')
    UnmatchedSender.objects.filter(pk=contract.pk).update(last_seen=timezone.now() - timedelta(days=2))
    runner.run(NoModel())
    assert [f'Entry {row.pk}' in line for row, line in zip((contract, money), lines())] == [True, True]
    assert len(lines()) == 2 and '1 more entries' in text() and summaries().get().ticket.priority == 'high'


@pytest.mark.parametrize('subject, priority', [('Please cancel our contract', 'high'), ('Invoice 12', 'medium')])
def test_only_an_entry_about_cancelling_is_urgent(ready, mailbox, subject, priority):
    queued('one@elsewhere.example.com', subject)
    runner.run(NoModel())
    assert len(lines()) == 1 and summaries().get().ticket.priority == priority


def test_there_is_room_for_the_entries_in_a_full_summary(ready, mail, monkeypatch):
    monkeypatch.setattr(summary, 'LENGTH', 2500)
    for _ in range(12):
        mail(PLAIN, matched=())
    rows = [queued(f'sender-{number}@elsewhere.example.com', 'Please cancel our contract') for number in range(3)]
    runner.run(NoModel())
    assert all(f'Entry {row.pk}' in text() for row in rows)
    assert 3 < len(lines()) < 15 and sum(len(line) + 1 for line in lines()) <= 2500
    assert 'more did not fit' in text()


def test_a_subject_from_a_mailbox_that_may_not_be_read_is_ignored(ready, mailbox):
    row = queued('one@elsewhere.example.com', 'Hello', 'Please cancel our contract')
    row.samples[1]['m'] = f'owner@{OURS}'
    row.save()
    runner.run(NoModel())
    assert not lines() and f'{MAILBOX}: 1 address' in text() and summaries().get().ticket.priority == 'medium'


def shared(address, *subjects):
    row = queued(address, *subjects)
    row.reason = 'shared_domain'
    row.save()
    return row


@pytest.mark.parametrize('subject', ['Hello', ''])
def test_an_entry_of_a_shared_domain_is_named_once_per_new_mail(ready, mailbox, monkeypatch, subject):
    row = shared('one@group.example.com', 'Hello', 'Hello again', 'And again')
    for day in range(1, 5):
        if day == 3:  # capture keeps no sample of a mail without a subject
            row.refresh_from_db()
            row.message_keys = [*row.message_keys, ['new', MAILBOX]]
            row.samples = [*row.samples, {'k': 'new', 'm': MAILBOX, 's': subject}] if subject else row.samples
            row.save()
        runner.run(NoModel())
        UnmatchedSender.objects.get(pk=row.pk).save()  # changed for another reason, such as a purge: no new mail
        assert CaseEvidence.objects.filter(summary__contains=f'Entry {row.pk}').count() == (1 if day < 3 else 2)
        tomorrow(monkeypatch, day)
    row.refresh_from_db()
    assert len(row.samples) <= 4 and all(one['told'] for one in row.samples)


def test_entries_of_shared_domains_that_do_not_fit_follow_the_next_day(ready, mailbox, monkeypatch):
    monkeypatch.setattr(summary, 'SENDERS_LISTED', 2)
    rows = [shared(f'sender-{number}@group.example.com', 'Hello') for number in range(3)]
    for day in range(1, 4):
        runner.run(NoModel())
        runner.run(NoModel())
        tomorrow(monkeypatch, day)
    told = '\n'.join(CaseEvidence.objects.values_list('summary', flat=True))
    assert [told.count(f'Entry {row.pk}') for row in rows] == [1, 1, 1]


def test_naming_an_entry_is_no_new_mail(ready, mailbox):
    row = queued('one@elsewhere.example.com', 'Please cancel our contract')
    before = UnmatchedSender.objects.get(pk=row.pk)
    runner.run(NoModel())
    row.refresh_from_db()
    assert (row.updated_at, row.last_seen, row.message_count) == (before.updated_at, before.last_seen, before.message_count)
    assert row.samples == [{**before.samples[0], 'told': True}]


# ------------------------------------------------------------------ F3: the real message is in the attachment


@pytest.mark.parametrize('name, words, priority', [
    ('Letter.pdf', 'attachment', 'medium'), ('Cancellation.pdf', 'CANCELLING', 'high'), ('Kündigung_2027.pdf', 'CANCELLING', 'high'),
    ('Invoice-12.pdf', 'INVOICE', 'high')])
def test_a_letter_in_an_attachment_is_named(ready, mail, name, words, priority):
    message = mail(SEE, attachments=[{**PDF, 'filename': name}], has_attachments=True)
    run = runner.run(FakeModel())
    assert (run.messages_done, run.messages_for_person, run.calls) == (0, 1, 1)
    line, = lines()
    assert words in line and f'Message {message.pk}.' in line and name.partition('.')[0] not in text()
    assert summaries().get().ticket.priority == priority
    assert runner.run(NoModel()).calls == 0  # it is not read and paid for again
    assert CaseEvidence.objects.count() == 1


def test_a_change_in_the_mail_does_not_hide_the_attachment(ready, mail, ann):
    number = 'My new direct number is +66 2 111 2222.'
    mail(f'{SEE}\n{number}', attachments=[PDF])
    run = runner.run(FakeModel(answer(contact_changes=[contact_change('mobile', '+66 2 111 2222', number)])))
    assert run.changes_applied == 1 and len(lines()) == 1


LOGO = {'filename': 'image001.png', 'mime_type': 'image/png', 'size': 9000}
LONG = 'The lobby music was lovely all week and the guests said so. ' * 12


@pytest.mark.parametrize('body, attachments, named', [
    ('Thanks!', [], False), ('Thanks!', [LOGO], False), ('Thanks!', [{**LOGO, 'filename': 'Company-Logo.jpg', 'size': 400000}], False),
    ('Thanks!', [{'filename': 'invite.ics', 'mime_type': 'text/calendar', 'size': 900}], False),
    ('Thanks!', [{'filename': 'smime.p7s', 'mime_type': 'application/pkcs7-signature', 'size': 5000}], False),
    ('Thanks!', [{'filename': 'IMG_2044.jpg', 'mime_type': 'image/jpeg', 'size': 2000000}], True),
    ('Thanks!', [LOGO, PDF], True), ('Hello', [{'filename': 'Letter.docx', 'mime_type': 'application/octet-stream', 'size': 0}], True),
    (LONG, [PDF], False), (f'{LONG} The letter is attached.', [PDF], True), (LONG, [{**PDF, 'filename': 'Cancellation.pdf'}], True),
    (f'Hello\n\nBest regards\nAnn Sample\n{LONG}', [PDF], True),
])
def test_which_attachments_count(ready, mail, body, attachments, named):
    mail(body, attachments=attachments, has_attachments=bool(attachments))
    runner.run(FakeModel())
    assert MailReadState.objects.get().status == ('for_person' if named else 'done')
    assert RoutedCase.objects.count() == int(named)


def test_an_attachment_needs_no_line_when_there_is_a_case_or_it_is_ours(ready, mail):
    mail(PLAIN, attachments=[PDF])
    assert runner.run(FakeModel(silent())).messages_done == 1
    mail(SEE, attachments=[PDF], direction='outbound', sender=MAILBOX, to=(ANN,))
    assert runner.run(FakeModel()).messages_done == 1
    assert not summaries().exists()


# ------------------------------------------------------------------ F5: one message, and what could not be remembered


def test_a_message_without_a_line_does_not_block_the_summary(ready, mail, monkeypatch, caplog):
    bad, good = mail(PLAIN, matched=()), mail(PLAIN, matched=())
    real = summary._line

    def broken(state):
        if state.pk == bad.pk:
            raise ValueError('lobby')
        return real(state)

    monkeypatch.setattr(summary, '_line', broken)
    run = runner.run(NoModel())
    assert run.codes['daily_summary'] == 1 and run.codes['summary_line_failed'] == 1
    assert f'Message {bad.pk}.' in text() and f'Message {good.pk}.' in text() and 'lobby' not in text() + caplog.text
    runner.run(NoModel())
    assert CaseEvidence.objects.count() == 1


def test_a_message_that_cannot_be_remembered_is_told_once_a_day_and_fails_the_command(ready, mail, monkeypatch):
    late = grown_old()
    bad = mail(PLAIN, sent_at=late)
    monkeypatch.setattr(runner._Run, '_settle', lambda *args, **kwargs: 1 / 0)
    monkeypatch.setattr(runner, 'ClaudeModel', lambda *args: NoModel())
    for _ in range(2):
        with pytest.raises(CommandError, match='could not be remembered'):
            call_command('read_captured_mail')
    assert CaseEvidence.objects.count() == 1 and f'Message {bad.pk}.' in text()
    tomorrow(monkeypatch)
    runner.run(NoModel())
    assert CaseEvidence.objects.count() == 2


# ------------------------------------------------------------------ F8, F9, F7


def test_an_invoice_that_turns_out_to_be_a_cancellation_is_listed_again(ready, mail):
    message = mail(None, subject='Invoice 12', dkim_pass_domains=[])
    runner.run(NoModel())
    assert 'INVOICE' in text() and CaseEvidence.objects.count() == 1
    mail(PLAIN, sender=STRANGER, sender_name='Stranger')
    message.body_text = CANCEL
    message.save()
    held = answer(cases=[case('renewal', 'Wants to cancel.', CANCEL)])
    with override_settings(MAIL_TO_CRM_UNKNOWN_PER_COMPANY='1'):
        run = runner.run(FakeModel(lambda given: held if CANCEL in given else silent()))
    assert run.codes['limit_contract'] == 1
    assert CaseEvidence.objects.count() == 3 and 'CANCELLING' in text() and f'Message {message.pk}.' in text()


def test_a_cancellation_comes_before_an_invoice(ready, mail):
    mail(None, subject='Invoice 12'), mail(None, subject='Cancellation')
    runner.run(NoModel())
    assert ['CANCELLING' in line for line in lines()] == [True, False]


def test_an_entry_can_be_found_by_its_number(ready, mailbox, client):
    row = queued('one@elsewhere.example.com', 'Please cancel our contract')
    runner.run(NoModel())
    boss = get_user_model().objects.create_superuser(username='boss', email=f'boss@{OURS}', password='test-only-password')
    client.force_login(boss)
    page = client.get('/admin/mail_capture/unmatchedsender/', secure=True).content.decode()
    assert f'>{row.pk}<' in page
    assert '/admin/mail_capture/unmatchedsender/' in text()
    assert client.get(f'/admin/mail_capture/unmatchedsender/{row.pk}/', secure=True, follow=True).status_code == 200


@pytest.mark.parametrize('words', [
    'We would like to leave.', 'We want to leave from May.', "We'd like to leave, thank you.", 'We have decided to leave at the end of the month.',
    'Wir gehen zu einem anderen Anbieter.', 'Wir werden zu einem anderen Anbieter gehen.', 'Wir gehen ab Mai zu einem neuen Dienstleister.',
    'Wir sind zu einer anderen Firma gewechselt.',
])
def test_these_words_mean_leaving_too(words):
    assert says_cancel(words) and case_topic_for(words) == 'renewal'


@pytest.mark.parametrize('words', [
    'We would like to leave the music on.', 'We would like to leave a review.', 'We would like to leave early tonight.',
    'We want to leave you a note.', 'Verglichen mit einem anderen Anbieter sind Sie schnell.', 'Im Vergleich zu einem anderen Anbieter sind Sie schnell.',
    'Wir gehen zu einer anderen Playlist über.',
])
def test_these_words_still_do_not(words):
    assert not says_cancel(words)


def test_the_counts_stay_once_a_day(ready, mailbox):
    queued('one@elsewhere.example.com', 'Hello')
    first = runner.run(NoModel())
    queued('two@elsewhere.example.com', 'Hello')
    runner.run(NoModel())
    assert CaseEvidence.objects.count() == 1 and MailReadRun.objects.filter(codes__has_key=summary.SENDERS_CODE).get() == first


# ------------------------------------------------------------------ second review

STOPPED = 'The music in the lobby has stopped.'
CONTRACT_PDF = {**PDF, 'filename': 'Cancellation.pdf'}


@pytest.mark.parametrize('attachment, listed', [(CONTRACT_PDF, True), (PDF, False), ({**PDF, 'filename': 'Invoice-12.pdf'}, False)])
def test_a_case_about_something_else_does_not_hide_a_cancellation(ready, mail, attachment, listed):
    message = mail(STOPPED, sender=STRANGER, sender_name='Stranger', attachments=[attachment])
    run = runner.run(FakeModel(answer(cases=[case('technical', 'No music in the lobby.', STOPPED)])))
    state = MailReadState.objects.get()
    assert run.cases_opened == 1 and state.unknown_sender_at is not None  # it still counts for the limits
    assert (state.status, state.reason) == (('for_person', 'attachment_contract') if listed else ('done', state.reason))
    assert summaries().count() == int(listed)
    if listed:
        assert 'CANCELLING' in lines()[0] and f'Message {message.pk}.' in lines()[0]
        assert summaries().get().ticket.priority == 'high'
    assert runner.run(NoModel()).calls == 0


@pytest.mark.parametrize('attachment, listed', [(CONTRACT_PDF, True), (PDF, False)])
def test_a_limit_does_not_hide_a_cancellation(ready, mail, attachment, listed):
    technical = answer(cases=[case('technical', 'No music in the lobby.', STOPPED)])
    with override_settings(MAIL_TO_CRM_UNKNOWN_PER_COMPANY='1'):
        mail(STOPPED, sender=STRANGER, sender_name='Stranger')
        mail(STOPPED, sender=STRANGER, sender_name='Stranger', attachments=[attachment])
        run = runner.run(FakeModel(technical, technical))
        assert run.cases_opened == 1 and run.messages_for_person == 1 and len(lines()) == 1
        assert ('CANCELLING' in lines()[0]) is listed and 'over the daily limit' in lines()[0]
        assert summaries().get().ticket.priority == ('high' if listed else 'medium')
        assert runner.run(NoModel()).calls == 0


@pytest.mark.parametrize('old, spam', [
    ('Invoice 12', 'Invoice 99'), ('Please cancel our contract', 'We cancel'), ('Invoice 12', 'We cancel')])
def test_steady_spam_does_not_keep_an_old_entry_from_being_named(ready, mailbox, old, spam):
    waits = queued('one@elsewhere.example.com', old)
    UnmatchedSender.objects.filter(pk=waits.pk).update(last_seen=timezone.now() - timedelta(days=20))
    rows = [queued(f'spam-{number}@elsewhere.example.com', spam) for number in range(summary.SENDERS_LISTED + 5)]
    runner.run(NoModel())
    assert f'Entry {waits.pk}' in text() and f'Entry {rows[-1].pk}' in text()
    assert len(lines()) == summary.SENDERS_LISTED and '6 more entries' in text()


def test_mail_that_arrives_while_the_summary_is_written_is_not_marked(ready, mailbox, monkeypatch):
    row = queued('one@elsewhere.example.com', 'Please cancel our contract')
    group = shared('two@group.example.com', 'Hello')
    real = summary.open_or_update_case

    def meanwhile(**kwargs):
        writes_again(row, 'We cancel, second letter')
        writes_again(group, 'Hello again')
        return real(**kwargs)

    monkeypatch.setattr(summary, 'open_or_update_case', meanwhile)
    runner.run(NoModel())
    monkeypatch.setattr(summary, 'open_or_update_case', real)
    row.refresh_from_db()
    assert [bool(one.get('told')) for one in row.samples] == [True, False]
    tomorrow(monkeypatch)
    runner.run(NoModel())
    for one in (row, group):
        assert CaseEvidence.objects.filter(summary__contains=f'Entry {one.pk}').count() == 2


def test_entries_are_marked_one_by_one_after_the_summary_is_stored(ready, mailbox, monkeypatch):
    """Capture locks messages and entries in either order, so the summary must never hold a lock on both."""
    rows = [queued(f'sender-{number}@elsewhere.example.com', 'Please cancel our contract') for number in range(2)]
    outside, depths, real = len(connection.savepoint_ids), [], summary._mark

    def broken_once(pk, keys):
        depths.append(len(connection.savepoint_ids))
        assert CaseEvidence.objects.count() == 1
        if pk == rows[0].pk:
            raise DatabaseError('lobby')
        real(pk, keys)

    monkeypatch.setattr(summary, '_mark', broken_once)
    run = runner.run(NoModel())
    assert depths == [outside + 1] * 2 and run.outcome == 'ok'
    assert run.codes['daily_summary'] == 1 and run.codes['entry_not_marked'] == 1
    monkeypatch.setattr(summary, '_mark', real)
    runner.run(NoModel())  # at worst one is named twice; none is lost
    assert [CaseEvidence.objects.filter(summary__contains=f'Entry {row.pk}').count() for row in rows] == [2, 1]

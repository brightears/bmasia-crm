"""Cancellations that must be read, the switch that lets every change wait, the daily summary, the limits for
unknown senders, and the checks of the service account. Every name and address is invented."""
import io
from datetime import timedelta

import pytest
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from agent_inbox.models import ChangeProposal
from case_routing.models import CaseEvidence, CaseRoutingRule, RoutedCase
from mail_capture.purge import purge_messages
from mail_to_crm import conf, runner
from mail_to_crm.models import MailReadRun, MailReadState
from mail_to_crm.reading import ALL_WAIT, MONEY_OR_CONTRACT, CaseFinding
from mail_to_crm.summary import limit_code
from mail_to_crm.tests.conftest import MAILBOX, OUR_RECORD
from mail_to_crm.tests.fake import FakeModel, NoModel, answer, case, contact_change, new_contact

PLAIN = 'The music in the lobby has stopped.'
CANCEL = 'We want to cancel the service in May.'
STRANGER = 'stranger@elsewhere.example.com'


def silent():
    return answer(cases=[case('technical', 'Music stopped.', PLAIN)])


def summaries():
    return RoutedCase.objects.filter(matter_key__startswith='mail-summary:')


# ------------------------------------------------------------------ H1: what must be read, and what is still skipped


@pytest.mark.parametrize('body', [
    'Ihre E-Mail haben wir erhalten, hier die Kündigung zum 31. März.',
    'Wir kündigen den Service, letzter Arbeitstag des Hotels ist der 31. März.',
    'Abbestellen', 'Unsubscribe', 'Hallo,\n\nAbbestellen', 'Hello,\nUnsubscribe',
    'Thanks for the offers.\nWe end the contract in May.\nUnsubscribe',
    'The speaker next to my pay phone is silent.',
    'พนักงานขอลางานวันนี้ เพลงในล็อบบี้ไม่ดัง',
])
def test_these_mails_are_read(ready, mail, body):
    mail(body)
    model = FakeModel()
    runner.run(model)
    assert len(model.seen) == 1


@pytest.mark.parametrize('body, reason', [
    ('Our spring offers.\nUnsubscribe', 'automated'), ('Unsere Angebote.\n\nAbmelden', 'automated'),
    ('Unsere Angebote.\nSie möchten keine Newsletter mehr erhalten? Dann antworten Sie kurz.', 'automated'),
    ('Ich kündige, mein letzter Arbeitstag ist Freitag.', 'confidential'),
    ('ขอลางานพรุ่งนี้ค่ะ', 'confidential'), ('A question about my pay.', 'confidential'),
])
def test_these_mails_are_still_skipped(ready, mail, body, reason):
    mail(body)
    runner.run(NoModel())
    state = MailReadState.objects.get()
    assert (state.status, state.reason) == ('skipped', reason)


# ------------------------------------------------------------------ H2b: every change waits

NUMBER = 'My new direct number is +66 2 111 2222.'
ADDRESS = 'Please use ann.new@riverside.example.com from now on.'
COLLEAGUE = 'Ben Placeholder, ben.placeholder@riverside.example.com, is the new chief engineer.'
CHANGES = {
    'number': (NUMBER, {'contact_changes': [contact_change('mobile', '+66 2 111 2222', NUMBER)]}),
    'address': (ADDRESS, {'contact_changes': [contact_change('email', 'ann.new@riverside.example.com', ADDRESS)]}),
    'colleague': (COLLEAGUE, {'new_contacts': [new_contact('Ben Placeholder', 'ben.placeholder@riverside.example.com', COLLEAGUE)]}),
}


@pytest.mark.parametrize('value', [True, None, 'False', 0])
@pytest.mark.parametrize('name', CHANGES)
def test_every_change_waits_while_it_is_on(ready, mail, ann, name, value):
    body, lists = CHANGES[name]
    mail(body)
    with override_settings(MAIL_TO_CRM_ALL_CHANGES_WAIT=value):
        run = runner.run(FakeModel(answer(**lists)))
    assert (run.changes_applied, run.changes_waiting) == (0, 1), run.codes
    waiting = ChangeProposal.objects.get()
    assert waiting.status == 'proposed' and ALL_WAIT in waiting.wait_detail


@pytest.mark.parametrize('name', ['number', 'colleague'])
def test_with_it_off_the_rules_of_today_apply(ready, mail, ann, name):
    body, lists = CHANGES[name]
    mail(body)
    with override_settings(MAIL_TO_CRM_ALL_CHANGES_WAIT=False):
        run = runner.run(FakeModel(answer(**lists)))
    assert (run.changes_applied, run.changes_waiting) == (1, 0), run.codes


def test_a_missing_setting_counts_as_on(settings):
    del settings.MAIL_TO_CRM_ALL_CHANGES_WAIT
    assert conf.all_changes_wait() is True


# ------------------------------------------------------------------ 13: the daily summary


def test_mail_nobody_could_place_is_in_one_case_a_day(ready, people, mail):
    first = mail(PLAIN, matched=())
    run = runner.run(NoModel())
    routed = RoutedCase.objects.get()
    assert (str(routed.company_ref), routed.topic, routed.person) == (OUR_RECORD, 'unclear', people['unclear'])
    text = routed.evidence.get().summary
    assert 'No company in the CRM fits' in text and f'Message {first.pk}.' in text and MAILBOX in text
    for private in ('lobby', 'A question', 'ann.sample', 'Ann Sample'):
        assert private not in text and private not in routed.ticket.subject
    assert run.codes['daily_summary'] == 1 and run.cases_opened == 0

    runner.run(NoModel())  # nothing new: nothing is added
    assert CaseEvidence.objects.count() == 1
    second = mail(PLAIN, matched=())
    runner.run(NoModel())
    assert RoutedCase.objects.count() == 1 and CaseEvidence.objects.count() == 2
    newest = CaseEvidence.objects.order_by('created_at').last().summary
    assert f'Message {second.pk}.' in newest and f'Message {first.pk}.' not in newest


def test_mail_that_was_given_up_or_grew_too_old_is_named(ready, mail):
    earlier = MailReadRun.objects.create(outcome='ok')
    MailReadRun.objects.filter(pk=earlier.pk).update(started_at=timezone.now() - timedelta(days=20))
    late = timezone.now() - timedelta(days=15)
    given_up, old, retried = mail(PLAIN), mail(PLAIN, sent_at=late), mail(PLAIN, sent_at=late)
    private = mail(PLAIN, sent_at=late, subject='Salary for March')
    before_the_start = mail(PLAIN, sent_at=timezone.now() - timedelta(days=40))
    MailReadState.objects.create(message=given_up, status='gave_up', reason='refusal', attempts=3, checked_at=late)
    MailReadState.objects.create(message=retried, status='retry', reason='refusal', attempts=1, checked_at=late)
    runner.run(NoModel())
    status = dict(MailReadState.objects.values_list('pk', 'status'))
    assert status == {given_up.pk: 'gave_up', old.pk: 'too_old', retried.pk: 'too_old', private.pk: 'skipped'}
    text = CaseEvidence.objects.get().summary
    assert '1 x Reading it failed too often' in text and '2 x Not read within 14 days' in text
    for message, named in ((given_up, True), (old, True), (retried, True), (private, False), (before_the_start, False)):
        assert (f'Message {message.pk}.' in text) is named


def close_todays_summary():
    ticket = summaries().get().ticket
    ticket.status = 'resolved'
    ticket.save()


def test_after_the_summary_is_closed_ordinary_mail_waits_until_tomorrow(ready, mail, monkeypatch):
    mail(PLAIN, matched=())
    runner.run(NoModel())
    close_todays_summary()
    late = mail(PLAIN, matched=())
    runner.run(NoModel())
    assert summaries().count() == 1 and MailReadState.objects.get(pk=late.pk).reported_at is None
    tomorrow = timezone.localdate() + timedelta(days=1)
    monkeypatch.setattr('mail_to_crm.summary.timezone.localdate', lambda *args: tomorrow)
    runner.run(NoModel())
    newest = summaries().get(ticket__status='assigned')
    assert f'Message {late.pk}.' in newest.evidence.get().summary


@pytest.mark.parametrize('topic, words, quote', [
    ('renewal', 'CANCELLING', CANCEL), ('renewal', 'CONTRACT', 'We have a question about the contract terms.'),
    ('sales', 'PRICES', 'What is the price for two more zones?'), ('finance', 'INVOICE', 'Please send the invoice again.'),
])
def test_after_the_summary_is_closed_these_open_a_new_case_the_same_day(ready, mail, topic, words, quote):
    mail(PLAIN, matched=())
    runner.run(NoModel())
    close_todays_summary()
    waits = mail(PLAIN, matched=())
    mail(PLAIN, sender=STRANGER, sender_name='Stranger')
    held = mail(quote, sender=STRANGER, sender_name='Stranger')
    with override_settings(MAIL_TO_CRM_UNKNOWN_PER_SENDER='1'):
        runner.run(FakeModel(silent(), answer(cases=[case(topic, 'About this.', quote)])))
    assert summaries().count() == 2
    newest = summaries().get(ticket__status='assigned')
    text = newest.evidence.get().summary
    assert words in text and f'Message {held.pk}.' in text and newest.ticket.priority == 'high'
    assert f'Message {waits.pk}.' in text  # a case is opened anyway, so this one need not wait


def test_a_deleted_mail_leaves_no_trace_in_the_summary(ready, mail, django_capture_on_commit_callbacks):
    gone, stays = mail(PLAIN, matched=()), mail(PLAIN, matched=())
    runner.run(NoModel())
    row = CaseEvidence.objects.get()
    assert gone.rfc_message_id.partition('@')[0] in row.summary
    with django_capture_on_commit_callbacks(execute=True):
        purge_messages([gone.pk])
    row.refresh_from_db()
    assert gone.rfc_message_id.partition('@')[0] not in row.summary and str(gone.pk) not in row.summary
    assert stays.rfc_message_id.partition('@')[0] in row.summary and f'Message {stays.pk}.' in row.summary


def test_without_anything_to_tell_there_is_no_summary(ready, mail):
    mail('Thank you, all good here.')
    runner.run(FakeModel())
    assert RoutedCase.objects.count() == 0


def test_a_summary_that_fails_leaves_the_run_as_it_is(ready, mail, monkeypatch):
    mail(PLAIN, matched=())
    real = runner.write_summary

    def broken(*args):
        real(*args)
        raise RuntimeError('lobby')

    monkeypatch.setattr(runner, 'write_summary', broken)
    run = runner.run(NoModel())
    assert run.outcome == 'ok' and run.lock is None and run.codes['daily_summary_failed'] == 1
    assert run.messages_for_person == 1 and RoutedCase.objects.count() == 0
    monkeypatch.setattr(runner, 'write_summary', real)
    runner.run(NoModel())
    assert summaries().count() == 1  # nothing was lost


# ------------------------------------------------------------------ 14: senders the CRM does not know


def test_an_address_at_a_shared_domain_has_a_line_of_its_own(ready, mailbox):
    from mail_capture.models import UnmatchedSender
    now = timezone.now()
    rows = {reason: UnmatchedSender.objects.create(
        address=f'{reason}@group.example.com', domain='group.example.com', first_seen=now, last_seen=now, message_count=1,
        message_keys=[[reason, MAILBOX]], mailboxes=[MAILBOX], samples=[{'k': reason, 'm': MAILBOX, 's': 'Hello'}],
        reason=reason, expires_at=now + timedelta(days=30)) for reason in ('shared_domain', 'domain_match', 'unknown')}
    runner.run(NoModel())
    text = summaries().get().evidence.get().summary
    assert f'Entry {rows["shared_domain"].pk}' in text and 'group.example.com' not in text
    assert f'{MAILBOX}: 1 address' in text and f'{MAILBOX}: 1 addresses' not in text
    assert str(rows['domain_match'].pk) not in text and str(rows['unknown'].pk) not in text


def test_three_cases_per_unknown_sender(ready, mail):
    messages = [mail(PLAIN, sender=STRANGER, sender_name='Stranger') for _ in range(4)]
    run = runner.run(FakeModel(silent()))
    assert (run.messages_done, run.cases_opened, run.messages_for_person) == (3, 3, 1), run.codes
    held = MailReadState.objects.get(status='for_person')
    assert held.reason == 'limit_other'
    assert f'Message {held.pk}.' in summaries().get().evidence.get().summary
    assert held.pk in {message.pk for message in messages}
    assert runner.run(NoModel()).calls == 0  # it is not read and paid for again


def test_a_cancellation_over_the_limit_is_named_clearly(ready, mail):
    mail(PLAIN, sender=STRANGER, sender_name='Stranger')
    mail(CANCEL, sender=STRANGER, sender_name='Stranger')
    with override_settings(MAIL_TO_CRM_UNKNOWN_PER_SENDER='1'):
        run = runner.run(FakeModel(silent(), answer(cases=[case('renewal', 'Wants to cancel.', CANCEL, 'high')])))
    assert run.cases_opened == 1 and run.codes['limit_contract'] == 1
    routed = summaries().get()
    text = routed.evidence.get().summary
    assert 'CANCELLING' in text and routed.ticket.priority == 'high'
    assert 'We want' not in text and STRANGER not in text


def test_the_limit_per_company_counts_all_unknown_senders(ready, mail):
    for number in range(3):
        mail(PLAIN, sender=f'stranger-{number}@elsewhere.example.com', sender_name='Stranger')
    with override_settings(MAIL_TO_CRM_UNKNOWN_PER_COMPANY='2'):
        run = runner.run(FakeModel(silent()))
    assert (run.cases_opened, run.messages_for_person) == (2, 1)


def test_the_limit_counts_24_hours(ready, mail):
    mail(PLAIN, sender=STRANGER, sender_name='Stranger')
    with override_settings(MAIL_TO_CRM_UNKNOWN_PER_SENDER='1'):
        runner.run(FakeModel(silent()))
        MailReadState.objects.update(checked_at=timezone.now() - timedelta(hours=25))
        mail(PLAIN, sender=STRANGER, sender_name='Stranger')
        assert runner.run(FakeModel(silent())).cases_opened == 1


def test_known_senders_have_no_such_limit(ready, mail, ann):
    mail(PLAIN), mail(PLAIN)
    with override_settings(MAIL_TO_CRM_UNKNOWN_PER_SENDER='1', MAIL_TO_CRM_UNKNOWN_PER_COMPANY='1'):
        assert runner.run(FakeModel(silent())).cases_opened == 2


def test_one_mail_of_an_unknown_sender_is_one_case(ready, mail):
    invoice = 'Please send the invoice for January again.'
    mail(f'{PLAIN}\n{invoice}', sender=STRANGER, sender_name='Stranger')
    run = runner.run(FakeModel(answer(cases=[
        case('technical', 'Music stopped.', PLAIN), case('finance', 'Wants the January invoice again.', invoice)])))
    assert run.cases_opened == 1
    routed = RoutedCase.objects.get()
    text = routed.evidence.get().summary
    assert routed.topic == 'finance' and 'Music stopped.' in text and 'Wants the January invoice again.' in text


@pytest.mark.parametrize('topics, code', [
    (['renewal'], 'limit_contract'), (['technical', 'renewal'], 'limit_contract'),
    (['renewal', 'sales'], 'limit_contract_and_money'), (['sales'], 'limit_money'), (['technical', 'finance'], 'limit_money'),
    (['technical'], 'limit_other'), (['unclear'], 'limit_not_sure'),
])
def test_the_code_keeps_what_the_mail_is_about(topics, code):
    assert limit_code([CaseFinding(topic, 'x', 'medium', '') for topic in topics]) == code


def test_the_code_keeps_a_doubt_about_cancelling():
    topic, words = MONEY_OR_CONTRACT['unsure']
    found = [CaseFinding(topic, words, 'medium', ''), CaseFinding('finance', 'x', 'medium', '')]
    assert limit_code(found) == 'limit_not_sure'


# ------------------------------------------------------------------ 15: the service account


@pytest.mark.parametrize('flag', ['is_staff', 'is_superuser'])
def test_the_account_may_not_have_admin_rights(ready, flag):
    setattr(ready, flag, True)
    ready.save()
    assert ['staff or superuser' in problem for problem in conf.problems()] == [True]


def test_the_account_may_not_be_the_person_in_a_rule(ready):
    CaseRoutingRule.objects.filter(topic='technical').update(person=ready, is_active=False)
    assert ['person in a routing rule' in problem for problem in conf.problems()] == [True]


def test_a_missing_entry_for_automatic_changes_is_only_a_note(ready):
    def dry_run():
        out = io.StringIO()
        call_command('read_captured_mail', '--dry-run', stdout=out)
        return out.getvalue()

    assert conf.notices() == [] and 'Note:' not in dry_run()
    with override_settings(AGENT_AUTO_APPLY_USERNAMES=[]):
        assert conf.problems() == [] and len(conf.notices()) == 1
        assert 'Note: The service account is not in AGENT_AUTO_APPLY_USERNAMES' in dry_run()

"""From a stored message to an applied change, a waiting change and an opened case; stops and reruns."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import transaction
from django.test import override_settings
from django.utils import timezone

from agent_inbox.models import Activity, ChangeProposal
from case_routing.models import CaseEvidence, RoutedCase
from crm_app.models import AuditLog, Contact, Task, Ticket
from mail_to_crm import handover, runner
from mail_to_crm.claude_model import ModelProblem
from mail_to_crm.models import MailReadRun, MailReadState
from mail_to_crm.tests.conftest import ANN, MAILBOX
from mail_to_crm.tests.fake import (
    COST, HIGHEST, FakeModel, NoModel, answer, case, contact_change, deal_step, new_contact, note, task,
)

BODY = ('Dear team,\n\nMy new direct number is +66 2 111 2222. Our colleague Ben Placeholder, '
        'ben.placeholder@riverside.example.com, is the new chief engineer.\n'
        'The music in the lobby has stopped since this morning.\n\nKind regards,\nAnn')
QUOTE_PHONE = 'My new direct number is +66 2 111 2222.'
QUOTE_BEN = 'Our colleague Ben Placeholder, ben.placeholder@riverside.example.com, is the new chief engineer.'
QUOTE_MUSIC = 'The music in the lobby has stopped since this morning.'


def full_answer():
    return answer(
        contact_changes=[contact_change('mobile', '+66 2 111 2222', QUOTE_PHONE)],
        new_contacts=[new_contact('Ben Placeholder', 'ben.placeholder@riverside.example.com', QUOTE_BEN)],
        cases=[case('technical', 'The music in the lobby has stopped.', QUOTE_MUSIC, 'high')])


def everything():
    return {model.__name__: model.objects.count() for model in (
        Activity, ChangeProposal, RoutedCase, CaseEvidence, Ticket, Task, Contact, AuditLog, MailReadRun, MailReadState)}


def test_from_a_stored_message_to_a_change_a_waiting_change_and_a_case(ready, people, mail, ann, company):
    Contact.objects.create(company=company, name='Carl Specimen', email='carl.specimen@riverside.example.com')  # gets documents
    message = mail(BODY + '\nCarl Specimen has a new mobile: +66 2 333 4444.')
    data = full_answer()
    data['contact_changes'].append(
        contact_change('mobile', '+66 2 333 4444', 'Carl Specimen has a new mobile: +66 2 333 4444.', contact='c2'))

    run = runner.run(FakeModel(data))

    assert (run.outcome, run.reason) == ('ok', '')
    assert (run.changes_applied, run.changes_waiting, run.cases_opened) == (2, 1, 1), run.codes
    ann.refresh_from_db()
    assert ann.mobile == '+6621112222'
    assert Contact.objects.get(name='Ben Placeholder').company == company
    waiting = ChangeProposal.objects.get(status='proposed')
    assert waiting.wait_code == 'needs_click' and waiting.patch == {'mobile': '+6623334444'}
    assert Contact.objects.get(name='Carl Specimen').mobile == ''

    activity = Activity.objects.get()
    assert (activity.recorded_by, activity.recorded_via, activity.direction) == (ready, 'job', 'inbound')
    assert activity.source_ref == message.rfc_message_id and activity.restricted
    routed = RoutedCase.objects.get()
    assert (routed.topic, routed.ticket.priority, routed.person) == ('technical', 'high', people['technical'])
    evidence = routed.evidence.get()
    assert (evidence.source_ref, evidence.quote) == (message.rfc_message_id, QUOTE_MUSIC)
    assert routed.matter_key == f'mail:{message.conversation_id}' and routed.ticket.contact == ann

    assert (run.messages_done, run.calls, run.input_tokens, run.output_tokens) == (1, 1, 1000, 200)
    assert run.cost_usd == COST and run.lock is None and run.finished_at
    assert MailReadState.objects.get().status == 'done'


def test_a_second_run_creates_nothing_new(ready, mail):
    mail(BODY)
    runner.run(FakeModel(full_answer()))
    before = everything()
    run = runner.run(NoModel())
    assert everything() == {**before, 'MailReadRun': before['MailReadRun'] + 1}
    assert run.calls == run.messages_done == 0


def test_reading_the_same_message_again_creates_nothing_new(ready, mail):
    """Even when the memory of the first reading is lost."""
    mail(BODY)
    runner.run(FakeModel(full_answer()))
    before = everything()
    MailReadState.objects.all().delete()
    run = runner.run(FakeModel(full_answer()))
    assert everything() == {**before, 'MailReadRun': before['MailReadRun'] + 1}
    assert run.calls == 1 and run.cases_opened == 0 and run.outcome == 'ok', run.codes


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('stop_at', ['first_case', 'state'])
def test_a_stop_halfway_leaves_nothing_and_the_rerun_has_no_duplicates(ready, mail, monkeypatch, stop_at):
    mail(BODY)
    before = everything()

    class Killed(BaseException):
        pass

    def killed(*args, **kwargs):
        raise Killed

    with monkeypatch.context() as patch:
        if stop_at == 'first_case':  # the activity and two changes are written by then
            patch.setattr(handover, 'open_or_update_case', killed)
        else:
            patch.setattr(MailReadState.objects.__class__, 'update_or_create', killed)
        with pytest.raises(Killed):
            runner.run(FakeModel(full_answer()))
    stopped = MailReadRun.objects.get()
    assert (stopped.outcome, stopped.lock, stopped.changes_applied) == ('interrupted', None, 0)
    assert stopped.calls == 1  # the call was made, so it counts
    assert everything() == {**before, 'MailReadRun': 1}

    run = runner.run(FakeModel(full_answer()))
    assert (run.changes_applied, run.cases_opened) == (2, 1)
    assert Activity.objects.count() == RoutedCase.objects.count() == CaseEvidence.objects.count() == 1
    assert Contact.objects.filter(name='Ben Placeholder').count() == 1


def test_two_matters_in_one_mail_are_two_cases_and_the_thread_goes_on(ready, mail):
    first = mail(BODY + '\nPlease also send the invoice for January again.')
    model = FakeModel(answer(cases=[
        case('technical', 'Music stopped.', QUOTE_MUSIC),
        case('technical', 'It is the lobby.', 'The music in the lobby has stopped'),
        case('finance', 'Wants the January invoice again.', 'Please also send the invoice for January again.')]))
    assert runner.run(model).cases_opened == 2
    refs = set(CaseEvidence.objects.values_list('source_ref', flat=True))
    assert refs == {first.rfc_message_id, f'{first.rfc_message_id}#technical'}

    mail('The lobby is still silent today.', conversation=first.conversation)
    run = runner.run(FakeModel(answer(cases=[case('technical', 'Still silent.', 'The lobby is still silent today.')])))
    assert (run.cases_opened, run.cases_updated, RoutedCase.objects.count()) == (0, 1, 2)
    assert RoutedCase.objects.get(topic='technical').evidence.count() == 2


def test_notes_tasks_and_deal_steps(ready, mail, company, deal):
    day = (timezone.localtime() + timedelta(days=5)).date().isoformat()
    message = mail('We open a second pool in spring. I will send you the floor plan. '
                   'Attached is the quotation for the pool bar.', sender=MAILBOX, sender_name='Our Colleague', to=(ANN,),
                   direction='outbound')
    run = runner.run(FakeModel(answer(
        notes=[note('A second pool opens in spring.', 'We open a second pool in spring.')],
        tasks=[task('Send the floor plan', 'I will send you the floor plan.', due_date=day)],
        deal_steps=[deal_step('Attached is the quotation for the pool bar.', 'Quotation Sent', day)])))
    assert (run.changes_applied, run.changes_waiting) == (1, 2), run.codes
    company.refresh_from_db(), deal.refresh_from_db()
    assert not company.notes
    assert 'read by AI: A second pool opens in spring.' in ChangeProposal.objects.get(kind='note').patch['notes']
    assert deal.stage == 'Quotation Sent' and deal.follow_up_date.isoformat() == day
    assert ChangeProposal.objects.get(kind='task').patch['due_date'].startswith(day)
    assert Activity.objects.get().direction == message.direction == 'outbound'


def test_with_automatic_changes_off_everything_waits(ready, mail):
    mail(BODY)
    with override_settings(AGENT_AUTO_APPLY_ENABLED=False):
        run = runner.run(FakeModel(full_answer()))
    assert (run.changes_applied, run.changes_waiting, run.cases_opened) == (0, 2, 1)


def test_a_mail_without_findings_stores_no_copy_of_it(ready, mail):
    mail('Thank you, all good here.')
    run = runner.run(FakeModel(answer()))
    assert run.messages_done == 1 and run.codes == {'no_findings': 1}
    assert Activity.objects.count() == 0


# ------------------------------------------------------------------ what goes wrong while passing on


def test_a_purged_source_is_never_tried_again(ready, mail):
    from agent_inbox.redaction import redact_for_source
    message = mail(BODY)
    redact_for_source('gmail', message.rfc_message_id)
    runner.run(FakeModel(full_answer()))
    state = MailReadState.objects.get()
    assert (state.status, state.reason) == ('skipped', 'source_redacted')
    assert Activity.objects.filter(body__gt='').count() == RoutedCase.objects.count() == 0
    runner.run(NoModel())


def test_a_message_purged_while_the_model_reads_stores_nothing(ready, mail):
    message = mail(BODY)

    def purge(_):
        message.delete()
        return full_answer()

    run = runner.run(FakeModel(purge))
    assert run.codes == {'purged_meanwhile': 1}
    assert Activity.objects.count() == RoutedCase.objects.count() == MailReadState.objects.count() == 0


def test_a_private_label_set_while_the_model_reads_stores_nothing(ready, mail, mailbox):
    message = mail(BODY)
    mailbox.enforced_label_ids = {'private': ['Label_9']}
    mailbox.save()

    def label(_):
        message.copies.update(label_ids=['INBOX', 'Label_9'])
        return full_answer()

    runner.run(FakeModel(label))
    assert MailReadState.objects.get().reason == 'private_label'
    assert Activity.objects.count() == RoutedCase.objects.count() == 0


def test_a_mail_another_agent_recorded_gives_cases_but_no_changes(ready, mail, company):
    from django.contrib.auth import get_user_model

    from agent_inbox.activities import record_activity
    message = mail(BODY)
    other = get_user_model().objects.create_user(username='other-agent', password='test-only-password')
    with override_settings(AGENT_INBOX_AGENT_USERNAMES=['mail-reader', 'other-agent']):
        record_activity(other, {
            'idempotency_key': 'other-agent-1', 'company_id': str(company.pk), 'kind': 'email', 'direction': 'inbound',
            'occurred_at': message.sent_at.isoformat(), 'summary': 'x', 'source_system': 'gmail',
            'source_ref': message.rfc_message_id}, via='mcp')
        run = runner.run(FakeModel(full_answer()))
    assert run.cases_opened == 1 and ChangeProposal.objects.count() == 0
    assert run.codes['changes_not_passed_on'] == 1


def test_the_daily_cap_of_the_change_queue_ends_the_run_without_blame(ready, mail):
    mail(BODY)
    with override_settings(CHANGE_PROPOSALS_DAILY_CAP='1'):
        run = runner.run(FakeModel(full_answer()))
    assert (run.outcome, run.reason) == ('stopped', 'daily_cap')
    assert Activity.objects.count() == ChangeProposal.objects.count() == MailReadState.objects.count() == 0
    assert runner.run(FakeModel(full_answer())).cases_opened == 1


def test_an_error_in_the_code_undoes_one_message_and_goes_on(ready, mail, monkeypatch, caplog):
    first, second = mail(BODY), mail('The bar is silent as well.')
    real = handover.submit_change

    def broken(*args, **kwargs):
        real(*args, **kwargs)
        raise RuntimeError(BODY)

    monkeypatch.setattr(handover, 'submit_change', broken)
    run = runner.run(FakeModel(full_answer(), answer(cases=[case('technical', 'Silent.', 'The bar is silent as well.')])))
    assert run.outcome == 'ok' and (run.messages_failed, run.messages_done) == (1, 1)
    assert MailReadState.objects.get(pk=first.pk).reason == 'error_RuntimeError'
    assert MailReadState.objects.get(pk=second.pk).status == 'done'
    assert Activity.objects.count() == 1 and ChangeProposal.objects.count() == 0
    assert 'lobby' not in caplog.text and 'lobby' not in str(run.codes)


def test_without_an_owner_for_the_case_the_message_is_tried_again(ready, people, mail):
    mail(BODY)
    for person in people.values():
        type(person).objects.filter(pk=person.pk).update(is_active=False)
    runner.run(FakeModel(full_answer()))
    state = MailReadState.objects.get()
    assert (state.status, state.reason, state.attempts) == ('retry', 'case_no_owner', 1)
    assert Activity.objects.count() == 0


# ------------------------------------------------------------------ limits, failures and one run at a time


def test_the_limits(ready, mail):
    for _ in range(4):
        mail('Thank you, all good here.')
    with override_settings(MAIL_TO_CRM_PER_RUN='1'):
        run = runner.run(FakeModel())
        assert (run.calls, run.outcome, run.reason) == (1, 'ok', 'per_run')
    with override_settings(MAIL_TO_CRM_DAILY_MESSAGES='2'):
        run = runner.run(FakeModel())
        assert (run.calls, run.outcome, run.reason) == (1, 'stopped', 'daily_messages')
        run = runner.run(NoModel())
        assert (run.calls, run.reason) == (0, 'daily_messages')
    # two calls cost 0.06; the next could cost 0.10
    with override_settings(MAIL_TO_CRM_DAILY_USD='0.15'):
        assert runner.run(NoModel()).reason == 'daily_usd'
    with override_settings(MAIL_TO_CRM_DAILY_USD='0.16'):
        run = runner.run(FakeModel())
        assert (run.calls, run.reason) == (1, 'daily_usd')
    MailReadRun.objects.update(updated_at=timezone.now() - timedelta(hours=25))
    with override_settings(MAIL_TO_CRM_DAILY_USD='0.16'):
        assert runner.run(FakeModel()).calls == 1


def test_a_mail_dearer_than_the_daily_limit_does_not_block_the_others(ready, mail):
    mail('Thank you, all good here.')
    with override_settings(MAIL_TO_CRM_DAILY_USD='0.05'):
        run = runner.run(NoModel())
    assert run.outcome == 'ok' and MailReadState.objects.get().reason == 'dearer_than_daily_limit'


@pytest.mark.parametrize('code', ['refusal', 'cut_off', 'schema_failed', 'not_json', 'timeout'])
def test_a_failed_reading_creates_nothing_and_is_tried_a_few_times(ready, mail, code):
    mail(BODY)
    for attempt, status in ((1, 'retry'), (2, 'retry'), (3, 'gave_up')):
        run = runner.run(FakeModel(ModelProblem(code, input_tokens=10, cost=Decimal('0.01'))))
        state = MailReadState.objects.get()
        assert (state.status, state.reason, state.attempts) == (status, code, attempt)
        assert run.outcome == 'ok' and run.cost_usd == Decimal('0.01') and run.messages_failed == 1
    assert runner.run(NoModel()).calls == 0
    assert Activity.objects.count() == ChangeProposal.objects.count() == 0
    assert not RoutedCase.objects.exclude(matter_key__startswith='mail-summary:').exists()
    assert runner.try_again() == 1
    assert runner.run(FakeModel(full_answer())).messages_done == 1


def test_an_unknown_cost_counts_as_the_highest(ready, mail):
    mail(BODY)
    assert runner.run(FakeModel(ModelProblem('timeout', cost=None))).cost_usd == HIGHEST


@pytest.mark.parametrize('bad', ['text', [], {'cases': []}, {**answer(), 'delete_company': []}, {**answer(), 'cases': 'x'}])
def test_an_answer_of_another_shape_creates_nothing(ready, mail, bad):
    mail(BODY)
    runner.run(FakeModel(bad))
    assert MailReadState.objects.get().reason == 'answer_not_usable'
    assert Activity.objects.count() == 0


def test_a_refused_key_ends_the_run_and_blames_no_message(ready, mail):
    mail(BODY), mail(BODY)
    run = runner.run(FakeModel(ModelProblem('key_or_model_refused', stop=True, attempt=False)))
    assert (run.outcome, run.reason, run.calls) == ('stopped', 'key_or_model_refused', 1)
    assert MailReadState.objects.count() == 0


def test_three_failures_in_a_row_end_the_run(ready, mail):
    for _ in range(5):
        mail(BODY)
    run = runner.run(FakeModel(ModelProblem('refusal')))
    assert (run.outcome, run.reason, run.calls) == ('error', 'failed_in_a_row', 3)


def test_only_one_run_at_a_time(ready, mail):
    going = MailReadRun.objects.create(lock='reader')
    with pytest.raises(runner.NotReady, match='Another run'):
        runner.run(NoModel())
    MailReadRun.objects.filter(pk=going.pk).update(updated_at=timezone.now() - timedelta(minutes=16))
    assert runner.run(FakeModel()).outcome == 'ok'
    going.refresh_from_db()
    assert (going.outcome, going.lock) == ('interrupted', None)


def test_a_run_that_was_replaced_stores_nothing_more(ready, mail):
    mail(BODY)

    def replaced(_):
        MailReadRun.objects.update(lock=None)
        return full_answer()

    run = runner.run(FakeModel(replaced))
    assert Activity.objects.count() == MailReadState.objects.count() == 0
    assert run.calls == 1


def test_a_token_given_to_the_account_during_the_run_ends_it(ready, mail):
    from rest_framework.authtoken.models import Token
    mail(BODY)

    def token(_):
        with transaction.atomic():
            Token.objects.create(user=ready)
        return full_answer()

    run = runner.run(FakeModel(token))
    assert (run.outcome, run.reason) == ('stopped', 'account_not_allowed')
    assert Activity.objects.count() == 0


def test_switching_it_off_while_the_model_reads_stores_nothing(ready, mail, settings):
    """The switch is asked again right before anything is stored."""
    mail(BODY)

    def off(_):
        settings.MAIL_TO_CRM_ENABLED = False
        return full_answer()

    before = everything()
    run = runner.run(FakeModel(off))
    assert (run.outcome, run.reason, run.calls) == ('stopped', 'switched_off', 1)
    assert everything() == {**before, 'MailReadRun': 1}

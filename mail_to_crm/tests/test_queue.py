"""One bad message never holds up the others, and a fault of the service or the account blames no message."""
from datetime import timedelta

import pytest
from django.test import override_settings
from django.utils import timezone

from mail_capture.models import MailboxCopy
from mail_to_crm import runner
from mail_to_crm.claude_model import ModelProblem
from mail_to_crm.models import MailReadRun, MailReadState
from mail_to_crm.tests.fake import HIGHEST, FakeModel, NoModel, answer

BAD = 'This one breaks the service.'
GOOD = 'Thank you, all good here.'


def down(code='service_unavailable'):
    return ModelProblem(code, cost=None, unsure=True)


def breaks_on(text, code='service_unavailable'):
    return FakeModel(lambda given: down(code) if text in given else answer())


def hours_pass(hours=2):
    """As if everything so far had happened that much earlier."""
    past = timezone.now() - timedelta(hours=hours)
    MailReadState.objects.update(checked_at=past)
    MailReadRun.objects.update(updated_at=past, started_at=past)


@pytest.mark.parametrize('code', runner.UNSURE)
def test_one_bad_message_does_not_block_the_others_and_is_given_up(ready, mail, code):
    bad = mail(BAD)
    others = [mail(GOOD) for _ in range(3)]
    run = runner.run(breaks_on(BAD, code))
    assert (run.outcome, run.messages_done, run.messages_failed, run.calls) == ('ok', 3, 1, 4)
    assert set(MailReadState.objects.filter(status='done').values_list('pk', flat=True)) == {row.pk for row in others}
    for attempts, status in ((2, 'retry'), (3, 'gave_up')):
        hours_pass()
        mail(GOOD)
        assert runner.run(breaks_on(BAD, code)).messages_done == 1
        state = MailReadState.objects.get(pk=bad.pk)
        assert (state.status, state.reason, state.attempts) == (status, code, attempts)


def test_several_bad_messages_do_not_block_the_later_ones(ready, mail):
    for _ in range(4):
        mail(BAD)
    late = mail(GOOD)
    for _ in range(3):
        runner.run(breaks_on(BAD))
    assert MailReadState.objects.get(pk=late.pk).status == 'done'


@pytest.mark.parametrize('code', runner.UNSURE)
def test_a_fault_of_the_service_or_the_account_uses_up_no_attempt(ready, mail, code):
    for _ in range(5):
        mail(GOOD)
    calls = 0
    for _ in range(6):
        run = runner.run(FakeModel(down(code)))
        assert (run.outcome, run.reason) == ('stopped', code)
        calls += run.calls
        hours_pass()
    assert calls == 3 + 5  # three to notice it, then one in each run
    assert not MailReadState.objects.exclude(status='retry', attempts=0).exists()
    assert runner.run(FakeModel()).messages_done == 5


def test_a_billing_error_stops_at_once_without_an_attempt(ready, mail):
    mail(GOOD), mail(GOOD)
    run = runner.run(FakeModel(ModelProblem('billing', stop=True, attempt=False)))
    assert (run.outcome, run.reason, run.calls) == ('stopped', 'billing', 1)
    assert MailReadState.objects.count() == 0


def test_the_only_message_is_not_tried_in_every_run(ready, mail):
    mail(BAD)
    run = runner.run(breaks_on(BAD))
    assert (run.outcome, run.reason, run.cost_usd) == ('stopped', 'service_unavailable', HIGHEST)
    assert runner.run(NoModel()).calls == 0
    hours_pass()
    assert runner.run(breaks_on(BAD)).calls == 1
    assert MailReadState.objects.get().attempts == 0


def test_a_message_given_up_gets_its_chance_at_once_on_request(ready, mail):
    message = mail(GOOD)
    MailReadState.objects.create(message=message, status='gave_up', reason='service_unavailable', attempts=3,
                                 checked_at=timezone.now())
    assert runner.try_again() == 1
    assert runner.run(FakeModel()).messages_done == 1


def test_mail_that_may_not_be_read_does_not_fill_up_the_scan(ready, mail, monkeypatch):
    monkeypatch.setattr(runner, 'SCAN_CAP', 3)
    hidden = [mail(GOOD, labels=('CATEGORY_PROMOTIONS',)) for _ in range(4)]
    late = mail(GOOD)
    for _ in range(2):
        runner.run(FakeModel())
    assert MailReadState.objects.get(pk=late.pk).status == 'done'
    MailboxCopy.objects.filter(message=hidden[0]).update(label_ids=['INBOX'])
    for _ in range(3):
        runner.run(FakeModel())
    assert MailReadState.objects.get(pk=hidden[0].pk).status == 'done'  # the label was taken off


# ------------------------------------------------------------------ failed mail gets its turn, an outage does not use up the day


def failed_before(message, code='answer_not_usable', attempts=1):
    return MailReadState.objects.create(message=message, status='retry', reason=code, attempts=attempts,
                                        checked_at=timezone.now() - timedelta(hours=2))


@pytest.mark.parametrize('per_run, retried', [('1', 1), ('4', 1), ('10', 2)])
def test_a_failed_message_gets_a_place_when_there_is_always_newer_mail(ready, mail, per_run, retried):
    old = [mail(GOOD) for _ in range(3)]
    for message in old:
        failed_before(message)
    for _ in range(12):
        mail(GOOD)
    with override_settings(MAIL_TO_CRM_PER_RUN=per_run):
        run = runner.run(FakeModel())
    assert run.reason == 'per_run' and run.calls == int(per_run)
    assert MailReadState.objects.filter(pk__in=[row.pk for row in old], status='done').count() == retried


def test_the_first_place_that_the_daily_limit_leaves_goes_to_it_too(ready, mail):
    late = failed_before(mail(GOOD))
    MailReadRun.objects.create(outcome='ok', calls=2, finished_at=timezone.now())
    for _ in range(4):
        mail(GOOD)
    with override_settings(MAIL_TO_CRM_DAILY_MESSAGES='3'):
        assert runner.run(FakeModel()).reason == 'daily_messages'
    late.refresh_from_db()
    assert late.status == 'done'


def test_after_an_outage_new_mail_shows_first_whether_it_works_again(ready, mail):
    bad = mail(BAD)
    runner.run(breaks_on(BAD))
    hours_pass()
    mail(GOOD)
    run = runner.run(breaks_on(BAD))
    assert (run.outcome, run.messages_done, run.messages_failed) == ('ok', 1, 1)
    assert MailReadState.objects.get(pk=bad.pk).attempts == 1


def test_a_long_outage_does_not_use_up_the_day(ready, mail):
    for _ in range(9):
        mail(GOOD)
    calls = [runner.run(FakeModel(down())).calls for _ in range(10)]
    assert calls == [3, 1, 1] + [0] * 7
    MailReadRun.objects.update(updated_at=timezone.now() - timedelta(hours=2))
    assert runner.run(FakeModel(down())).calls == 1


def test_a_run_that_waits_out_an_outage_still_says_why(ready, mail):
    for _ in range(6):
        mail(GOOD)
    for _ in range(3):
        runner.run(FakeModel(down()))
    run = runner.run(NoModel())
    assert (run.outcome, run.reason, run.calls) == ('stopped', 'service_unavailable', 0)


# ------------------------------------------------------------------ who gets the blame when a run ends at a limit


@pytest.mark.parametrize('answered, attempts', [(True, 1), (False, 0)])
def test_the_blame_when_a_run_ends_at_a_limit(ready, mail, answered, attempts):
    """Asked, no answer, and then the limit: it was the message only if another one was answered in this run."""
    if answered:
        mail(GOOD)
    bad = mail(BAD)
    mail(GOOD)
    with override_settings(MAIL_TO_CRM_PER_RUN='2' if answered else '1'):
        run = runner.run(breaks_on(BAD))
    assert run.reason == 'per_run'
    assert MailReadState.objects.get(pk=bad.pk).attempts == attempts

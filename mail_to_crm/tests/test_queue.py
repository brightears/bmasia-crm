"""One bad message never holds up the others, and a fault of the service or the account blames no message."""
from datetime import timedelta

import pytest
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

"""Two things at the same moment. SQLite has one writer at a time, so these need PostgreSQL."""
import threading

import pytest
from django.db import connection, connections, transaction

from agent_inbox.models import Activity
from case_routing.models import RoutedCase
from mail_capture.models import MailMessage
from mail_capture.purge import purge_messages
from mail_to_crm import runner
from mail_to_crm.models import MailReadRun, MailReadState
from mail_to_crm.tests.fake import FakeModel, answer, case

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(connection.vendor != 'postgresql', reason='needs PostgreSQL'),
]
QUOTE = 'The music in the lobby has stopped.'


def in_thread(work):
    problems = []

    def go():
        try:
            work()
        except Exception as error:
            problems.append(error)
        finally:
            connections.close_all()

    thread = threading.Thread(target=go)
    thread.start()
    return thread, problems


def test_a_purge_while_the_message_is_stored(ready, mail, monkeypatch):
    """The purge waits, does not fail, and takes away what was stored in the meantime."""
    message = mail(QUOTE)
    real, started = runner.hand_over, []

    def purge():
        with transaction.atomic():
            purge_messages([message.pk])

    def meanwhile(*args):
        passed = real(*args)
        started.append(in_thread(purge))
        started[0][0].join(1.5)
        assert started[0][0].is_alive()  # it waits for this message
        return passed

    monkeypatch.setattr(runner, 'hand_over', meanwhile)
    run = runner.run(FakeModel(answer(cases=[case('technical', 'Silent.', QUOTE)])))
    thread, problems = started[0]
    thread.join(20)
    assert not thread.is_alive() and problems == []
    assert run.messages_done == 1
    assert not MailMessage.objects.filter(pk=message.pk).exists()
    assert not Activity.objects.filter(body__contains='lobby').exists()


def test_two_runs_at_the_same_moment(ready, mail):
    mail(QUOTE)
    both, results = threading.Barrier(2), []

    def go():
        both.wait(10)
        try:
            results.append(runner.run(FakeModel(answer(cases=[case('technical', 'Silent.', QUOTE)]))).outcome)
        except runner.NotReady:
            results.append('refused')

    threads = [in_thread(go) for _ in range(2)]
    for thread, problems in threads:
        thread.join(30)
        assert not thread.is_alive() and problems == []
    assert 'ok' in results
    assert Activity.objects.count() == RoutedCase.objects.count() == MailReadState.objects.count() == 1
    assert not MailReadRun.objects.filter(lock__isnull=False).exists()

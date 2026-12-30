"""A clean-up after a mail purge that fails is noted without content and finished later."""
from datetime import timedelta
from io import StringIO

import pytest
from django.contrib import admin
from django.core.management import CommandError, call_command
from django.db import OperationalError, connection, transaction
from django.utils import timezone

from agent_inbox import redaction
from agent_inbox.activities import record_activity
from agent_inbox.models import Activity, RedactedSource, UnfinishedRedaction
from agent_inbox.tests.conftest import activity_body, make_user

REFS = [f'purge-{n}@mail.example.com' for n in (1, 2, 3)]
SECRET = 'Lobby closes in May'

pytestmark = pytest.mark.django_db(transaction=True)


class _Cause(Exception):
    def __init__(self, pgcode):
        self.pgcode = pgcode


def database_error(pgcode='40P01'):
    error = OperationalError(f'Key (body)=({SECRET}) is in the way')
    error.__cause__ = _Cause(pgcode)
    return error


@pytest.fixture
def mails(company, monkeypatch):
    monkeypatch.setattr(redaction, 'RETRY_PAUSE', 0)
    job = make_user('capture-job')
    for ref in REFS:
        record_activity(job, activity_body(
            company, idempotency_key=f'test:{ref.split("@")[0]}', source_ref=ref, body=SECRET, summary=SECRET),
            via='job')
    return company


@pytest.fixture
def failing(monkeypatch):
    """failing[ref] = the errors its next clean-ups end with, after they have changed the rows."""
    plan, redact, tried = {}, redaction.redact_for_source, []

    def sometimes(system, ref, reason=redaction.DEFAULT_REASON):
        tried.append(ref)
        result = redact(system, ref, reason)
        if plan.get(ref):
            raise plan[ref].pop(0)
        return result
    monkeypatch.setattr(redaction, 'redact_for_source', sometimes)
    plan['tried'] = tried
    return plan


def purge(*refs):
    return redaction.on_mail_purged(source_refs=list(refs), reason='rule')


def left():
    return set(Activity.objects.exclude(body='').values_list('source_ref', flat=True))


def run(*args):
    out = StringIO()
    call_command('retry_failed_redactions', *args, stdout=out)
    return out.getvalue()


def test_one_that_fails_does_not_stop_the_others_and_is_finished_later(mails, failing, caplog):
    failing[REFS[1]] = [ValueError(SECRET), ValueError(SECRET)]
    assert len(purge(*REFS)) == 2
    assert left() == {REFS[1]}
    entry = UnfinishedRedaction.objects.get()
    assert (entry.source_system, entry.source_ref, entry.attempts, entry.last_error) == (
        'gmail', REFS[1], 1, 'ValueError')
    assert failing['tried'].count(REFS[1]) == 1, 'only a lost race is tried again at once'
    with pytest.raises(CommandError):
        run()
    entry.refresh_from_db()
    assert entry.attempts == 2 and left() == {REFS[1]}
    assert SECRET not in caplog.text and SECRET not in str(UnfinishedRedaction.objects.values())
    assert 'cleared=1 failed=0' in run()
    assert left() == set() and not UnfinishedRedaction.objects.exists()
    assert RedactedSource.objects.filter(source_ref=REFS[1]).exists()
    assert 'open=0' in run()


@pytest.mark.parametrize('pgcode', ['40P01', '40001'])
def test_a_lost_race_is_tried_again_at_once(mails, failing, pgcode):
    failing[REFS[0]] = [database_error(pgcode), database_error(pgcode)]
    assert len(purge(REFS[0])) == 1
    assert failing['tried'] == [REFS[0]] * 3
    assert left() == set(REFS[1:]) and not UnfinishedRedaction.objects.exists()


def test_races_are_not_tried_for_ever(mails, failing):
    failing[REFS[0]] = [database_error() for _ in range(9)]
    assert purge(REFS[0]) == []
    entry = UnfinishedRedaction.objects.get()
    assert (entry.attempts, entry.last_error) == (redaction.MAX_TRIES, 'OperationalError')


def test_other_database_errors_are_not_tried_again_at_once(mails, failing):
    failing[REFS[0]] = [database_error('57014')]
    assert purge(REFS[0]) == [] and UnfinishedRedaction.objects.get().attempts == 1


def test_an_interrupted_purge_is_finished_too(mails, failing):
    failing[REFS[0]] = [KeyboardInterrupt()]
    with pytest.raises(KeyboardInterrupt):
        purge(*REFS)
    assert left() == set(REFS)
    assert 'interrupted or being done now=3' in run('--dry-run')
    assert 'cleared=3' in run() and left() == set()


def test_a_dry_run_changes_nothing_and_shows_counts_only(mails, failing):
    failing[REFS[0]] = [ValueError(SECRET)]
    purge(REFS[0])
    before = list(UnfinishedRedaction.objects.values())
    out = run('--dry-run')
    assert out.split() == ['open=1', 'ValueError=1']
    assert list(UnfinishedRedaction.objects.values()) == before and left() == set(REFS)


def test_the_next_purge_finishes_earlier_ones_after_a_while(mails, failing):
    failing[REFS[0]] = [ValueError()]
    purge(REFS[0])
    purge(REFS[1])
    assert left() == {REFS[0], REFS[2]}, 'too soon'
    UnfinishedRedaction.objects.update(last_tried_at=timezone.now() - timedelta(hours=1))
    purge(REFS[2])
    assert left() == set() and not UnfinishedRedaction.objects.exists()


def test_a_failure_inside_a_transaction_neither_breaks_it_nor_gets_lost(mails, failing, monkeypatch):
    redact = redaction.redact_for_source

    def broken(system, ref, reason):
        if ref == REFS[0]:
            with connection.cursor() as cursor:
                cursor.execute('SELECT * FROM no_such_table_here')
        return redact(system, ref, reason)
    monkeypatch.setattr(redaction, 'redact_for_source', broken)
    failing[REFS[1]] = [database_error()]
    with transaction.atomic():
        type(mails).objects.filter(pk=mails.pk).update(notes='Written before')
        assert len(purge(*REFS)) == 1
        type(mails).objects.filter(pk=mails.pk).update(city='Written after')
    mails.refresh_from_db()
    assert (mails.notes, mails.city) == ('Written before', 'Written after')
    assert left() == set(REFS[:2])
    assert dict(UnfinishedRedaction.objects.values_list('source_ref', 'attempts')) == {REFS[0]: 1, REFS[1]: 1}


def test_a_failure_is_noted_even_when_it_could_not_be_stored_first(mails, failing, monkeypatch):
    monkeypatch.setattr(redaction, '_store_unfinished', lambda *args: False)
    failing[REFS[0]] = [ValueError()]
    assert len(purge(*REFS)) == 2
    assert UnfinishedRedaction.objects.get().source_ref == REFS[0]


@pytest.mark.skipif(connection.vendor != 'postgresql', reason='ends the session on the server')
def test_a_lost_connection_costs_one_clean_up_not_the_rest(mails, monkeypatch):
    redact = redaction.redact_for_source

    def cut_off(system, ref, reason):
        if ref == REFS[0]:
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_terminate_backend(pg_backend_pid())')
        return redact(system, ref, reason)
    monkeypatch.setattr(redaction, 'redact_for_source', cut_off)
    assert len(purge(*REFS)) == 2
    assert left() == {REFS[0]} and UnfinishedRedaction.objects.get().attempts == 1


def test_an_administrator_can_look_but_not_change(rf):
    shown = admin.site._registry[UnfinishedRedaction]
    request = rf.get('/')
    assert not (shown.has_add_permission(request) or shown.has_change_permission(request)
                or shown.has_delete_permission(request))
    assert {field.name for field in UnfinishedRedaction._meta.fields} == {
        'id', 'source_system', 'source_ref', 'attempts', 'last_error', 'created_at', 'last_tried_at'}


# ------------------------------------------------------------------ the signals inside the transaction


def test_the_setting_names_one_signal_and_the_others_stand_on_it(mails):
    from django.dispatch import Signal

    from mail_capture import signals
    for name, receiver in (('purging', redaction.on_mail_purging), ('text_removed', redaction.on_text_removed)):
        assert receiver in getattr(signals.mail_purged, name)._live_receivers(None)[0]
    plain = Signal()  # one without the others, from another sender
    signals.plain_for_test = plain
    try:
        assert redaction.connect_purge_signal('mail_capture.signals.plain_for_test')
    finally:
        del signals.plain_for_test
    plain.send(sender='test', source_refs=REFS[:1])
    assert left() == set(REFS[1:]) and not UnfinishedRedaction.objects.exists()


def test_storing_the_references_does_not_clean_up_and_keeps_what_is_known(mails):
    UnfinishedRedaction.objects.create(source_system='gmail', source_ref=REFS[0], attempts=2, last_error='ValueError',
                                       last_tried_at=timezone.now() - timedelta(days=1))
    redaction.on_mail_purging(source_refs=REFS[:2])
    assert left() == set(REFS)
    assert dict(UnfinishedRedaction.objects.values_list('source_ref', 'attempts')) == {REFS[0]: 2, REFS[1]: 0}
    assert not redaction.retry_unfinished(older_than=timedelta(hours=1))['cleared'], 'its clean-up starts now'


def test_removed_text_leaves_the_rest_and_other_mails(mails):
    with transaction.atomic():  # as its sender does; Postgres refuses the row locks without one
        assert redaction.on_text_removed(source_refs=[REFS[0], 'unknown@mail.example.com']) == 1
    assert left() == set(REFS[1:])
    row = Activity.objects.get(source_ref=REFS[0])
    assert row.summary == SECRET and not row.is_redacted and not RedactedSource.objects.exists()


@pytest.mark.parametrize('ref', ['a@' + '\u0130' * 498, '<a@' + '\u0130' * 498 + '>', '\ud800' * 500, 'a@' + '\u0130' * 600],
                         ids=['longest', 'in brackets', 'lone surrogates', 'too long'])
def test_a_stored_reference_fits_its_column(ref):
    redaction.on_mail_purging(source_refs=[ref])
    stored = UnfinishedRedaction.objects.get().source_ref
    assert len(stored) <= UnfinishedRedaction._meta.get_field('source_ref').max_length
    assert redaction._canonical_ref('gmail', stored) == stored and redaction.is_redacted_source(stored)

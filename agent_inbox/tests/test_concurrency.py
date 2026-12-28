"""Concurrent identical writes on PostgreSQL: one row, every caller gets the same answer."""
import threading
from datetime import timedelta

import pytest
from django.db import connection, connections
from django.test import override_settings
from django.utils import timezone

from agent_inbox.activities import record_activity
from agent_inbox.models import Activity, ChangeProposal
from agent_inbox.proposals import create_proposal
from agent_inbox.tests.conftest import PROPOSALS, activity_body, make_user, seen_of, session_client

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(connection.vendor != 'postgresql', reason='row locking needs PostgreSQL'),
]

THREADS = 6


def run_together(target):
    barrier = threading.Barrier(THREADS)
    results, errors = [], []

    def worker():
        try:
            barrier.wait()
            results.append(target())
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=worker) for _ in range(THREADS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert errors == []
    return results


def test_identical_activity_writes_store_one_row(agent, company):
    body = activity_body(company)
    results = run_together(lambda: record_activity(agent, dict(body), via='rest'))
    assert Activity.objects.count() == 1
    stored = Activity.objects.get()
    assert {activity.pk for activity, _ in results} == {stored.pk}
    assert sorted(replayed for _, replayed in results) == [False] + [True] * (THREADS - 1)


def test_identical_proposals_store_one_row(agent, company):
    body = {'kind': 'field_update', 'target_collection': 'company', 'target_id': str(company.pk),
            'patch': {'phone': '+66 2 111 2222'}, 'evidence_quote': 'new number +66 2 111 2222'}
    results = run_together(lambda: create_proposal(agent, dict(body), via='rest'))
    assert ChangeProposal.objects.count() == 1
    assert len({proposal.pk for proposal, _ in results}) == 1
    assert sorted(replayed for _, replayed in results) == [False] + [True] * (THREADS - 1)


def test_concurrent_accepts_apply_once(agent, person, company):
    from crm_app.models import AuditLog
    proposal, _ = create_proposal(agent, {
        'kind': 'field_update', 'target_collection': 'company', 'target_id': str(company.pk),
        'patch': {'phone': '+66 2 111 2222'}, 'evidence_quote': 'new number',
    }, via='rest')
    path = f'{PROPOSALS}{proposal.pk}/accept/'
    body = {'seen_version': seen_of(proposal.pk)}
    statuses = run_together(lambda: session_client(person).post(path, body, format='json').status_code)
    assert sorted(statuses) == [200] + [409] * (THREADS - 1)
    assert AuditLog.objects.filter(model_name='Company', record_id=str(company.pk)).count() == 1
    proposal.refresh_from_db()
    assert proposal.status == 'accepted'


# ------------------------------------------------------------------ applied automatically


SITES = [f'https://site-{n}.example.com' for n in range(THREADS)]
SAID = f'as written: {" ".join(SITES)}'
AUTOMATIC = override_settings(
    AGENT_AUTO_APPLY_ENABLED=True, AGENT_AUTO_APPLY_USERNAMES=['theo', 'lyra'],
    AGENT_INBOX_TRUSTED_RECORDER_USERNAMES=['mail-reader'], CAPTURE_INTERNAL_DOMAINS=['ours.example.com'])


def _captured(company, number=1):
    """One message as the server's mail reader would record it."""
    return record_activity(make_user('mail-reader'), activity_body(
        company, idempotency_key=f'test:race-0000{number}', source_ref=f'race-{number}@mail.example.com', body=SAID),
        via='job')[0]


def _automatic(company, message, patch, kind='field_update'):
    target = ({'company_id': str(company.pk)} if kind == 'task'
              else {'target_collection': 'company', 'target_id': str(company.pk)})
    return {'kind': kind, **target, 'patch': patch, 'evidence_quote': SAID,
            'activity_id': str(message.pk)}


def _settle(company):
    from crm_app.models import AuditLog
    long_ago = timezone.now() - timedelta(days=90)
    type(company).objects.filter(pk=company.pk).update(updated_at=long_ago)
    row = AuditLog.objects.create(action='CREATE', model_name='Company', record_id=str(company.pk),
                                  changes={'website': {'old': None, 'new': company.website}})
    AuditLog.objects.filter(pk=row.pk).update(timestamp=long_ago)


@AUTOMATIC
def test_the_same_automatic_task_at_once_is_created_once(agent, company):
    from crm_app.models import Task
    body = _automatic(company, _captured(company), {'title': 'Call back'}, kind='task')
    run_together(lambda: create_proposal(agent, dict(body), via='job'))
    assert Task.objects.count() == 1


@AUTOMATIC
def test_two_agents_writing_one_field_at_once_never_overwrite_unseen(agent, other_agent, company):
    from crm_app.models import AuditLog
    _settle(company)
    message = _captured(company)
    sites = iter(zip([agent, other_agent] * 3, SITES))
    lock = threading.Lock()

    def write():
        with lock:
            user, site = next(sites)
        return create_proposal(user, _automatic(company, message, {'website': site}), via='job')
    run_together(write)
    company.refresh_from_db()
    rows = list(AuditLog.objects.filter(
        model_name='Company', record_id=str(company.pk), action='UPDATE').order_by('timestamp'))
    # Stored at the same moment they are rivals, and all wait. One that was applied before the
    # next was stored may be followed by that one. So there may be no write at all.
    seen = 'https://riverside.example.com'
    for row in rows:  # each write started from what the one before it left
        assert row.changes['website']['before'] == seen
        seen = row.changes['website']['after']
    assert company.website == seen
    assert ChangeProposal.objects.filter(status='auto_applied').count() == len(rows)
    assert ChangeProposal.objects.count() == THREADS
    others = ChangeProposal.objects.exclude(status='auto_applied')
    assert not others.exclude(status='superseded').exclude(status='proposed', wait_code='conflict').exists()


@pytest.fixture
def all_stored_first(monkeypatch):
    """No change is tried before every one of them is stored: the worst case, every time."""
    from agent_inbox import auto_apply
    barrier, attempt = threading.Barrier(THREADS), auto_apply.attempt

    def together(proposal):
        barrier.wait(20)
        return attempt(proposal)
    monkeypatch.setattr(auto_apply, 'attempt', together)


def _six_agents():
    return [make_user(name, role='Admin') for name in AGENTS]


AGENTS = ['theo', 'lyra', 'cira', 'vera', 'riff', 'cara']


@AUTOMATIC
@override_settings(AGENT_AUTO_APPLY_USERNAMES=AGENTS)
def test_different_values_stored_at_once_all_wait_for_a_person(all_stored_first, company):
    _settle(company)
    message = _captured(company)
    turns = iter(zip(_six_agents(), SITES))
    lock = threading.Lock()

    def write():
        with lock:
            user, site = next(turns)
        return create_proposal(user, _automatic(company, message, {'website': site}), via='job')[0]
    rows = run_together(write)
    company.refresh_from_db()
    assert company.website == 'https://riverside.example.com'
    assert {(row.status, row.wait_code) for row in rows} == {('proposed', 'conflict')}


@AUTOMATIC
@override_settings(AGENT_AUTO_APPLY_USERNAMES=AGENTS)
def test_the_same_value_stored_at_once_is_written_once(all_stored_first, company, contact):
    """All agree on the title. Five of them also want a number, each another one."""
    from crm_app.models import AuditLog, Contact
    Contact.objects.filter(pk=contact.pk).update(title='', updated_at=timezone.now() - timedelta(days=90))
    message = record_activity(make_user('mail-reader'), activity_body(
        company, idempotency_key='test:race-00002', source_ref='race-2@mail.example.com',
        body='I am Director now.'), via='job')[0]
    patches = [{'title': 'Director'}] + [{'title': 'Director', 'mobile': f'+66 2 111 000{n}'} for n in range(5)]
    turns = iter(zip(_six_agents(), patches))
    lock = threading.Lock()

    def write():
        with lock:
            user, patch = next(turns)
        return create_proposal(user, {
            'kind': 'field_update', 'target_collection': 'contact', 'target_id': str(contact.pk), 'patch': patch,
            'evidence_quote': 'I am Director now.', 'activity_id': str(message.pk)}, via='job')[0]
    rows = run_together(write)
    contact.refresh_from_db()
    # Only the plain title may be written: the numbers differ, and are not in the quote.
    plain = next(row for row in rows if row.patch == {'title': 'Director'})
    assert plain.status == 'auto_applied', plain.wait_detail
    assert (contact.title, contact.mobile) == ('Director', '')
    assert AuditLog.objects.filter(model_name='Contact', record_id=str(contact.pk), action='UPDATE').count() == 1
    assert {row.status for row in rows if row.pk != plain.pk} == {'proposed'}


@AUTOMATIC
@override_settings(AGENT_AUTO_APPLY_DAILY_CAP='2')
def test_the_cap_holds_when_requests_arrive_at_once(agent, company):
    from crm_app.models import Task
    message = _captured(company)
    titles = iter([f'Call {n}' for n in range(THREADS)])
    lock = threading.Lock()

    def write():
        with lock:
            title = next(titles)
        return create_proposal(agent, _automatic(company, message, {'title': title}, kind='task'), via='job')
    run_together(write)
    assert Task.objects.count() == 2
    assert ChangeProposal.objects.filter(wait_code='daily_cap').count() == THREADS - 2


@AUTOMATIC
def test_undoing_a_purged_note_and_accepting_a_later_one_do_not_block_each_other(agent, person, company, monkeypatch):
    """Accepting locks the suggestion and then the record, so undoing must not do it the other way round."""
    from agent_inbox import auto_apply, proposals, redaction
    message = _captured(company)
    first = create_proposal(agent, _automatic(company, message, {'notes': 'One'}, kind='note'), via='job')[0]
    assert first.status == 'auto_applied', first.wait_detail
    redaction.redact_for_source('gmail', message.source_ref)
    later = create_proposal(agent, {
        'kind': 'note', 'target_collection': 'company', 'target_id': str(company.pk), 'patch': {'notes': 'Two'},
        'evidence_quote': 'Two'}, via='rest')[0]
    holding, undone, locked = threading.Event(), threading.Event(), proposals._locked

    def wait_with_the_lock(proposal_id):
        row = locked(proposal_id)
        holding.set()
        undone.wait(2)  # the undo has the record by now, or is through
        return row
    monkeypatch.setattr(proposals, '_locked', wait_with_the_lock)
    monkeypatch.setattr(auto_apply, '_locked', locked)
    replies = {}

    def press(name, proposal, body):
        try:
            if name == 'undo':
                holding.wait(10)
            replies[name] = session_client(person).post(f'{PROPOSALS}{proposal.pk}/{name}/', body, format='json')
        except Exception as error:  # a deadlock
            replies[name] = error
        finally:
            if name == 'undo':
                undone.set()
            connections.close_all()
    threads = [threading.Thread(target=press, args=args) for args in (
        ('accept', later, {'seen_version': seen_of(later.pk)}),
        ('undo', first, {'seen_version': seen_of(first.pk), 'note': 'Wrong'}))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert [getattr(replies[name], 'status_code', replies[name]) for name in ('undo', 'accept')] == [200, 200]
    company.refresh_from_db()
    assert company.notes == 'Existing company note\n\nTwo'


@AUTOMATIC
@pytest.mark.parametrize('stored', ['placeholder', 'old copy'])
def test_two_purges_at_once_do_not_block_each_other(agent, company, monkeypatch, stored):
    """Two notes from one message, and between them, on the same record, a note from another."""
    from agent_inbox import policy, redaction
    one, two = _captured(company), _captured(company, 2)
    rows = [create_proposal(agent, _automatic(company, message, {'notes': text}, kind='note'), via='job')[0]
            for message, text in ((one, 'First'), (two, 'Second'), (one, 'Third'))]
    assert [row.status for row in rows] == ['auto_applied'] * 3, [row.wait_detail for row in rows]
    if stored == 'old copy':  # as they were stored until December 2026
        ChangeProposal.objects.filter(pk__in=[row.pk for row in rows[1:]]).update(
            current_values={'notes': 'Existing company note\n\nFirst'})
    started = {message.source_ref: threading.Event() for message in (one, two)}
    redact, mine, errors = redaction._redact_proposal, threading.local(), []

    def after_both_have_locked(*args):
        if mine.ref:
            started[mine.ref].set()
            for event in started.values():
                event.wait(2)  # the other one has its rows by now, or waits for ours
            mine.ref = None
        return redact(*args)
    monkeypatch.setattr(redaction, '_redact_proposal', after_both_have_locked)

    def purge(ref):
        mine.ref = ref
        try:
            redaction.redact_for_source('gmail', ref)
        except Exception as error:  # a deadlock
            errors.append(error)
        finally:
            connections.close_all()
    threads = [threading.Thread(target=purge, args=(ref,)) for ref in started]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert errors == [] and not any(thread.is_alive() for thread in threads)
    for row in rows:
        row.refresh_from_db()
        assert row.evidence_quote == ''
        assert row.current_values == {'notes': policy.NOTES_NOT_KEPT}


def _in_threads(*targets):
    errors = []

    def run(target):
        try:
            target()
        except Exception as error:
            errors.append(error)
        finally:
            connections.close_all()
    threads = [threading.Thread(target=run, args=(target,)) for target in targets]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert errors == [] and not any(thread.is_alive() for thread in threads)


def test_two_retry_runs_at_once_finish_each_clean_up_once(company, monkeypatch):
    from agent_inbox import redaction
    from agent_inbox.models import UnfinishedRedaction
    messages = [_captured(company, number) for number in (1, 2, 3)]
    UnfinishedRedaction.objects.bulk_create(
        UnfinishedRedaction(source_system='gmail', source_ref=message.source_ref) for message in messages)
    redact, together, done, counts = redaction.redact_for_source, threading.Barrier(2), [], []

    def slowly(system, ref, reason):
        try:
            together.wait(1)  # both runs are inside a clean-up at the same time, once
        except threading.BrokenBarrierError:
            pass
        done.append(ref)
        return redact(system, ref, reason)
    monkeypatch.setattr(redaction, 'redact_for_source', slowly)
    _in_threads(*[lambda: counts.append(redaction.retry_unfinished())] * 2)
    assert sorted(done) == sorted(message.source_ref for message in messages)
    assert sum(count['cleared'] for count in counts) == 3 and sum(count['failed'] for count in counts) == 0
    assert not UnfinishedRedaction.objects.exists() and not Activity.objects.exclude(body='').exists()


def test_a_purge_that_loses_a_real_deadlock_tries_again(agent, company, monkeypatch):
    """Somebody else locks the older suggestion first and then wants the newer one."""
    import time

    from django.db import transaction

    from agent_inbox import redaction
    from agent_inbox.models import UnfinishedRedaction
    message = _captured(company)
    older, newer = [create_proposal(agent, _automatic(company, message, {'notes': text}, kind='note'), via='rest')[0]
                    for text in ('One', 'Two')]
    holding, tries, redact = threading.Event(), [], redaction.redact_for_source

    def counted(*args):
        tries.append(args)
        return redact(*args)
    monkeypatch.setattr(redaction, 'redact_for_source', counted)

    def waiting_for_a_lock():
        with connection.cursor() as cursor:
            cursor.execute('SELECT count(*) FROM pg_locks WHERE NOT granted')
            return cursor.fetchone()[0]

    def other():
        rows = ChangeProposal.objects.select_for_update()
        with transaction.atomic():
            rows.get(pk=older.pk)
            holding.set()
            for _ in range(500):
                if waiting_for_a_lock():
                    break
                time.sleep(0.01)
            # The purge has waited longer, so PostgreSQL finds the deadlock from its side and ends it.
            rows.get(pk=newer.pk)

    def purge():
        holding.wait(10)
        redaction.on_mail_purged(source_refs=[message.source_ref], reason='rule')
    _in_threads(other, purge)
    assert len(tries) == 2
    assert not UnfinishedRedaction.objects.exists()
    assert not ChangeProposal.objects.exclude(evidence_quote='').exists()

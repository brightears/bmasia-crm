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
    # record_changed: it had read the record before another one was applied, and was stored after that.
    assert not others.exclude(status='superseded').exclude(
        status='proposed', wait_code__in=['conflict', 'record_changed']).exists()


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


# ------------------------------------------------------------------ written while its source is purged


WRITTEN = 'The lobby closes in May'
PURGED_REF = 'race-purge@mail.example.com'
MOMENTS = ['the purge is finished', 'the purge is under way', 'the write is under way']


def _purge_while(write, moment, monkeypatch, module, last_check):
    """Purge PURGED_REF while ``write`` is between ``last_check`` and its commit. Returns what write raised."""
    from django.db import transaction

    from agent_inbox import redaction
    from agent_inbox.validation import ServiceError
    checked, purging, purged, written = (threading.Event() for _ in range(4))
    check, redact, refusals = getattr(module, last_check), redaction._redact_proposal, []

    def then_the_purge_comes(*args):
        answer = check(*args)
        if moment != 'the write is under way':
            checked.set()
            (purged if moment == 'the purge is finished' else purging).wait(10)
        return answer

    def redact_slowly(*args):  # every citing suggestion has been read by now
        if moment == 'the purge is under way':
            purging.set()
            written.wait(1)
        return redact(*args)
    monkeypatch.setattr(module, last_check, then_the_purge_comes)
    monkeypatch.setattr(redaction, '_redact_proposal', redact_slowly)

    def writer():
        try:
            with transaction.atomic():
                write()
                if moment == 'the write is under way':
                    checked.set()
                    purged.wait(1)
        except ServiceError as error:
            refusals.append((error.status, error.code))
        finally:
            written.set()

    def purger():
        assert checked.wait(10)
        redaction.redact_for_source('gmail', PURGED_REF)
        purged.set()
    _in_threads(writer, purger)
    assert refusals == ([] if moment == 'the write is under way' else [(409, 'source_redacted')])


def _names_the_source(company, patch):
    return {'kind': 'field_update', 'target_collection': 'company', 'target_id': str(company.pk), 'patch': patch,
            'evidence_quote': WRITTEN, 'evidence_source_system': 'gmail', 'evidence_source_ref': PURGED_REF}


def _another_one_cites_it(agent, company):
    create_proposal(agent, _names_the_source(company, {'phone': '+66 2 111 2222'}), via='rest')


@pytest.mark.parametrize('moment', MOMENTS)
@pytest.mark.parametrize('linked', [True, False], ids=['linked', 'reference only'])
def test_a_suggestion_made_during_the_purge_keeps_no_text(agent, company, monkeypatch, linked, moment):
    from agent_inbox import proposals
    if linked or moment == 'the purge is under way':
        _another_one_cites_it(agent, company)
    body = _names_the_source(company, {'website': 'https://closes-in-may.example.com'})
    if linked:
        body['activity_id'] = str(record_activity(agent, activity_body(
            company, source_ref=PURGED_REF, body=WRITTEN), via='rest')[0].pk)
    _purge_while(lambda: create_proposal(agent, body, via='rest'), moment, monkeypatch,
                 proposals, '_existing_outcome')
    assert not ChangeProposal.objects.exclude(evidence_quote='', patch={}).exists()


@pytest.mark.parametrize('moment', MOMENTS)
def test_a_message_recorded_during_its_purge_keeps_no_text(agent, company, monkeypatch, moment):
    from agent_inbox import activities
    _another_one_cites_it(agent, company)
    body = activity_body(company, source_ref=PURGED_REF, body=WRITTEN)
    _purge_while(lambda: record_activity(agent, body, via='rest'), moment, monkeypatch, activities, '_source_check')
    assert not Activity.objects.exclude(body='', summary='').exists()


def test_reopening_and_a_purge_do_not_block_each_other(agent, person, company, monkeypatch):
    """The rejected suggestion is older than its open twin, and a purge takes the newer one first."""
    from agent_inbox import proposals, redaction
    body = _names_the_source(company, {'website': 'https://closes-in-may.example.com'})
    rejected = create_proposal(agent, body, via='rest')[0]
    client = session_client(person)
    reply = client.post(f'{PROPOSALS}{rejected.pk}/reject/', {'reason': 'No', 'seen_version': seen_of(rejected.pk)},
                        format='json')
    assert reply.status_code == 200
    create_proposal(make_user('second-person'), body, via='ui')  # a person may raise it again
    wanted = {'note': 'Yes', 'seen_version': seen_of(rejected.pk)}
    holding, purged = threading.Event(), threading.Event()
    check, replies = proposals._require_person, []

    def with_the_lock(request, proposal=None, **kwargs):
        if proposal is not None:
            holding.set()
            purged.wait(1)
        return check(request, proposal, **kwargs)
    monkeypatch.setattr(proposals, '_require_person', with_the_lock)

    def purge():
        assert holding.wait(10)
        redaction.redact_for_source('gmail', PURGED_REF)
        purged.set()
    _in_threads(lambda: replies.append(client.post(f'{PROPOSALS}{rejected.pk}/reopen/', wanted, format='json')), purge)
    assert (replies[0].status_code, replies[0].json()['code']) == (409, 'duplicate_open')
    assert not ChangeProposal.objects.exclude(patch={}).exists()


@pytest.mark.parametrize('moment', ['while the reopen waits for the lock', 'just before the reopen is saved'])
def test_the_same_change_raised_during_a_reopen_is_a_duplicate_not_an_error(
        agent, person, company, monkeypatch, moment):
    import time

    from django.db import transaction

    from agent_inbox import proposals
    body = _names_the_source(company, {'website': 'https://closes-in-may.example.com'})
    rejected, second = create_proposal(agent, body, via='rest')[0], make_user('second-person')
    client, path = session_client(person), f'{PROPOSALS}{rejected.pk}'
    assert client.post(f'{path}/reject/', {'reason': 'No', 'seen_version': seen_of(rejected.pk)},
                       format='json').status_code == 200
    wanted, replies = {'note': 'Yes', 'seen_version': seen_of(rejected.pk)}, []
    go, raised, history = threading.Event(), threading.Event(), proposals._history

    def just_before_the_save(*args):
        go.set()
        assert raised.wait(10)
        return history(*args)

    def reopen():
        if moment == 'while the reopen waits for the lock':
            assert go.wait(10)
        replies.append(client.post(f'{path}/reopen/', wanted, format='json'))

    def raise_it_again():
        if moment == 'just before the reopen is saved':
            assert go.wait(10)
            create_proposal(second, body, via='ui')
            raised.set()
            return
        with transaction.atomic():
            ChangeProposal.objects.select_for_update().get(pk=rejected.pk)
            go.set()
            with connection.cursor() as cursor:
                for _ in range(500):
                    cursor.execute('SELECT count(*) FROM pg_locks WHERE NOT granted')
                    if cursor.fetchone()[0]:
                        break
                    time.sleep(0.01)
                else:
                    raise AssertionError('the reopen never waited')
            create_proposal(second, body, via='ui')
    if moment == 'just before the reopen is saved':
        monkeypatch.setattr(proposals, '_history', just_before_the_save)
    _in_threads(reopen, raise_it_again)
    assert (replies[0].status_code, replies[0].json().get('code')) == (409, 'duplicate_open')
    rejected.refresh_from_db()
    assert rejected.status == 'rejected' and ChangeProposal.objects.filter(status='proposed').count() == 1

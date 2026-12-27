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


def _captured(company):
    """One message as the server's mail reader would record it."""
    return record_activity(make_user('mail-reader'), activity_body(
        company, idempotency_key='test:race-00001', source_ref='race-1@mail.example.com', body=SAID),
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
    assert rows, 'at least the first one is applied'
    seen = 'https://riverside.example.com'
    for row in rows:  # each write started from what the one before it left
        assert row.changes['website']['before'] == seen
        seen = row.changes['website']['after']
    assert company.website == seen
    assert ChangeProposal.objects.filter(status='auto_applied').count() == len(rows)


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

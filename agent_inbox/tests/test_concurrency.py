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
from agent_inbox.tests.conftest import PROPOSALS, activity_body, iso_ago, seen_of, session_client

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


def _automatic(company, patch, kind='field_update'):
    target = ({'company_id': str(company.pk)} if kind == 'task'
              else {'target_collection': 'company', 'target_id': str(company.pk)})
    return {'kind': kind, **target, 'patch': patch, 'evidence_quote': 'as written',
            'evidence_source_system': 'google_chat', 'evidence_occurred_at': iso_ago(hours=2)}


def _settle(company):
    type(company).objects.filter(pk=company.pk).update(updated_at=timezone.now() - timedelta(days=90))


@override_settings(AGENT_AUTO_APPLY_ENABLED=True)
def test_the_same_automatic_task_at_once_is_created_once(agent, company):
    from crm_app.models import Task
    body = _automatic(company, {'title': 'Call back'}, kind='task')
    run_together(lambda: create_proposal(agent, dict(body), via='job'))
    assert Task.objects.count() == 1


@override_settings(AGENT_AUTO_APPLY_ENABLED=True)
def test_two_agents_writing_one_field_at_once_never_overwrite_unseen(agent, other_agent, company):
    from crm_app.models import AuditLog
    _settle(company)
    numbers = iter([(agent, '+66 2 111 1111'), (other_agent, '+66 2 222 2222'), (agent, '+66 2 333 3333'),
                    (other_agent, '+66 2 444 4444'), (agent, '+66 2 555 5555'), (other_agent, '+66 2 666 6666')])
    lock = threading.Lock()

    def write():
        with lock:
            user, phone = next(numbers)
        return create_proposal(user, _automatic(company, {'phone': phone}), via='job')
    run_together(write)
    company.refresh_from_db()
    rows = list(AuditLog.objects.filter(model_name='Company', record_id=str(company.pk)).order_by('timestamp'))
    seen = '+66 2 000 0000'
    for row in rows:  # each write started from what the one before it left
        assert row.changes['phone']['before'] == seen
        seen = row.changes['phone']['after']
    assert company.phone == seen
    assert ChangeProposal.objects.filter(status='auto_applied').count() == len(rows)


@override_settings(AGENT_AUTO_APPLY_ENABLED=True, AGENT_AUTO_APPLY_DAILY_CAP='2')
def test_the_cap_holds_when_requests_arrive_at_once(agent, company):
    from crm_app.models import Task
    titles = iter([f'Call {n}' for n in range(THREADS)])
    lock = threading.Lock()

    def write():
        with lock:
            title = next(titles)
        return create_proposal(agent, _automatic(company, {'title': title}, kind='task'), via='job')
    run_together(write)
    assert Task.objects.count() == 2
    assert ChangeProposal.objects.filter(wait_code='daily_cap').count() == THREADS - 2

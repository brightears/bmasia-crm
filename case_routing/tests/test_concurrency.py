"""Two writers at once make one case (PostgreSQL: SQLite has one writer at a time)."""
import threading

import pytest
from django.core import mail
from django.db import connection, connections

from case_routing.models import CaseEvidence, CaseNotification, RoutedCase
from case_routing.notifications import run
from case_routing.services import CaseSource, open_or_update_case
from crm_app.models import Company, Ticket

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(connection.vendor != 'postgresql', reason='row locking needs PostgreSQL'),
]
WRITERS = 6


def together(work):
    barrier, results, errors = threading.Barrier(WRITERS), [], []

    def writer(n):
        try:
            barrier.wait()
            results.append(work(n))
        except Exception as exc:
            errors.append(exc)
        finally:
            connections.close_all()
    threads = [threading.Thread(target=writer, args=(n,)) for n in range(WRITERS)]
    [thread.start() for thread in threads]
    [thread.join(60) for thread in threads]
    assert errors == []
    return results


def finding(staff, company, ref, **fields):
    return open_or_update_case(actor=staff['mail-reader'], company=company, topic='technical', subject='Silent',
                               summary='No music', source=CaseSource('gmail', ref), **fields)


def test_the_same_source_at_once(staff, rules, company):
    results = together(lambda n: finding(staff, company, '<one@mail.example>'))
    assert sorted(r.outcome for r in results) == ['opened'] + ['replayed'] * (WRITERS - 1)
    assert (Ticket.objects.count(), CaseEvidence.objects.count()) == (1, 1)


def test_the_same_matter_at_once(staff, rules, company):
    results = together(lambda n: finding(staff, company, f'<{n}@mail.example>', matter_key='thread-1'))
    assert sorted(r.outcome for r in results) == ['opened'] + ['updated'] * (WRITERS - 1)
    assert (RoutedCase.objects.count(), CaseEvidence.objects.count()) == (1, WRITERS)


def test_different_companies_at_once_get_their_own_ticket_numbers(staff, rules):
    companies = [Company.objects.create(name=f'Example {n}', billing_entity='BMAsia Limited') for n in range(WRITERS)]
    together(lambda n: finding(staff, companies[n], '<one@mail.example>'))
    assert len(set(Ticket.objects.values_list('ticket_number', flat=True))) == WRITERS


def test_two_notification_runs_at_once_send_one_email(staff, rules, company):
    finding(staff, company, '<one@mail.example>', priority='urgent')
    together(lambda n: run())
    assert len(mail.outbox) == 1
    assert CaseNotification.objects.count() == 1

"""Two writers at once make one case (PostgreSQL: SQLite has one writer at a time)."""
import threading

import pytest
from django.core import mail
from django.db import connection, connections

from case_routing.models import CaseEvidence, CaseNotification, RoutedCase
from case_routing.notifications import run
from case_routing.services import CaseSource, open_or_update_case, rekey_moved_cases, resolve_case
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


def test_findings_while_one_of_two_cases_of_a_matter_is_closed(staff, rules, company, group_hotel):
    first = finding(staff, group_hotel, '<a@mail.example>', matter_key='thread-1').case
    second = finding(staff, company, '<b@mail.example>', matter_key='thread-1').case
    Ticket.objects.filter(pk=second.ticket_id).update(company=group_hotel)
    rekey_moved_cases(group_hotel)

    def work(n):
        if n == 0:
            return resolve_case(first, actor=staff['tech-person'], note='Done')
        return finding(staff, group_hotel, f'<{n}@mail.example>', matter_key='thread-1')
    together(work)
    assert Ticket.objects.count() == 2  # no third case, whoever came first
    assert RoutedCase.objects.exclude(open_key=None).get().pk == second.pk


def test_different_companies_at_once_get_their_own_ticket_numbers(staff, rules):
    companies = [Company.objects.create(name=f'Example {n}', billing_entity='BMAsia Limited') for n in range(WRITERS)]
    together(lambda n: finding(staff, companies[n], '<one@mail.example>'))
    assert len(set(Ticket.objects.values_list('ticket_number', flat=True))) == WRITERS


def test_two_notification_runs_at_once_send_one_email(staff, rules, company):
    finding(staff, company, '<one@mail.example>', priority='urgent')
    together(lambda n: run())
    assert len(mail.outbox) == 1
    assert CaseNotification.objects.count() == 1

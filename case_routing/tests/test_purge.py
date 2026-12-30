"""When mail capture deletes a message, its words go from the evidence of a case as well."""
from datetime import timedelta
from io import StringIO
from urllib.parse import quote

import pytest
from django.core.management import CommandError, call_command
from django.db import DatabaseError
from django.utils import timezone

from case_routing import purge
from case_routing.models import CaseEvidence, UnfinishedPurge
from case_routing.services import CaseSource, open_or_update_case
from crm_app.models import AuditLog
from mail_capture.signals import mail_purged

REF = 'first-1@mail.example.com'


@pytest.fixture
def evidence(staff, rules, company):
    def make(ref, system='gmail'):
        open_or_update_case(
            actor=staff['mail-reader'], company=company, topic='technical', subject='Email about a problem',
            summary='The lobby is silent.', source=CaseSource(system, ref, 'https://mail.example.com/1', 'It is silent.'))
        return CaseEvidence.objects.get(source_ref=ref)
    return make


def purged(*refs):
    return mail_purged.send(sender='test', source_system='gmail', source_refs=list(refs), reason='rule', reason_text='')


def told(row):
    row.refresh_from_db()
    return bool(row.quote), bool(row.summary), bool(row.source_url)


@pytest.mark.parametrize('stored', [REF, f'<{REF}>', 'first-1@MAIL.example.com', f'{REF}#invoice', f'<{REF}>#invoice'])
def test_every_way_to_name_the_message(evidence, stored):
    row = evidence(stored)
    purged(REF)
    assert told(row) == (False, False, False)
    assert AuditLog.objects.filter(model_name='CaseEvidence', record_id='source-redaction').count() == 1


@pytest.mark.parametrize('stored, system', [
    ('first-10@mail.example.com', 'gmail'), ('First-1@mail.example.com', 'gmail'),
    ('first-1@mail.example.com.example.org', 'gmail'), (REF, 'agent'),
])
def test_other_sources_stay(evidence, stored, system):
    row = evidence(stored, system)
    purged(REF)
    assert told(row) == (True, True, True)


def test_a_summary_loses_only_the_line_of_the_deleted_message(evidence):
    """Also when the domain is written in other letters, and never the line of a message whose ID only begins the same."""
    def line(ref):
        return f'- Forwarded mail. https://mail.example.com/#search/rfc822msgid%3A{quote(ref, safe="")}'

    others = ['2 x Forwarded mail', line(OTHER), line(f'{REF}.example.org')]
    row = evidence('mail-summary:2026-12-29:1', 'agent')
    CaseEvidence.objects.filter(pk=row.pk).update(
        summary='\n'.join([*others, line(REF.partition('@')[0] + '@' + REF.partition('@')[2].upper())]))
    purged(REF)
    row.refresh_from_db()
    assert row.summary.split('\n') == [*others, purge.DELETED_LINE]


def test_a_second_signal_changes_nothing_more(evidence):
    evidence(REF)
    purged(REF)
    purged(REF)
    assert AuditLog.objects.filter(model_name='CaseEvidence', record_id='source-redaction').count() == 1


# ------------------------------------------------------------------ a clean-up that fails


OTHER = 'second-2@mail.example.com'


@pytest.fixture
def failing(monkeypatch):
    """failing[ref] = the errors its next clean-ups end with, after they have changed the rows."""
    plan, blank_evidence, tried = {}, purge.blank_evidence_of, []

    def sometimes(refs):
        tried.extend(refs)
        done = blank_evidence(refs)
        for ref in refs:
            if plan.get(ref):
                raise plan[ref].pop(0)
        return done

    monkeypatch.setattr(purge, 'blank_evidence_of', sometimes)
    monkeypatch.setattr(purge, 'PAUSE', 0)
    plan['tried'] = tried
    return plan


def busy():
    return DatabaseError('It is silent.')


def command(*args):
    out = StringIO()
    call_command('retry_case_purges', *args, stdout=out)
    return out.getvalue()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('failures', [1, 2])
def test_a_busy_database_is_asked_up_to_three_times(evidence, failing, failures):
    row = evidence(REF)
    failing[REF] = [busy() for _ in range(failures)]
    purged(REF)
    assert failing['tried'] == [REF] * (failures + 1)
    assert told(row) == (False, False, False) and not UnfinishedPurge.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_after_three_tries_it_is_kept_and_finished_later(evidence, failing, caplog):
    row, other = evidence(REF), evidence(OTHER)
    failing[REF] = [busy() for _ in range(6)]
    purged(REF, OTHER)
    assert told(row) == (True, True, True) and told(other) == (False, False, False), 'one does not stop the other'
    kept = UnfinishedPurge.objects.get()
    assert (kept.source_ref, kept.attempts, kept.last_error) == (REF, 3, 'DatabaseError')
    assert 'open=1' in command('--dry-run') and told(row) == (True, True, True)
    with pytest.raises(CommandError):
        command()
    kept.refresh_from_db()
    assert kept.attempts == 6 and 'silent' not in caplog.text
    assert 'cleared=1 failed=0' in command()
    assert told(row) == (False, False, False) and not UnfinishedPurge.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_the_next_purge_finishes_an_older_one(evidence, failing):
    row = evidence(REF)
    failing[REF] = [busy() for _ in range(3)]
    purged(REF)
    purged(OTHER)
    assert told(row) == (True, True, True), 'not again at once'
    UnfinishedPurge.objects.update(last_tried_at=timezone.now() - timedelta(hours=1))
    purged(OTHER)
    assert told(row) == (False, False, False) and not UnfinishedPurge.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_an_interrupted_purge_is_finished_too(evidence, failing):
    row = evidence(REF)
    failing[REF] = [KeyboardInterrupt()]
    with pytest.raises(KeyboardInterrupt):
        purge.on_mail_purged(source_refs=[REF])
    assert told(row) == (True, True, True)
    assert 'interrupted or being done now=1' in command('--dry-run')
    assert 'cleared=1' in command() and told(row) == (False, False, False)


def test_inside_a_transaction_it_is_tried_once_and_kept(evidence, failing, caplog):
    row = evidence(REF)
    failing[REF] = [busy() for _ in range(3)]
    purged(REF)
    assert failing['tried'] == [REF] and told(row) == (True, True, True)
    assert UnfinishedPurge.objects.get().attempts == 1
    assert 'DatabaseError' in caplog.text and 'silent' not in caplog.text


def test_only_mail_is_kept(evidence):
    purge.on_mail_purged(source_system='phone', source_refs=[REF])
    assert not UnfinishedPurge.objects.exists()


def test_storing_the_references_does_not_blank_anything_yet(evidence):
    row = evidence(REF)
    UnfinishedPurge.objects.create(source_ref=OTHER, attempts=2)
    mail_purged.purging.send(sender='test', source_system='gmail', source_refs=[f'<{REF}>', OTHER])
    assert dict(UnfinishedPurge.objects.values_list('source_ref', 'attempts')) == {REF: 0, OTHER: 2}
    assert told(row) == (True, True, True)
    mail_purged.purging.send(sender='test', source_system='phone', source_refs=['1'])
    assert UnfinishedPurge.objects.count() == 2


DOTTED = '\u0130'  # the one letter that is longer in small letters: two characters
LIMIT = UnfinishedPurge._meta.get_field('source_ref').max_length


@pytest.mark.parametrize('stored', [
    'a@' + DOTTED * 490 + '.example', 'a@' + 'i\u0307' * 245 + '.example', 'a@' + 'B' * 490 + '.example',
    'a' * 299 + '@' + DOTTED * 200, DOTTED * 500, '<a@' + DOTTED * 400 + '.example>#invoice',
], ids=['dotted', 'two characters', 'capitals', 'long start', 'no domain', 'second matter'])
def test_a_reference_never_grows_and_still_finds_its_evidence(evidence, stored):
    row, message = evidence(stored), stored.partition('#')[0]
    mail_purged.purging.send(sender='test', source_system='gmail', source_refs=[message])
    entry = UnfinishedPurge.objects.get()
    assert len(entry.source_ref) <= min(LIMIT, len(message))
    assert purge._message_of(entry.source_ref) == entry.source_ref
    purged(message)
    assert told(row) == (False, False, False) and not UnfinishedPurge.objects.exists()


@pytest.mark.parametrize('noted', [f'a@{DOTTED}.example', 'a@i\u0307.example'])
@pytest.mark.parametrize('stored', [f'a@{DOTTED}.example', 'a@i\u0307.example'])
def test_an_entry_from_before_still_finds_its_evidence(evidence, noted, stored):
    row, other = evidence(stored), evidence('a@i.example')
    summary = evidence('mail-summary:2026-12-29:1', 'agent')
    line = f'- Forwarded mail. https://mail.example.com/#search/rfc822msgid%3A{quote(stored, safe="")}'
    CaseEvidence.objects.filter(pk=summary.pk).update(summary=line)
    UnfinishedPurge.objects.create(source_ref=noted)
    assert purge.retry_unfinished()['cleared'] == 1
    assert told(row) == (False, False, False) and told(other) == (True, True, True)
    summary.refresh_from_db()
    assert summary.summary == purge.DELETED_LINE and not UnfinishedPurge.objects.exists()

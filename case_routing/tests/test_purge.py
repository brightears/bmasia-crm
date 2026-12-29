"""When mail capture deletes a message, its words go from the evidence of a case as well."""
import pytest
from django.db import DatabaseError

from case_routing import purge
from case_routing.models import CaseEvidence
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


def test_a_second_signal_changes_nothing_more(evidence):
    evidence(REF)
    purged(REF)
    purged(REF)
    assert AuditLog.objects.filter(model_name='CaseEvidence', record_id='source-redaction').count() == 1


def test_a_failure_names_no_text(evidence, monkeypatch, caplog):
    evidence(REF)

    def fail(refs):
        raise DatabaseError('It is silent.')

    monkeypatch.setattr(purge, 'blank_evidence_of', fail)
    with pytest.raises(DatabaseError):
        purge.on_mail_purged(source_refs=[REF])
    assert 'DatabaseError' in caplog.text and 'silent' not in caplog.text

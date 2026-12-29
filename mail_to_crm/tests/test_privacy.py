"""German, Thai and English: what is not read, what is blanked, what goes with a deleted mail, and the log."""
import logging

import pytest

from case_routing.models import CaseEvidence, RoutedCase
from mail_capture.purge import purge_messages
from mail_to_crm import runner
from mail_to_crm.blanking import REMOVED, blank, visible
from mail_to_crm.claude_model import ClaudeModel, ModelProblem
from mail_to_crm.models import MailReadState
from mail_to_crm.reading import SCHEMA
from mail_to_crm.tests.fake import FakeModel, NoModel, answer, case

SILENT = 'The music in the lobby has stopped.'
WRONG_INVOICE = 'The invoice for March is wrong.'


# ------------------------------------------------------------------ not read


@pytest.mark.parametrize('subject, body, reason', [
    ('Frage', 'Mein Gehalt ist zu niedrig.', 'confidential'),
    ('Gehaltsabrechnung', 'Siehe Anhang.', 'confidential'),
    ('Kündigung meines Arbeitsvertrags', 'Hiermit kündige ich meine Stelle.', 'confidential'),
    ('Krankmeldung', 'Ich bin krank.', 'confidential'),
    ('Frage', 'Ich bin bis Freitag krankgeschrieben.', 'confidential'),
    ('Ihr Kontoauszug', 'Siehe Anhang.', 'confidential'),
    ('Question', 'He asks for a salary of 45,000 a month.', 'confidential'),
    ('Question', 'I resign from my position as of Friday.', 'confidential'),
    ('Question', 'My passport scan is attached, diagnosis: diabetes.', 'confidential'),
    ('สวัสดี', 'ขอลาออกจากงานสิ้นเดือนนี้ค่ะ', 'confidential'),
    ('สวัสดี', 'แนบใบรับรองแพทย์มาด้วยค่ะ', 'confidential'),
    ('Abwesenheitsnotiz', 'Ich bin nicht im Haus.', 'automated'),
    ('Automatische Antwort: Musik', 'Danke.', 'automated'),
    ('Newsletter', 'Hier abmelden', 'automated'),
])
def test_confidential_and_automated_mail_in_three_languages(ready, mail, subject, body, reason):
    mail(body, subject=subject)
    runner.run(NoModel())
    row = MailReadState.objects.get()
    assert (row.status, row.reason) == ('skipped', reason)


@pytest.mark.parametrize('subject, body', [
    ('Kündigung', 'Wir kündigen den Vertrag zum 31. März.'),
    ('Musik', 'Wir möchten uns vom Service abmelden.'),
    ('Music', 'Ann has resigned, please write to Ben from now on.'),
    ('Music', 'The diagnosis of the technician: the player is broken.'),
    ('เพลง', 'ขอยกเลิกบริการสิ้นเดือนนี้'),
])
def test_ordinary_mail_is_still_read(ready, mail, subject, body):
    mail(body, subject=subject)
    assert runner.run(FakeModel()).messages_done == 1


# ------------------------------------------------------------------ blanked


@pytest.mark.parametrize('text, secret', [
    ('Das Passwort lautet blauwal', 'blauwal'), ('Das Passwort ist blauwal', 'blauwal'), ('Passwort blauwal', 'blauwal'),
    ('Zugangsdaten: admin / hotel123', 'hotel123'), ('login: admin / hotel123', 'hotel123'),
    ('Kontonummer 1234567890', '1234567890'), ('Reisepass C01234567', '1234567'),
    ('IBAN de89 3704 0044 0532 0130 00', '0532'), ('iban de89370400440532013000 bitte', '0532'),
    ('CVV 123, exp 04/29', '123'), ('CVV 123, exp 04/29', '04/29'),
    ('รหัสผ่าน blauwal', 'blauwal'), ('รหัสผ่านblauwal', 'blauwal'),
    ('password blauwal', 'blauwal'), ('user hotel pass blauwal', 'blauwal'), ('The wifi is blauwal99', 'blauwal99'),
])
def test_more_secrets_are_blanked(text, secret):
    cleaned = blank(visible(text))
    assert secret not in cleaned and REMOVED in cleaned


@pytest.mark.parametrize('text', [
    'Das Passwort ist falsch.', 'Das Passwort funktioniert nicht mehr.', 'Unser Konto ist in Ordnung.',
    'The password works again, thanks.', 'Please send the password again.', 'The wifi is down in the lobby.',
    'The login is not possible since Monday.', 'The offer is valid until 12/2099.', 'The user can pass it on.',
    'We need this that them from room 12 over here now.', 'รหัสผ่านไม่ถูกต้อง',
])
def test_ordinary_text_still_stays(text):
    assert blank(visible(text)) == text


# ------------------------------------------------------------------ deleted


def test_a_purge_blanks_what_a_case_took_from_the_mail(ready, mail, django_capture_on_commit_callbacks):
    message = mail(f'{SILENT}\n{WRONG_INVOICE}')
    other = mail('The bar is silent as well.')
    runner.run(FakeModel(
        answer(cases=[case('technical', 'Music stopped.', SILENT), case('finance', 'Wrong invoice.', WRONG_INVOICE)]),
        answer(cases=[case('technical', 'Silent bar.', 'The bar is silent as well.')])))
    ref = message.rfc_message_id
    assert {row.source_ref for row in CaseEvidence.objects.all()} == {ref, f'{ref}#technical', other.rfc_message_id}
    assert all(row.quote and row.summary and row.source_url for row in CaseEvidence.objects.all())

    with django_capture_on_commit_callbacks(execute=True):
        purge_messages([message.pk])

    for row in CaseEvidence.objects.all():
        kept = row.source_ref == other.rfc_message_id
        assert (bool(row.quote), bool(row.summary), bool(row.source_url)) == (kept, kept, kept)
    assert RoutedCase.objects.count() == 3  # the work itself stays


# ------------------------------------------------------------------ the log


def test_the_client_never_logs_the_mail(monkeypatch, caplog):
    """Whatever the level of the root logger, and even with ANTHROPIC_LOG=debug."""
    import httpx2
    from anthropic._utils import _logs
    monkeypatch.setenv('ANTHROPIC_LOG', 'debug')
    _logs.setup_logging()
    caplog.set_level(logging.DEBUG)

    def reply(request):
        return httpx2.Response(400, json={'type': 'error', 'error': {'type': 'invalid_request_error', 'message': 'no'}})

    model = ClaudeModel('claude-opus-5-6', 'invented-value', 'global', 5,
                        httpx2.Client(transport=httpx2.MockTransport(reply)))
    with pytest.raises(ModelProblem):
        model.read('system', 'The lobby is silent.', SCHEMA)
    assert 'lobby' not in caplog.text and not caplog.records


def test_the_settings_pin_the_loggers_too(settings):
    for name in ('anthropic', 'httpx', 'httpx2', 'httpcore', 'httpcore2'):
        assert settings.LOGGING['loggers'][name]['level'] == 'WARNING'

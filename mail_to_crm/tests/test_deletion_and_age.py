"""What is left of a mail elsewhere when it is deleted, or when only its text goes because of its age."""
from datetime import timedelta

import pytest
from django.core.management import call_command
from django.db import DatabaseError
from django.utils import timezone

from agent_inbox.models import Activity, ChangeProposal, RedactedSource, UnfinishedRedaction
from case_routing.models import CaseEvidence, UnfinishedPurge
from mail_capture.models import MailMessage
from mail_capture.purge import expire_bodies, purge_messages
from mail_capture.signals import mail_purged
from mail_to_crm import conf, runner
from mail_to_crm.models import MailReadRun, MailReadState
from mail_to_crm.tests.fake import FakeModel, NoModel, answer, case, contact_change

PHONE = 'My new direct number is +66 2 111 2222.'
SILENT = 'The music in the lobby has stopped.'
BODY = f'Dear team,\n\n{PHONE}\n{SILENT}\n\nKind regards,\nAnn'


class Died(BaseException):
    pass


@pytest.fixture
def read(ready, mail, settings):
    """A mail that was read: an activity with its text, a waiting change and a case; and one line in the summary."""
    settings.MAIL_TO_CRM_ALL_CHANGES_WAIT = True
    message, listed = mail(BODY), mail('Hello there.', matched=())
    runner.run(FakeModel(answer(contact_changes=[contact_change('mobile', '+66 2 111 2222', PHONE)],
                                cases=[case('technical', 'Music stopped.', SILENT)])))
    assert SILENT in Activity.objects.get().body and ChangeProposal.objects.get().evidence_quote == PHONE
    assert listed.rfc_message_id.partition('@')[0] in summary().summary
    return message, listed


def summary():
    return CaseEvidence.objects.get(source_system='agent')


def everything_is_there():
    return (bool(Activity.objects.get().body), bool(ChangeProposal.objects.get().evidence_quote),
            bool(CaseEvidence.objects.get(source_system='gmail').quote))


# ------------------------------------------------------------------ deleted


@pytest.mark.django_db(transaction=True)
def test_a_process_that_dies_right_after_the_deletion_loses_nothing(read, monkeypatch):
    message, listed = read

    def died(*args, **kwargs):
        raise Died

    with monkeypatch.context() as patch:
        patch.setattr(mail_purged, 'send_robust', died)
        with pytest.raises(Died):
            purge_messages([message.pk, listed.pk])

    refs = {message.rfc_message_id, listed.rfc_message_id}
    assert not MailMessage.objects.exists() and everything_is_there() == (True, True, True)
    assert set(UnfinishedRedaction.objects.values_list('source_ref', flat=True)) == refs
    assert set(UnfinishedPurge.objects.values_list('source_ref', flat=True)) == refs

    call_command('retry_failed_redactions')
    call_command('retry_case_purges')
    assert everything_is_there() == (False, False, False)
    assert listed.rfc_message_id.partition('@')[0] not in summary().summary
    assert not UnfinishedRedaction.objects.exists() and not UnfinishedPurge.objects.exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('model', [UnfinishedRedaction, UnfinishedPurge])
def test_a_deletion_whose_references_cannot_be_stored_is_undone(read, monkeypatch, model):
    message, _ = read

    def full(*args, **kwargs):
        raise DatabaseError

    with monkeypatch.context() as patch:
        patch.setattr(type(model.objects), 'bulk_create', full)
        with pytest.raises(DatabaseError):
            purge_messages([message.pk])
    assert MailMessage.objects.filter(pk=message.pk).exists() and everything_is_there() == (True, True, True)
    assert not UnfinishedRedaction.objects.exists() and not UnfinishedPurge.objects.exists()

    purge_messages([message.pk])
    assert everything_is_there() == (False, False, False) and not model.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_a_deletion_that_is_undone_leaves_no_references(read):
    from django.db import transaction
    with pytest.raises(Died), transaction.atomic():
        purge_messages([read[0].pk])
        assert UnfinishedRedaction.objects.exists() and UnfinishedPurge.objects.exists()
        raise Died
    assert not UnfinishedRedaction.objects.exists() and not UnfinishedPurge.objects.exists()
    assert everything_is_there() == (True, True, True) and not RedactedSource.objects.exists()


# ------------------------------------------------------------------ too old


def older(message, days):
    MailMessage.objects.filter(pk=message.pk).update(sent_at=timezone.now() - timedelta(days=days))


def test_the_copy_of_the_text_goes_and_the_quotes_stay(read, settings):
    message, _ = read
    settings.CAPTURE_BODY_RETENTION_DAYS = '30'
    older(message, 31)
    before = Activity.objects.get()
    assert expire_bodies() == {'messages': 1, 'copies_elsewhere': 1}
    after = Activity.objects.get()
    assert after.body == '' and not after.is_void and not after.is_redacted
    assert (after.summary, after.participants, after.source_url) == (before.summary, before.participants, before.source_url)
    assert ChangeProposal.objects.get().evidence_quote == PHONE
    assert ChangeProposal.objects.get().status == 'proposed'
    assert CaseEvidence.objects.get(source_system='gmail').quote == SILENT


def test_a_waiting_change_can_still_be_accepted_when_the_text_is_gone(read, settings, ann):
    from agent_inbox.tests.conftest import decide, make_user, session_client
    settings.CAPTURE_BODY_RETENTION_DAYS = '30'
    older(read[0], 31)
    expire_bodies()
    person = make_user('retention-reviewer', role='Admin')
    settings.CHANGE_PROPOSAL_REVIEWER_USERNAMES = [person.username]
    response = decide(session_client(person), ChangeProposal.objects.get().pk, 'accept')
    assert response.status_code == 200, response.content
    ann.refresh_from_db()
    assert ChangeProposal.objects.get().status == 'accepted' and '2222' in ann.mobile


def test_a_mail_that_was_read_is_not_read_or_reported_again(read, settings):
    settings.CAPTURE_BODY_RETENTION_DAYS = '5'
    for message in read:
        older(message, 6)  # still young enough for the reader
    expire_bodies()
    states = list(MailReadState.objects.order_by('pk').values_list('pk', 'status', 'reason'))
    cases = list(CaseEvidence.objects.order_by('pk').values_list('pk', 'summary'))
    run = runner.run(NoModel())
    assert run.outcome == 'ok' and run.calls == 0
    assert list(MailReadState.objects.order_by('pk').values_list('pk', 'status', 'reason')) == states
    assert list(CaseEvidence.objects.order_by('pk').values_list('pk', 'summary')) == cases


@pytest.mark.parametrize('days', [6, 20])  # 14 days is what the reader still reads
def test_a_mail_nobody_read_in_time_is_named_but_not_as_one_without_text(ready, mail, settings, days):
    settings.CAPTURE_BODY_RETENTION_DAYS = '5'
    runner.run(NoModel())
    MailReadRun.objects.update(started_at=timezone.now() - timedelta(days=10))
    message = mail(BODY, subject='Cancellation of the contract')
    older(message, days)
    expire_bodies()
    run = runner.run(NoModel())
    text = summary().summary
    assert run.calls == 0 and f'Message {message.pk}.' in text and 'No text stored' not in text
    assert ('deleted because of its age' in text) == (days == 6) and ('Not read within 14 days' in text) == (days == 20)


def test_text_that_goes_while_the_model_reads_is_not_stored(ready, mail, settings):
    settings.CAPTURE_BODY_RETENTION_DAYS = '5'
    message = mail(BODY)

    def expire(_):
        older(message, 6)
        expire_bodies()
        return answer(cases=[case('technical', 'Music stopped.', SILENT)])

    runner.run(FakeModel(expire))
    assert MailReadState.objects.get().reason == 'text_expired'
    assert not Activity.objects.exists() and not CaseEvidence.objects.filter(source_system='gmail').exists()


def test_the_reader_says_what_is_wrong_with_the_setting(ready, settings):
    settings.CAPTURE_BODY_RETENTION_DAYS = 'soon'
    assert any('CAPTURE_BODY_RETENTION_DAYS' in problem for problem in conf.problems())
    settings.CAPTURE_BODY_RETENTION_DAYS = '5'
    assert conf.problems() == [] and any('after 5 days' in notice for notice in conf.notices())
    settings.CAPTURE_BODY_RETENTION_DAYS = '30'
    assert conf.notices() == []

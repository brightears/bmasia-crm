"""Send an approved AI email draft at most once, and offer it again only when it certainly was not sent.

A draft and its sequence step are claimed together in the database before anything is sent, so of
two requests only one sends. The claim already says that the email may have been sent: a request
that dies on the way leaves that note behind, not a draft without a word. After a failure the mail
server's answer decides:
- it was never reached, or it refused the email: the draft goes back to 'pending_review';
- anything else, such as a connection lost while it was answering: the email may be on its way,
  so the draft stays claimed and is not offered again.
"""
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from crm_app.models import AIEmailDraft, ProspectStepExecution
from crm_app.services.mail_watch import WatchedConnection  # noqa: F401 (used by the views)

RETRY_WINDOW = timedelta(hours=24)  # the same time a new draft gets for its review

MAY_HAVE_BEEN_SENT = ('Sending was started and the mail server did not confirm this email, so it may have been sent. '
                      'It is not offered again; check the sent mail before writing to this contact.')


def claim_review(draft, new_status, reviewer, **changes):
    """Take a pending draft out of review. False when another request already did.

    One UPDATE on the draft's own table, so the database decides between two requests. The draft is
    read again afterwards: its text may have been edited since this request loaded it.
    """
    now = timezone.now()
    with transaction.atomic():
        if not AIEmailDraft.objects.filter(pk=draft.pk, status='pending_review').update(
                status=new_status, reviewer=reviewer, reviewed_at=now, updated_at=now, **changes):
            return False
        draft.refresh_from_db(fields=['status', 'reviewer', 'reviewed_at', 'updated_at', 'expires_at', 'subject',
                                      'body_html', 'edited_subject', 'edited_body_html'])
    return True


def claim_sending(draft, new_status, reviewer, **changes):
    """Claim the draft together with its step, which must be waiting for approval. False when either is taken."""
    with transaction.atomic():
        if not _move_step(draft, 'pending_approval', 'failed', MAY_HAVE_BEEN_SENT):
            return False
        if not claim_review(draft, new_status, reviewer, **changes):
            transaction.set_rollback(True)
            return False
    return True


def offer_again(draft, message):
    """Put a claimed draft that was not sent back to review, with its edited text and a full review time.

    Both rows or neither: if this fails, the note of the claim stays.
    """
    now = timezone.now()
    with transaction.atomic():
        _move_step(draft, 'failed', 'pending_approval', message)
        AIEmailDraft.objects.filter(pk=draft.pk, status=draft.status).update(
            status='pending_review', reviewer=None, reviewed_at=None, updated_at=now,
            expires_at=max(draft.expires_at, now + RETRY_WINDOW))


def close_step(draft):
    """Skip the step of a rejected draft. False when the step was no longer waiting for approval."""
    return bool(_move_step(draft, 'pending_approval', 'skipped'))


def _move_step(draft, old_status, new_status, error_message=''):
    return ProspectStepExecution.objects.filter(pk=draft.execution_id, status=old_status).update(
        status=new_status, error_message=error_message, updated_at=timezone.now())

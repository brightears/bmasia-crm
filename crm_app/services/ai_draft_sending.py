"""Send an approved AI email draft at most once, and offer it again only when it certainly was not sent.

A draft and its sequence step are claimed together in the database before anything is sent, so of
two requests only one sends. The claim already says that the email may have been sent: a request
that dies on the way leaves that note behind, not a draft without a word. After a failure the mail
server's answer decides:
- it was never reached, or it refused the email: the draft goes back to 'pending_review';
- anything else, such as a connection lost while it was answering: the email may be on its way,
  so the draft stays claimed and is not offered again.
"""
import smtplib
from datetime import timedelta

from django.core.mail import get_connection
from django.db import transaction
from django.utils import timezone

from crm_app.models import AIEmailDraft, ProspectStepExecution

RETRY_WINDOW = timedelta(hours=24)  # the same time a new draft gets for its review
# Seconds to wait for each answer of the mail server. The web server stops a request after 30 seconds
# (gunicorn's default), and connecting may try two addresses.
MAIL_TIMEOUT = 10

MAY_HAVE_BEEN_SENT = ('Sending was started and the mail server did not confirm this email, so it may have been sent. '
                      'It is not offered again; check the sent mail before writing to this contact.')

# Raised by smtplib before the message is handed over. ValueError: an invalid header or address.
_BEFORE_THE_MESSAGE = (
    smtplib.SMTPSenderRefused, smtplib.SMTPRecipientsRefused, smtplib.SMTPHeloError,
    smtplib.SMTPAuthenticationError, smtplib.SMTPNotSupportedError, ValueError,
)


def certainly_refused(exc):
    """Whether this error means that the mail server did not take the message.

    SMTPDataError also stands for an unreadable final answer (code -1) and for any success code
    other than 250, so only a real refusal, 400 to 599, counts.
    """
    if isinstance(exc, smtplib.SMTPDataError):
        return isinstance(exc.smtp_code, int) and 400 <= exc.smtp_code <= 599
    return isinstance(exc, _BEFORE_THE_MESSAGE)


class WatchedConnection:
    """A mail connection for one email that remembers whether the mail server took it.

    EmailService.send_email turns every error into text, including one raised after the email
    went out, so its answer alone cannot decide whether sending again is safe.
    """

    NOT_SENT, SENT, UNKNOWN = 'not sent', 'sent', 'unknown'

    def __init__(self):
        self.result = self.NOT_SENT
        self.email_log_id = None

    def send_messages(self, messages):
        self.email_log_id = messages[0].extra_headers.get('X-BMAsia-Email-ID')
        connection = get_connection(timeout=MAIL_TIMEOUT)
        try:
            connection.open()  # an error here means nothing was sent
            self.result = self.UNKNOWN
            try:
                sent = connection.send_messages(messages)
            except Exception as exc:
                if certainly_refused(exc):
                    self.result = self.NOT_SENT
                raise
            self.result = self.SENT if sent else self.NOT_SENT
            return sent
        finally:
            try:
                connection.close()
            except Exception:
                pass  # the email's fate is already known; closing cannot change it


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

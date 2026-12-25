"""A mail connection that knows whether the mail server took the email.

EmailService.send_email turns every error into text, so its answer alone cannot decide whether
sending again is safe. Shared by the sequence job and the approval of AI drafts.
"""
import smtplib

from django.core.mail import get_connection

# Seconds to wait for each answer of the mail server. The web server stops a request after 30 seconds
# (gunicorn's default), and connecting may try two addresses.
MAIL_TIMEOUT = 10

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

    ``connection`` is the sender's own one; without it the default connection is used, with a timeout.
    """

    NOT_SENT, SENT, UNKNOWN = 'not sent', 'sent', 'unknown'

    def __init__(self, connection=None):
        self.result = self.NOT_SENT
        self.email_log_id = None
        self._connection = connection

    def send_messages(self, messages):
        self.email_log_id = messages[0].extra_headers.get('X-BMAsia-Email-ID')
        connection = self._connection or get_connection(timeout=MAIL_TIMEOUT)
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

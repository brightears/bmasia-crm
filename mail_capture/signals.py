"""The hooks other apps subscribe to: mail that is deleted, and mail whose text is deleted.

When mail capture purges messages (a never-log rule, a private label, a Gmail
deletion of the last copy), it sends ``mail_purged`` once the purge has
committed::

    from mail_capture.signals import mail_purged

    @receiver(mail_purged)
    def redact(sender, source_system, source_refs, reason, reason_text, **kwargs):
        ...  # void or redact what this app holds for these refs

Arguments:

* ``source_system``: always ``'gmail'``.
* ``source_refs``: a list of canonical refs (``identity.canonical_source_ref``),
  nothing else about the messages. Messages stored under an internal
  ``synthetic:`` key have no canonical ref and are not listed.
* ``reason``: ``'rule'``, ``'label'`` or ``'gmail_deleted'``.
* ``reason_text``: the same reason as a readable sentence (``REASON_TEXT``).

Mail capture never imports a subscriber. A receiver that raises is logged
(by class name only) and does not undo the purge. Unmatched mail is never
stored, so only its hashed key is known and no ref can be sent for it.

Two more signals carry ``source_system`` and ``source_refs`` and are sent
inside the transaction of the change. A receiver that raises undoes the change,
which is then tried again later:

* ``mail_purging``: these messages are being deleted. Only store the refs, so
  that a process that dies right after the commit cannot lose them. The
  clean-up itself waits for ``mail_purged``.
* ``mail_text_removed``: the text of these messages is being removed (its age,
  or a headers-only rule) while their headers stay. Remove full copies of the
  text; short quotes used as evidence stay. Return how many copies went.

An app that finds ``mail_purged`` through a setting finds the other two on it:
``mail_purged.purging`` and ``mail_purged.text_removed``.
"""
import logging

from django.db import transaction
from django.dispatch import Signal


logger = logging.getLogger(__name__)

mail_purged = Signal()
mail_purging = Signal()
mail_text_removed = Signal()
mail_purged.purging = mail_purging
mail_purged.text_removed = mail_text_removed

# ``reason`` is a code; ``reason_text`` the same in words, for a receiver that
# stores a human-readable reason.
REASON_TEXT = {
    'rule': 'Removed by a never-log rule in mail capture.',
    'label': 'Marked private in Gmail (CRM private label or a label rule).',
    'gmail_deleted': 'Deleted in Gmail from every captured mailbox.',
}


def _canonical(refs):
    return sorted({r for r in refs if r and not r.startswith('synthetic:')})


def send_text_removed(refs):
    """Call it inside the transaction that removes the text. Returns how many copies went elsewhere."""
    refs = _canonical(refs)
    if not refs:
        return 0
    results = mail_text_removed.send(sender='mail_capture', source_system='gmail', source_refs=refs)
    return sum(result or 0 for _, result in results)


def send_purged(refs, reason):
    """Call it inside the transaction that deletes the messages."""
    refs = _canonical(refs)
    if not refs:
        return
    mail_purging.send(sender='mail_capture', source_system='gmail', source_refs=list(refs))

    reason_text = REASON_TEXT.get(reason, 'Purged by mail capture.')

    def fire():
        for receiver, result in mail_purged.send_robust(
            sender='mail_capture', source_system='gmail', source_refs=list(refs), reason=reason,
            reason_text=reason_text,
        ):
            if isinstance(result, Exception):
                logger.warning('mail_purged receiver failed: %s', type(result).__name__)

    transaction.on_commit(fire)

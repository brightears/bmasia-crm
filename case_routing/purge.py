"""A case follows the mail it came from: when mail capture deletes a message, its words go here too.

The receiver listens to the signal agent_inbox listens to (AGENT_INBOX_MAIL_PURGED_SIGNAL). Of every
piece of evidence from that message it blanks the quote, the summary and the link, also of a second
matter in the same mail (``<message-id>#topic``). In a summary that lists several messages (MAIL_SUMMARY)
only the line of that message goes. The case, its ticket, who holds it and what people wrote about it
stay. A notification that was sent earlier may have carried the quote; that cannot be called back.
The references are stored in the transaction that deletes the message (``purging``, on the same signal).
A clean-up that fails is noted in UnfinishedPurge and tried again.
"""
import hashlib
import logging
import re
import time
from datetime import timedelta
from urllib.parse import quote, unquote

from django.db import DatabaseError, connection, transaction
from django.db.models import F, Q
from django.utils import timezone

from case_routing.policy import TOPICS

logger = logging.getLogger(__name__)

TRIES = 3
PAUSE = 0.1  # seconds, times the number of tries so far
RETRY_AT_PURGE = 10
RETRY_AFTER = timedelta(minutes=10)
MAIL_SUMMARY = 'mail-summary:'  # how the source of a summary of messages begins (mail_to_crm.summary)
MAIL_LINK = 'rfc822msgid%3A'  # comes before the Message-ID in a link to a message; the link ends its line
DELETED_LINE = '- An email that has been deleted since.'
# The IDs capture makes itself hold no '#', so whatever follows one names a second matter.
_MADE_ID = re.compile(r'(<?(?:raw|long):[0-9a-f]{64}>?)#.*')


def _message_of(ref):
    """The message a reference points to: without brackets, without ``#topic``, the domain in small letters.

    Never longer than the reference, so that it fits the column of UnfinishedPurge: the capital I with a dot is
    the one letter whose small form has two characters, so both ways to write it become the capital."""
    from case_routing.services import source_identity
    local, at, rest = source_identity('gmail', ref).partition('@')
    domain = rest.partition('#')[0].replace('i\u0307', '\u0130')
    return f'{local}{at}{domain}'.strip('<>')


def second_ref(ref, topic) -> str:
    """The reference for a second matter in one mail. An ID too long for a topic behind it is hashed first."""
    from case_routing.models import CaseEvidence
    name = f'{ref}#{topic}'
    return name if len(name) <= CaseEvidence._meta.get_field('source_ref').max_length else f'{_hashed(ref)}#{topic}'


def _hashed(ref):
    return 'long:' + hashlib.sha256(_message_of(ref).encode()).hexdigest()


def _is_from(stored, ref) -> bool:
    """Whether evidence with this reference comes from the message ``ref`` (as _message_of gives it).

    With an "@" in the ID, _message_of takes any ``#topic`` off. Without one, a "#" can belong to the ID, so only
    the name of a topic at the end counts as one (mail_to_crm.handover adds these)."""
    if _message_of(stored) == ref:
        return True
    if '@' in stored:
        return False
    made, (start, _, topic) = _MADE_ID.fullmatch(stored), stored.rpartition('#')
    return bool(made and _message_of(made[1]) == ref or topic in TOPICS and _message_of(start) == ref)


def _start_of(ref):
    """What every way to write this reference begins with: the part before the domain."""
    local, at, _ = ref.partition('@')
    return local + at


def _without(summary, ref) -> str:
    """The summary without the lines that link to this message."""
    def kept(line):
        _, found, message_id = line.rpartition(MAIL_LINK)
        return DELETED_LINE if found and _message_of(unquote(message_id)) == ref else line

    return '\n'.join(kept(line) for line in summary.split('\n'))


def _drop_from_summaries(refs) -> int:
    from case_routing.models import CaseEvidence
    links = Q()
    for ref in refs:
        links |= Q(summary__icontains=MAIL_LINK + quote(_start_of(ref), safe=''))
    # Locked before the text is read: another clean-up may be taking a line out of the same summary.
    rows = _locked(CaseEvidence.objects.filter(links, source_system='agent', source_ref__startswith=MAIL_SUMMARY))
    done = 0
    for pk, summary in rows.values_list('pk', 'summary'):
        shorter = summary
        for ref in refs:
            shorter = _without(shorter, ref)
        if shorter != summary:
            done += CaseEvidence.objects.filter(pk=pk).update(summary=shorter)
    return done


def _locked(rows):
    """Oldest first, the order in which services._refresh_keys writes the evidence of a case."""
    return rows.select_for_update().order_by('created_at', 'pk')


def blank_evidence_of(refs) -> int:
    """Blank what was copied from these messages (canonical refs). Returns how many pieces of evidence.

    The order of the locks is: the entry (_blank_and_forget), the evidence, the summaries. Whoever writes a summary
    (mail_to_crm.summary) only adds rows, and never waits for one of these."""
    from case_routing.models import CaseEvidence
    from crm_app.models import AuditLog

    refs = _messages_of(refs)
    if not refs:
        return 0
    with transaction.atomic():
        found = []
        for ref in [*refs, *map(_hashed, refs)]:  # second_ref
            start = _start_of(ref)  # the database and Python do not agree on every capital letter in a domain
            rows = CaseEvidence.objects.filter(source_system='gmail').filter(
                Q(source_ref__istartswith=start) | Q(source_ref__istartswith=f'<{start}'))
            found += [pk for pk, stored in rows.values_list('pk', 'source_ref') if _is_from(stored, ref)]
        found = list(_locked(CaseEvidence.objects.filter(pk__in=found)).values_list('pk', flat=True))
        done = CaseEvidence.objects.filter(pk__in=found).exclude(quote='', summary='', source_url='').update(
            quote='', summary='', source_url='') + _drop_from_summaries(refs)
        if done:
            AuditLog.objects.create(
                user=None, action='UPDATE', model_name='CaseEvidence', record_id='source-redaction',
                additional_data={'kind': 'source_redaction', 'via': 'case_routing', 'evidence': done})
    return done


def _messages_of(refs) -> list:
    return sorted({_message_of(ref) for ref in refs or [] if ref} - {''})


def on_mail_purging(sender=None, source_system='gmail', source_refs=None, **kwargs):
    """Receiver of ``purging``, sent inside the transaction that deletes the messages. Only stores the references.

    An error is not caught: the deletion is then undone and tried again later. An entry that is there already is
    written again: that waits for a clean-up that is just ending it, which would otherwise take it away unseen.
    """
    from case_routing.models import UnfinishedPurge
    if source_system != 'gmail':
        return
    UnfinishedPurge.objects.bulk_create(
        [UnfinishedPurge(source_ref=ref) for ref in _messages_of(source_refs)],
        update_conflicts=True, unique_fields=['source_ref'], update_fields=['last_tried_at'])


def on_mail_purged(sender=None, source_system='gmail', source_refs=None, **kwargs):
    """Receiver of ``mail_purged``. Returns how many pieces of evidence were blanked.

    The mail is gone already and nobody asks twice. So the references are stored with the deletion
    (``on_mail_purging``), and here again for a sender without that signal. Each goes together with its clean-up;
    what is left is tried again at a later purge or by ``retry_case_purges``.
    """
    if source_system != 'gmail':
        return 0
    refs = _messages_of(source_refs)
    stored = _store_unfinished(refs)
    done = 0
    for ref in refs:
        count, _ = _blank_or_note(ref, stored)
        done += count or 0
    if not connection.in_atomic_block:
        try:
            retry_unfinished(limit=RETRY_AT_PURGE, older_than=RETRY_AFTER)
        except Exception as error:
            logger.warning('case_routing: earlier failures not retried: %s', type(error).__name__)
    return done


def _store_unfinished(refs) -> bool:
    """Whether every reference has its entry. A failure here does not stop the clean-up."""
    from case_routing.models import UnfinishedPurge
    try:
        with transaction.atomic():
            UnfinishedPurge.objects.bulk_create([UnfinishedPurge(source_ref=ref) for ref in refs], ignore_conflicts=True)
        return True
    except Exception as error:
        logger.error('case_routing: %d deleted messages not stored before the clean-up: %s', len(refs), type(error).__name__)
        _recover_connection()
        return False


def _blank_and_forget(ref, only_stored):
    """The clean-up and the end of its entry, together. None when another run has the entry or finished it."""
    from case_routing.models import UnfinishedPurge
    with transaction.atomic():
        entry = UnfinishedPurge.objects.select_for_update(skip_locked=only_stored).filter(source_ref=ref).first()
        if entry is None and only_stored:
            return None
        done = blank_evidence_of([ref])
        if entry is not None:
            entry.delete()
        return done


def _blank_or_note(ref, stored, only_stored=False):
    """(count, None), or (None, the error) once the failure is noted. Never raises."""
    tries = 0
    while True:
        tries += 1
        try:
            return _blank_and_forget(ref, only_stored), None
        except Exception as error:
            # Inside somebody's transaction its locks are still held, so trying again would not help.
            if tries < TRIES and isinstance(error, DatabaseError) and not connection.in_atomic_block:
                time.sleep(PAUSE * tries)
                continue
            _recover_connection()
            _note_failure(ref, error, tries, stored)
            return None, error


def _note_failure(ref, error, tries, stored):
    """The class only: the message of a database error can quote the row."""
    from case_routing.models import UnfinishedPurge
    name, now = type(error).__name__[:100], timezone.now()
    logger.error('case_routing: the evidence from a deleted message was not blanked: %s', name)
    try:
        with transaction.atomic():
            noted = UnfinishedPurge.objects.filter(source_ref=ref).update(
                attempts=F('attempts') + tries, last_error=name, last_tried_at=now)
            if not noted and not stored:  # stored and gone means that another run finished it
                UnfinishedPurge.objects.create(source_ref=ref, attempts=tries, last_error=name, last_tried_at=now)
    except Exception as second:
        logger.error('case_routing: that failure could not be noted: %s', type(second).__name__)


def _recover_connection():
    """A connection that was lost is opened again for the next statement; inside a transaction it cannot be."""
    if not connection.in_atomic_block:
        connection.close_if_unusable_or_obsolete()


def retry_unfinished(limit=None, older_than=None) -> dict:
    """Finish what is open, longest untouched first. One that another run has is left to it."""
    from case_routing.models import UnfinishedPurge
    rows = UnfinishedPurge.objects.order_by('last_tried_at', 'pk')
    if older_than is not None:
        rows = rows.filter(last_tried_at__lt=timezone.now() - older_than)
    counts = {'cleared': 0, 'failed': 0, 'left_to_another_run': 0}
    for ref in list(rows.values_list('source_ref', flat=True)[:limit]):
        done, error = _blank_or_note(ref, stored=True, only_stored=True)
        counts['failed' if error else 'left_to_another_run' if done is None else 'cleared'] += 1
    return counts


def connect(path) -> bool:
    """Listen to the signal at this dotted path, and to ``purging`` on it. False when there is none."""
    from django.utils.module_loading import import_string
    try:
        signal = import_string(path) if path else None
    except ImportError:
        return False
    if not hasattr(signal, 'connect'):
        return False
    signal.connect(on_mail_purged, dispatch_uid='case_routing.purge.on_mail_purged')
    if hasattr(getattr(signal, 'purging', None), 'connect'):
        signal.purging.connect(on_mail_purging, dispatch_uid='case_routing.purge.on_mail_purging')
    return True

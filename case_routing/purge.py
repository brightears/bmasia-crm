"""A case follows the mail it came from: when mail capture deletes a message, its words go here too.

The receiver listens to the signal agent_inbox listens to (AGENT_INBOX_MAIL_PURGED_SIGNAL). Of every
piece of evidence from that message it blanks the quote, the summary and the link, also of a second
matter in the same mail (``<message-id>#topic``). The case, its ticket, who holds it and what people
wrote about it stay. A notification that was sent earlier may have carried the quote; that cannot be
called back.
"""
import logging
import time

from django.db import DatabaseError, connection, transaction
from django.db.models import Q

logger = logging.getLogger(__name__)

TRIES = 3


def _message_of(ref):
    """The message a reference points to: without brackets, without ``#topic``, the domain in small letters."""
    from case_routing.services import source_identity
    local, at, rest = source_identity('gmail', ref).partition('@')
    return f"{local}{at}{rest.partition('#')[0]}".strip('<>')


def blank_evidence_of(refs) -> int:
    """Blank what was copied from these messages (canonical refs). Returns how many pieces of evidence."""
    from case_routing.models import CaseEvidence
    from crm_app.models import AuditLog

    with transaction.atomic():
        found = []
        for ref in sorted({_message_of(ref) for ref in refs if ref}):
            rows = CaseEvidence.objects.filter(source_system='gmail').filter(
                Q(source_ref__istartswith=ref) | Q(source_ref__istartswith=f'<{ref}'))
            found += [pk for pk, stored in rows.values_list('pk', 'source_ref') if _message_of(stored) == ref]
        done = CaseEvidence.objects.filter(pk__in=found).exclude(quote='', summary='', source_url='').update(
            quote='', summary='', source_url='')
        if done:
            AuditLog.objects.create(
                user=None, action='UPDATE', model_name='CaseEvidence', record_id='source-redaction',
                additional_data={'kind': 'source_redaction', 'via': 'case_routing', 'evidence': done})
    return done


def on_mail_purged(sender=None, source_system='gmail', source_refs=None, **kwargs):
    """Receiver of ``mail_purged``. The mail is gone already, so a database that is busy is asked again."""
    refs = list(source_refs or [])
    if source_system != 'gmail':
        return 0
    for tries in range(1, TRIES + 1):
        try:
            return blank_evidence_of(refs)
        except DatabaseError as error:
            if tries == TRIES or connection.in_atomic_block:
                # The class only: the message of a database error can quote the row.
                logger.error('case_routing: the evidence from %d deleted messages was not blanked: %s',
                             len(refs), type(error).__name__)
                raise
            time.sleep(0.1 * tries)


def connect(path) -> bool:
    """Listen to the signal at this dotted path. False when there is none."""
    from django.utils.module_loading import import_string
    try:
        signal = import_string(path) if path else None
    except ImportError:
        return False
    if not hasattr(signal, 'connect'):
        return False
    signal.connect(on_mail_purged, dispatch_uid='case_routing.purge.on_mail_purged')
    return True

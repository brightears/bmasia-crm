"""Email content recorded here follows the mail-capture rules.

When the mail-capture app purges a message (a never-log rule, the "CRM private"
label, a Gmail deletion), ``redact_for_source`` removes every copy of its content
held here, in one transaction:

- every activity recorded for that reference, under any source system (the
  reference is compared as stored and in angle brackets): voided, and its
  summary, body, participants, source link and payload hash blanked; the row,
  its ids and timestamps stay, marked ``is_redacted``;
- every proposal that cites it (through such an activity or its own evidence
  source): evidence quote, rationale, evidence link, decision and undo notes and
  history notes blanked; the proposed values too unless they are in the record now;
  open ones are closed as ``superseded`` with the reason in their history. One that
  was applied automatically is blanked when it is undone (``redact_if_purged``).
  Of values a person refused, keyed hashes stay (``refused_marks``), so that an
  agent's automatic change cannot bring them back;
- the copy of the record's notes that note proposals kept until December 2026, when
  text from this source was in those notes;
- a tombstone (``RedactedSource``: system, reference, when, reason; no content),
  so the same message cannot be recorded or cited again.

Text that a proposal already put in the CRM (added notes, a new contact, a task, and
the audit rows of applying and undoing it) is CRM data now and is not edited here: the
result lists it as ``applied_text_to_review`` with the record and audit ids, for
a person to review, and the audit entry says how many there are.

It writes one AuditLog row with counts and ids only, and is idempotent. There is
no REST endpoint or MCP tool for it. ``AgentInboxConfig.ready`` connects the
receivers below to the signal named in ``AGENT_INBOX_MAIL_PURGED_SIGNAL`` when
that signal exists, and to the two signals that stand on it: ``purging`` and
``text_removed``.

When only the text of a message is removed there (its age, a headers-only rule),
``on_text_removed`` empties the body of the activities copied from it. Their
summary, participants and link stay, and so does what proposals quote.
"""
import hashlib
import logging
import time
from datetime import timedelta

from django.db import DatabaseError, connection, transaction
from django.db.models import F, Q
from django.utils import timezone

from agent_inbox import policy
from agent_inbox.message_ids import canonical_message_id
from agent_inbox.models import (
    APPLIED_STATUSES, OPEN_STATUS, REASON_MAX, UNDONE_STATUS, Activity, ChangeProposal, RedactedSource,
    UnfinishedRedaction,
)

logger = logging.getLogger(__name__)

DEFAULT_REASON = 'The source message was purged.'
CLOSED_DETAIL = 'Closed: the source message was redacted.'


def _canonical_ref(source_system, source_ref):
    if source_system == 'gmail':
        return canonical_message_id(source_ref) or None
    ref = str(source_ref or '').strip()
    return ref or None


def _ref_forms(ref):
    return {ref, f'<{ref}>'}


def is_redacted_source(source_ref):
    """Whether a reference (under any source system) was purged: redacted here, or its clean-up is still open."""
    if not source_ref:
        return False
    forms = {source_ref, canonical_message_id(source_ref)} - {''}
    return (RedactedSource.objects.filter(source_ref__in=forms).exists()
            or UnfinishedRedaction.objects.filter(source_ref__in=forms).exists())


def rests_on_purged(proposal):
    """Whether the message a proposal cites was purged."""
    activity = proposal.activity
    return (activity is not None and activity.is_redacted) or is_redacted_source(proposal.evidence_source_ref)


def lock_source(source_ref):
    """One at a time per reference, until the transaction ends: its purge, or storing something from it.

    A purge cannot see what is stored but not yet committed, and there may be no row to
    lock. So whoever stores text takes this lock and then asks is_redacted_source. It comes
    before the locks on activities and proposals. SQLite has one writer at a time anyway.

    Each message has its own lock, held to the end of the outermost transaction. A caller
    must not store from several messages (record_activity, create_proposal) in one transaction
    of its own, unless it takes them in sorted order of their references: two callers in
    opposite order deadlock. A transaction per message is better: even in sorted order the
    suggestions it already holds can be the ones that a purge of the next message waits for.
    """
    if connection.vendor != 'postgresql':
        return
    ref = canonical_message_id(source_ref) or source_ref
    digest = hashlib.sha256(f'agent_inbox.source:{ref}'.encode('utf-8', 'replace')).digest()
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_advisory_xact_lock(%s)', [int.from_bytes(digest[:8], 'big', signed=True)])


def _empty_counts():
    return {'activities': 0, 'proposals': 0, 'proposals_closed': 0, 'applied_text_to_review': 0}


def redact_for_source(source_system, source_ref, reason=DEFAULT_REASON):
    """Redact every copy of one source's content. Returns counts and the applied text to review."""
    from crm_app.models import AuditLog

    counts = _empty_counts()
    ref = _canonical_ref(source_system, source_ref)
    if not source_system or ref is None:
        return {**counts, 'applied_text_to_review': []}
    reason = (str(reason or '').strip() or DEFAULT_REASON)[:REASON_MAX]
    now = timezone.now()
    forms = _ref_forms(ref)
    with transaction.atomic():
        lock_source(ref)
        _, created = RedactedSource.objects.get_or_create(
            source_system=source_system, source_ref=ref, defaults={'reason': reason},
        )
        activities = list(Activity.objects.select_for_update().filter(source_ref__in=forms))
        for activity in activities:
            if activity.is_redacted:
                continue
            activity.is_void = True
            activity.voided_at = activity.voided_at or now
            activity.void_reason = reason
            activity.summary = ''
            activity.body = ''
            activity.participants = []
            activity.source_url = ''
            activity.payload_sha256 = ''
            activity.is_redacted = True
            activity.redacted_at = now
            activity.save()
            counts['activities'] += 1
        citing = ChangeProposal.objects.filter(
            Q(activity__in=[activity.pk for activity in activities]) | Q(evidence_source_ref__in=forms)
        )
        _lock_in_order(citing)
        review = []
        for proposal in in_lock_order(citing):  # read again: one may have been decided before it was locked
            changed = _redact_proposal(proposal, now, counts)
            # Undoing takes the text out of the notes or retires the record, but the record's history
            # keeps it, and so does a retired contact or task.
            if proposal.kind != 'field_update' and proposal.status in (*APPLIED_STATUSES, UNDONE_STATUS):
                review.append({
                    'proposal_id': str(proposal.pk), 'target_collection': proposal.target_collection,
                    'target_id': _record_id(proposal), 'audit_id': str(proposal.applied_audit_id or ''),
                    'undo_audit_id': str(proposal.undo_audit_id or ''),
                })
                _clear_copied_notes(proposal)
            if changed:
                proposal.save()
                counts['proposals'] += 1
        counts['applied_text_to_review'] = len(review)
        if counts['activities'] or counts['proposals'] or created:
            AuditLog.objects.create(
                user=None, action='UPDATE', model_name='Activity', record_id='source-redaction',
                additional_data={
                    'kind': 'source_redaction', 'source_system': source_system, **counts,
                    'applied_text_to_review_records': [
                        {key: value for key, value in item.items() if key != 'proposal_id'} for item in review
                    ],
                    'note': ('Text already added to customer records is not changed automatically; '
                             'a person reviews the records listed.') if review else '',
                },
            )
    return {**counts, 'applied_text_to_review': review}


def _record_id(proposal):
    return proposal.target_id or proposal.applied_record_id


def in_lock_order(proposals):
    """Locked newest first, as every other place that locks several proposals does (the model's ordering)."""
    return proposals.select_for_update().order_by('-created_at', 'pk')


def _old_copies(proposal):
    """Note proposals for the same record that still keep a copy of its notes."""
    return ChangeProposal.objects.filter(
        kind='note', target_collection=proposal.target_collection, target_id=_record_id(proposal),
    ).exclude(pk=proposal.pk).exclude(
        current_values={'notes': ''}).exclude(current_values={'notes': None}).exclude(
        current_values={'notes': policy.NOTES_NOT_KEPT})


def _lock_in_order(citing):
    """Lock the citing proposals and every old copy _clear_copied_notes may change, in one go.

    Two purges that touch the same record then wait for each other instead of deadlocking.
    """
    wanted = set()
    for proposal in citing:
        wanted.add(proposal.pk)
        if proposal.kind != 'task' and _record_id(proposal):
            wanted.update(_old_copies(proposal).values_list('pk', flat=True))
    list(in_lock_order(ChangeProposal.objects.filter(pk__in=wanted)).values_list('pk', flat=True))


def _clear_copied_notes(proposal):
    """Note proposals made since may keep the record's notes as they were, with this proposal's text in them.

    Only ones from before that copy was given up (policy.NOTES_NOT_KEPT). This locks other
    proposals, so it must not run while a record is locked: accepting locks the proposal first.
    """
    applied_at = proposal.auto_applied_at or proposal.reviewed_at
    if proposal.kind == 'task' or applied_at is None:
        return
    _old_copies(proposal).filter(created_at__gte=applied_at).update(current_values={'notes': policy.NOTES_NOT_KEPT})


def redact_if_purged(proposal):
    """Blank a proposal that was just undone when its source was purged before. The caller saves it."""
    if rests_on_purged(proposal):
        _redact_proposal(proposal, timezone.now(), _empty_counts())


def _redact_proposal(proposal, now, counts):
    from agent_inbox.auto_apply import refused_marks

    changed = False
    marks = refused_marks(proposal)  # read before the values, and what a decision says about them, go
    if marks and not proposal.refused_marks:
        proposal.refused_marks = marks
        changed = True
    for field in ('evidence_quote', 'rationale', 'evidence_source_url', 'decision_note', 'undo_note'):
        if getattr(proposal, field):
            setattr(proposal, field, '')
            changed = True
    if proposal.status == UNDONE_STATUS and proposal.undo_data is not None:
        # Needed only to undo, which is done. While a change stands it is kept.
        proposal.undo_data = None
        changed = True
    history = proposal.history or []
    if any(entry.get('note') for entry in history):
        proposal.history = [{**entry, 'note': ''} for entry in history]
        changed = True
    if proposal.status not in APPLIED_STATUSES:
        if proposal.patch != {} or proposal.applied_patch is not None:
            proposal.patch = {}
            proposal.applied_patch = None
            changed = True
    elif proposal.applied_patch is not None and proposal.patch != proposal.applied_patch:
        proposal.patch = proposal.applied_patch  # accepted with edits: what the reviewer cut out goes
        changed = True
    if proposal.status == OPEN_STATUS:
        proposal.status = 'superseded'
        proposal.last_apply_error = CLOSED_DETAIL
        proposal.history = [*(proposal.history or []), {
            'action': 'redacted', 'by': '', 'at': now.isoformat(), 'note': '',
        }]
        counts['proposals_closed'] += 1
        changed = True
    return changed


def on_mail_purging(sender=None, source_system='gmail', source_refs=None, **kwargs):
    """Receiver for the ``purging`` signal, sent inside the transaction that deletes the messages.

    Only stores the references, so that they survive whatever happens after the commit. An error is not
    caught: the deletion is then undone and tried again later. An entry that is there already is written
    again: that waits for a clean-up that is just ending it, which would otherwise take it away unseen.
    """
    system = source_system or 'gmail'
    refs = sorted({_canonical_ref(system, ref) for ref in source_refs or []} - {None})
    UnfinishedRedaction.objects.bulk_create(
        [UnfinishedRedaction(source_system=system, source_ref=ref) for ref in refs],
        update_conflicts=True, unique_fields=['source_system', 'source_ref'], update_fields=['last_tried_at'])


def on_text_removed(sender=None, source_system='gmail', source_refs=None, **kwargs):
    """Receiver for the ``text_removed`` signal, sent inside the transaction that removes the text.

    Returns how many activities lost their body. An error is not caught, as above."""
    refs = {_canonical_ref(source_system, ref) for ref in source_refs or []} - {None}
    forms = {form for ref in refs for form in _ref_forms(ref)}
    # Locked in the model's ordering, as redact_for_source does.
    pks = list(Activity.objects.select_for_update().filter(
        source_system=source_system, source_ref__in=forms).exclude(body='').values_list('pk', flat=True))
    return Activity.objects.filter(pk__in=pks).update(body='', updated_at=timezone.now())


def on_mail_purged(sender=None, source_system='gmail', source_refs=None, reason=None, **kwargs):
    """Receiver for the mail-capture app's ``mail_purged`` signal.

    The capture app sends ``source_system`` ('gmail'), ``source_refs`` (canonical
    Message-IDs) and ``reason`` ('rule', 'label' or 'gmail_deleted'), after commit.
    A single ``message_id`` keyword is accepted too. Each reference is cleaned up on its
    own; what fails stays in ``UnfinishedRedaction`` for the next purge or for the command
    ``retry_failed_redactions``. Returns the results of those that succeeded.
    """
    system = source_system or 'gmail'
    refs = [*(source_refs or []), *([kwargs['message_id']] if kwargs.get('message_id') else [])]
    refs = sorted({_canonical_ref(system, ref) for ref in refs} - {None})
    reason = f'Purged by mail capture ({reason})' if reason else DEFAULT_REASON
    stored = _store_unfinished(system, refs)
    results = []
    for ref in refs:
        result, error = _redact_or_note(system, ref, reason, stored=stored)
        if error is None:
            results.append(result)
    failed = len(refs) - len(results)
    logger.log(logging.WARNING if failed else logging.INFO,
               'agent_inbox redaction after mail purge: %d refs, %d failed', len(refs), failed)
    if not connection.in_atomic_block:
        try:
            retry_unfinished(limit=RETRY_AT_PURGE, older_than=RETRY_AFTER)
        except Exception as error:
            logger.warning('agent_inbox redaction: earlier failures not retried: %s', type(error).__name__)
    return results


# ------------------------------------------------------------------ clean-ups that fail
#
# The mail is already deleted when a clean-up starts, and nobody asks for it twice. So the
# references are stored in the transaction that deletes it (on_mail_purging), and once more before the
# clean-up for a sender without that signal. Each is deleted in the transaction that cleans up after it.
# What is left failed or was interrupted (UnfinishedRedaction). Called inside a transaction,
# the entry stands or falls with that transaction, as does the clean-up itself.

MAX_TRIES = 3
RETRY_PAUSE = 0.1  # seconds, times the number of tries so far
RETRY_AT_PURGE = 10
RETRY_AFTER = timedelta(minutes=10)
_TRY_AGAIN = {'40P01', '40001'}  # deadlock, serialization failure


def _store_unfinished(system, refs):
    """Whether every reference has its entry. A failure here does not stop the clean-up."""
    try:
        with transaction.atomic():
            UnfinishedRedaction.objects.bulk_create(
                [UnfinishedRedaction(source_system=system, source_ref=ref) for ref in refs], ignore_conflicts=True)
        return True
    except Exception as error:
        logger.error('agent_inbox redaction: %d refs not stored before the clean-up: %s',
                     len(refs), type(error).__name__)
        _recover_connection()
        return False


def _redact_and_forget(system, ref, reason, only_stored):
    """The clean-up and the end of its entry, together. None when another run has the entry or finished it."""
    with transaction.atomic():
        # The entry is locked before anything else, here and in every run.
        entry = UnfinishedRedaction.objects.select_for_update(skip_locked=only_stored).filter(
            source_system=system, source_ref=ref).first()
        if entry is None and only_stored:
            return None
        result = redact_for_source(system, ref, reason)
        if entry is not None:
            entry.delete()
        return result


def _redact_or_note(system, ref, reason, *, stored, only_stored=False):
    """(result, None), or (None, the error) once the failure is noted. Never raises."""
    tries = 0
    while True:
        tries += 1
        try:
            return _redact_and_forget(system, ref, reason, only_stored), None
        except Exception as error:
            # Inside somebody's transaction its locks are still held, so trying again would not help.
            if tries < MAX_TRIES and _lost_a_race(error) and not connection.in_atomic_block:
                time.sleep(RETRY_PAUSE * tries)
                continue
            _recover_connection()
            _note_failure(system, ref, error, tries, stored)
            return None, error


def _lost_a_race(error):
    cause = error.__cause__ or error
    return isinstance(error, DatabaseError) and (
        getattr(cause, 'pgcode', None) or getattr(cause, 'sqlstate', None)) in _TRY_AGAIN


def _recover_connection():
    """A connection that was lost is opened again for the next statement; inside a transaction it cannot be."""
    if not connection.in_atomic_block:
        connection.close_if_unusable_or_obsolete()


def _note_failure(system, ref, error, tries, stored):
    """Only the class name of the error: its message can quote the row."""
    name = type(error).__name__[:100]
    now = timezone.now()
    try:
        with transaction.atomic():
            noted = UnfinishedRedaction.objects.filter(source_system=system, source_ref=ref).update(
                attempts=F('attempts') + tries, last_error=name, last_tried_at=now)
            if not noted and not stored:  # stored and gone means that another run finished it
                UnfinishedRedaction.objects.create(
                    source_system=system, source_ref=ref, attempts=tries, last_error=name, last_tried_at=now)
    except Exception as second:
        logger.error('agent_inbox redaction failed (%s) and could not be noted (%s)', name, type(second).__name__)


def retry_unfinished(limit=None, older_than=None):
    """Finish what is open, longest untouched first. Returns counts; one that another run has is left to it."""
    rows = UnfinishedRedaction.objects.order_by('last_tried_at', 'pk')
    if older_than is not None:
        rows = rows.filter(last_tried_at__lt=timezone.now() - older_than)
    counts = {'cleared': 0, 'failed': 0, 'left_to_another_run': 0}
    for system, ref in list(rows.values_list('source_system', 'source_ref')[:limit]):
        result, error = _redact_or_note(system, ref, DEFAULT_REASON, stored=True, only_stored=True)
        counts['failed' if error else 'left_to_another_run' if result is None else 'cleared'] += 1
    return counts


def connect_purge_signal(path):
    """Connect the receivers to the signal at dotted ``path``, and to those on it, if it exists. Returns whether it did."""
    if not path:
        return False
    from django.utils.module_loading import import_string

    try:
        signal = import_string(path)
    except ImportError:
        return False
    if not hasattr(signal, 'connect'):
        return False
    signal.connect(on_mail_purged, dispatch_uid='agent_inbox.redaction.on_mail_purged')
    for name, receiver in (('purging', on_mail_purging), ('text_removed', on_text_removed)):
        if hasattr(getattr(signal, name, None), 'connect'):
            getattr(signal, name).connect(receiver, dispatch_uid=f'agent_inbox.redaction.{receiver.__name__}')
    return True

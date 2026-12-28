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
receiver below to the signal named in ``AGENT_INBOX_MAIL_PURGED_SIGNAL`` when
that signal exists.
"""
import logging

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from agent_inbox import policy
from agent_inbox.message_ids import canonical_message_id
from agent_inbox.models import (
    APPLIED_STATUSES, OPEN_STATUS, REASON_MAX, UNDONE_STATUS, Activity, ChangeProposal, RedactedSource,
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
    """Whether a reference (under any source system) was redacted here."""
    if not source_ref:
        return False
    forms = {source_ref, canonical_message_id(source_ref)} - {''}
    return RedactedSource.objects.filter(source_ref__in=forms).exists()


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
        for proposal in _in_lock_order(citing):  # read again: one may have been decided before it was locked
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


def _in_lock_order(proposals):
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
    list(_in_lock_order(ChangeProposal.objects.filter(pk__in=wanted)).values_list('pk', flat=True))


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
    activity = proposal.activity
    if (activity is not None and activity.is_redacted) or is_redacted_source(proposal.evidence_source_ref):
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


def on_mail_purged(sender=None, source_system='gmail', source_refs=None, reason=None, **kwargs):
    """Receiver for the mail-capture app's ``mail_purged`` signal.

    The capture app sends ``source_system`` ('gmail'), ``source_refs`` (canonical
    Message-IDs) and ``reason`` ('rule', 'label' or 'gmail_deleted'), after commit.
    A single ``message_id`` keyword is accepted too.
    """
    refs = list(source_refs or [])
    if kwargs.get('message_id'):
        refs.append(kwargs['message_id'])
    results = [redact_for_source(source_system or 'gmail', ref, f'Purged by mail capture ({reason})'
                                 if reason else DEFAULT_REASON) for ref in refs]
    logger.info('agent_inbox redaction after mail purge: %d refs', len(refs))
    return results


def connect_purge_signal(path):
    """Connect ``on_mail_purged`` to the signal at dotted ``path`` if it exists. Returns whether it did."""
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
    return True

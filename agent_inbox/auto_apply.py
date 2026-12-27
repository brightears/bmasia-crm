"""Applying a safe change without a person, and undoing it.

``attempt`` runs once, right after ``proposals.create_proposal`` has stored a
proposal. It applies the change when all of this holds, checked under the locks of
the agent, the proposal and the record:

- the change is in the automatic class (``policy.classify``, with the record as it is now);
- AGENT_AUTO_APPLY_ENABLED is on and the proposer is an active agent by name
  (``policy.may_apply_automatically``; never decided by role);
- it carries a quote, where the quote comes from, and when the source said it;
- the record is there, active, with the company it was proposed for, and has the
  values the proposal was compared with;
- nobody changed the same fields after the source said it, except an earlier
  automatic change that rests on an older source;
- no other open proposal wants to change the same thing;
- the agent is under its daily cap.

Otherwise the proposal waits for a person and says why (``wait_code``,
``wait_detail``). It is never tried again later: a switch turned on, or a cap that
frees up, does not release what is already waiting.

The write goes through ``proposals._apply``, the path a reviewer's accept uses, as
the agent: the AuditLog row names the agent, says ``applied_automatically`` and
carries the evidence reference (never the quoted text, so that purging a source
does not leave a copy behind). No reviewer is recorded.

``undo`` puts the earlier values back for a listed reviewer, if nobody has touched
them since. Nothing here deletes a record.
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from agent_inbox import policy
from agent_inbox.models import (
    APPLIED_STATUSES, AUTO_APPLIED_STATUS, DECISION_NOTE_MAX, OPEN_STATUS, UNDONE_STATUS, WAIT_DETAIL_MAX,
    ChangeProposal,
)
from agent_inbox.proposals import (
    _apply, _as_caller, _check_seen, _collection, _duplicate_answer, _history, _join_notes, _keys_by_company, _locked,
    _plain, _Refusal, _require_person, _state_of, _tag_audit, _tool_outcome, conflicts_for, snapshot,
    target_state_reason,
)
from agent_inbox.validation import ServiceError, payload_sha256, strict_object, text_field

logger = logging.getLogger(__name__)

# An audited write stores its AuditLog row in the same transaction as the record,
# a moment after the record's updated_at.
AUDIT_LAG = timedelta(seconds=30)

SWITCHED_OFF = 'switched_off'
NEEDS_CLICK = 'needs_click'

_FIXED_DETAIL = {
    SWITCHED_OFF: 'Automatic changes are switched off, so a person decides.',
    'not_an_agent': 'Only changes from a known agent account are applied automatically.',
    'no_evidence': 'It does not say which source it rests on (a quote and where it comes from).',
    'no_evidence_date': 'It does not say when the source said this, so a later change by a person cannot be ruled out.',
    'conflict': 'Another open suggestion changes the same thing.',
    'already_applied': 'The same change was made a moment ago.',
    'record_changed': 'The record changed while this was being applied.',
    'apply_error': 'It could not be applied because of an unexpected error. Nothing was changed.',
}


class _Wait(Exception):
    """Why a proposal waits for a person."""

    def __init__(self, code, detail=None):
        super().__init__(code)
        self.code = code
        self.detail = (detail or _FIXED_DETAIL[code])[:WAIT_DETAIL_MAX]


class ServerRequest:
    """The caller of a write that has no web request of its own.

    The write path and the serializers read ``user``. ``auth`` is set so that this is
    never taken for a person's website sign-in.
    """

    method = 'POST'
    path = ''
    auth = 'agent_inbox.auto_apply'

    def __init__(self, user):
        self.user = user
        self.META = {}
        self.GET = {}
        self.headers = {}
        self.data = {}


# ------------------------------------------------------------------ history of a record


def _may_touch(changes, fields):
    """Whether an audit row's ``changes`` may cover one of ``fields``. Unknown shapes count as yes."""
    if not isinstance(changes, dict):
        return True
    if fields & set(changes):
        return True
    before, after = changes.get('before'), changes.get('after')
    if before is None and after is None:
        return False
    if isinstance(before, dict) and isinstance(after, dict):
        return any(before.get(field) != after.get(field) for field in fields)
    return True


def _writes_since(model, record_id, since):
    from crm_app.models import AuditLog

    return AuditLog.objects.filter(
        model_name=model.__name__, record_id=str(record_id), timestamp__gte=since,
        action__in=('CREATE', 'UPDATE', 'DELETE'),
    )


def _rests_on_older_source(row, evidence_at):
    """An automatic change made on a source that is not newer than this one may be replaced by it."""
    data = row.additional_data if isinstance(row.additional_data, dict) else {}
    if data.get('applied_automatically') is not True:
        return False
    from agent_inbox.validation import aware_datetime
    try:
        return aware_datetime(data.get('evidence_occurred_at'), 'evidence_occurred_at') <= evidence_at
    except ServiceError:
        return False


def _check_untouched_since(model, instance, fields, evidence_at):
    """Raise _Wait when one of ``fields`` was, or may have been, changed after the source said it."""
    from django.contrib.admin.models import LogEntry

    rows = list(_writes_since(model, instance.pk, evidence_at))
    for row in rows:
        if _may_touch(row.changes, fields) and not _rests_on_older_source(row, evidence_at):
            raise _Wait('changed_since_evidence',
                        'The same details were changed in the CRM after the source said this.')
    if LogEntry.objects.filter(object_id=str(instance.pk), action_time__gte=evidence_at).exists():
        raise _Wait('changed_since_evidence', 'The record was edited in the admin site after the source said this.')
    # A save that left no history (a script, an import) may have changed anything.
    if instance.updated_at > evidence_at and not any(
            instance.updated_at - AUDIT_LAG <= row.timestamp <= instance.updated_at + AUDIT_LAG for row in rows):
        raise _Wait('changed_since_evidence',
                    'The record was saved after the source said this, and its history does not show what changed.')


# ------------------------------------------------------------------ applying


def _check_class(proposal, instance):
    answer = policy.classify(proposal.kind, proposal.target_collection, proposal.patch, instance)
    if answer.name == policy.REFUSED:
        raise _Wait(NEEDS_CLICK, 'It changes something that is not on the list of allowed changes.')
    if answer.name != policy.AUTOMATIC:
        raise _Wait(NEEDS_CLICK, f'Always decided by a person: {"; ".join(dict.fromkeys(answer.click))}.')


def _check_evidence(proposal):
    if not proposal.evidence_quote or not proposal.evidence_source_system:
        raise _Wait('no_evidence')
    if proposal.evidence_occurred_at is None:
        raise _Wait('no_evidence_date')


def _check_state(proposal, instance):
    state = _state_of(instance, proposal.company_id)
    if state != 'present':
        proposal.target_state = state
        raise _Wait(state, target_state_reason(proposal))
    company = proposal.company
    if company.is_active is False:
        raise _Wait('inactive', 'The company is marked inactive.')


def _check_no_rival(proposal):
    now = timezone.now()
    if conflicts_for([proposal]).get(proposal.pk):
        raise _Wait('conflict')
    if proposal.kind == 'new_contact':
        rivals = ChangeProposal.objects.filter(
            company_id=proposal.company_id, kind='new_contact', status=OPEN_STATUS, expires_at__gt=now,
        ).exclude(pk=proposal.pk).values_list('company_id', 'patch')
        wanted = _keys_by_company((company_id, patch.get('email'), patch.get('name')) for company_id, patch in rivals)
        if _duplicate_answer(wanted, proposal.company_id, proposal.patch) == 'duplicate':
            raise _Wait('conflict')
    if proposal.kind != 'field_update' and ChangeProposal.objects.filter(
            fingerprint=proposal.fingerprint, status__in=APPLIED_STATUSES).exists():
        # Two identical requests at the same moment: the first one won.
        raise _Wait('already_applied')


def _check_cap(proposal):
    cap = policy.auto_apply_daily_cap()
    used = ChangeProposal.objects.filter(
        proposer_id=proposal.proposer_id, auto_applied_at__gte=timezone.now() - timedelta(hours=24)).count()
    if used >= cap:
        raise _Wait('daily_cap', f'The daily limit of {cap} automatic changes for this agent is reached.')


def _evidence_reference(proposal):
    """What the audit row says about the evidence: where to find it, never its text."""
    return {
        'applied_via': 'auto_apply',
        'applied_automatically': True,
        'applied_by_agent': proposal.proposer_username,
        'evidence_source_system': proposal.evidence_source_system,
        'evidence_source_ref': proposal.evidence_source_ref,
        'evidence_occurred_at': proposal.evidence_occurred_at.isoformat(),
        'evidence_activity_id': str(proposal.activity_id or ''),
    }


def _undo_data(proposal, before, record):
    """What undo needs: the earlier values, the values as written, and a created record's version."""
    if proposal.kind in policy.CREATE_KINDS:
        return {'version': str(record.get('updated_at') or '')}
    after = {key: record.get(key) for key in before}
    if proposal.kind == 'note':
        # Only a digest: a purged source must not leave its text here.
        after = {'notes_sha256': payload_sha256(after['notes'])}
    return {'before': before, 'after': after}


def _apply_now(proposal_id, user_id):
    from django.contrib.auth import get_user_model

    from crm_app.models import Company

    # Lock order: agent, proposal, record. The agent's row serialises its own changes,
    # so the cap holds and a repeated request finds the first one done. no_key: adding
    # rows that point at the agent is not held up.
    user = get_user_model().objects.select_for_update(no_key=True).filter(pk=user_id).first()
    proposal = _locked(proposal_id)
    if proposal.status != OPEN_STATUS:
        return
    model, serializer_class = _collection(proposal.target_collection)
    updating = proposal.kind in policy.UPDATE_KINDS
    if updating:
        instance = model.objects.select_for_update().filter(pk=proposal.target_id).first()
        if instance is None:
            proposal.target_state = 'missing'
            raise _Wait('missing', target_state_reason(proposal))
    else:
        instance = None
        proposal.company = Company.objects.select_for_update().get(pk=proposal.company_id)
    _check_class(proposal, instance)
    if not policy.auto_apply_enabled():
        raise _Wait(SWITCHED_OFF)
    if not policy.may_apply_automatically(user):
        raise _Wait('not_an_agent')
    _check_evidence(proposal)
    if updating:
        _check_state(proposal, instance)
    elif proposal.company.is_active is False:
        raise _Wait('inactive', 'The company is marked inactive.')
    _check_no_rival(proposal)
    before = {}
    if updating:
        if proposal.kind == 'field_update':
            _check_untouched_since(model, instance, set(proposal.patch), proposal.evidence_occurred_at)
        current = _plain(serializer_class(instance).data)
        before = {key: current.get(key) for key in proposal.patch}
    _check_cap(proposal)

    request = ServerRequest(user)
    applied = dict(proposal.patch)
    try:
        record_id, audit, _reply = _apply(request, proposal, applied, automatic=_evidence_reference(proposal))
    except _Refusal as refusal:
        # Rolled back with everything _apply noted on the proposal; it simply waits.
        error = refusal.error
        if error.code in ('record_changed', 'target_missing'):
            raise _Wait('record_changed', error.extra.get('target_state_reason') or None) from None
        raise _Wait(str(error.code)[:40], error.detail) from None

    record = _plain(serializer_class(model.objects.get(pk=record_id)).data)
    now = timezone.now()
    proposal.status = AUTO_APPLIED_STATUS
    proposal.auto_applied_at = now
    proposal.applied_patch = applied
    proposal.applied_record_id = str(record_id)
    proposal.applied_audit_id = audit.pk
    proposal.undo_data = _undo_data(proposal, before, record)
    proposal.last_apply_error = ''
    _history(proposal, 'applied automatically', request, '')
    proposal.save()


def attempt(proposal):
    """Apply a proposal that was just stored if the rules allow it; otherwise note why it waits.

    Never raises for a reason to wait. Updates ``proposal`` in place.
    """
    try:
        with transaction.atomic():
            _apply_now(proposal.pk, proposal.proposer_id)
        waits = None
    except _Wait as wait:
        waits = wait
    except Exception:  # the stored proposal must survive any failure to apply it
        logger.exception('Automatic apply failed for proposal %s; it waits for a person', proposal.pk)
        waits = _Wait('apply_error')
    if waits is not None:
        ChangeProposal.objects.filter(pk=proposal.pk, status=OPEN_STATUS).update(
            wait_code=waits.code, wait_detail=waits.detail)
    proposal.refresh_from_db()
    return proposal


# ------------------------------------------------------------------ undoing


def _not_undone(proposal, code, detail):
    return ServiceError(409, code, f'{detail} Nothing was undone.', proposal=_plain(snapshot(proposal)))


CHANGED_SINCE = 'This was changed again after the automatic change, so the earlier value is not put back.'


def _check_still_ours(proposal, model, instance, current):
    """Refuse the undo when somebody has touched what the automatic change wrote."""
    data = proposal.undo_data or {}
    from crm_app.models import AuditLog

    if _state_of(instance, proposal.company_id) == 'moved':
        raise _not_undone(proposal, 'record_changed', 'This record now belongs to another company.')
    if proposal.kind in policy.CREATE_KINDS:
        if str(current.get('updated_at') or '') != data.get('version'):
            raise _not_undone(proposal, 'record_changed',
                              'Somebody has worked on this record since it was added automatically.')
        fields = None
    elif proposal.kind == 'note':
        if payload_sha256(current.get('notes')) != (data.get('after') or {}).get('notes_sha256'):
            raise _not_undone(proposal, 'record_changed', 'The notes were edited after this text was added.')
        fields = {'notes'}
    else:
        after = data.get('after') or {}
        if not after or any(current.get(key) != value for key, value in after.items()):
            raise _not_undone(proposal, 'record_changed', CHANGED_SINCE)
        fields = set(after)
    # The values are as written; a change there and back again still counts.
    ours = AuditLog.objects.filter(pk=proposal.applied_audit_id).first()
    since = ours.timestamp if ours is not None else proposal.auto_applied_at
    later = _writes_since(model, instance.pk, since).exclude(pk=proposal.applied_audit_id)
    if any(fields is None or _may_touch(row.changes, fields) for row in later):
        raise _not_undone(proposal, 'record_changed', CHANGED_SINCE)


def _undo_patch(request, proposal, current):
    """The update that takes the change back. A created record is retired, never deleted."""
    if proposal.kind == 'task':
        return {'status': 'Cancelled'}
    if proposal.kind == 'new_contact':
        line = (f'Added automatically; the addition was undone by {request.user.username} '
                f'on {timezone.localdate():%d %b %Y}.')
        return {'is_active': False, 'notes': _join_notes(current.get('notes'), line)}
    before = (proposal.undo_data or {}).get('before') or {}
    return {key: value for key, value in before.items() if current.get(key) != value}


def undo(request, proposal_id, body):
    """A listed reviewer takes back a change that was applied automatically.

    Works while AGENT_AUTO_APPLY_ENABLED is off. ``body``: {note, seen_version}.
    """
    from crm_app.mcp import update_record
    from crm_app.models import AuditLog

    _require_person(request)
    strict_object(body, {'note', 'seen_version'}, required=('note', 'seen_version'))
    note = text_field(body, 'note', DECISION_NOTE_MAX, required=True, multiline=True)
    with transaction.atomic():
        proposal = _locked(proposal_id)
        if proposal.status != AUTO_APPLIED_STATUS:
            detail = ('This change was already undone.' if proposal.status == UNDONE_STATUS
                      else 'Only a change that was applied automatically can be undone here.')
            raise ServiceError(409, 'not_undoable', detail, status=proposal.status)
        _check_seen(proposal, body)
        model, serializer_class = _collection(proposal.target_collection)
        record_id = proposal.applied_record_id
        instance = model.objects.select_for_update().filter(pk=record_id).first()
        if instance is None:
            raise _not_undone(proposal, 'target_missing', 'The record no longer exists.')
        current = _plain(serializer_class(instance).data)
        _check_still_ours(proposal, model, instance, current)
        patch = _undo_patch(request, proposal, current)
        before_ids = set(AuditLog.objects.filter(model_name=model.__name__, record_id=str(record_id))
                         .values_list('pk', flat=True))
        outcome, detail = _tool_outcome(_as_caller(request, lambda: update_record(
            proposal.target_collection, str(record_id), json.dumps(patch),
            expected_version=str(current.get('updated_at') or ''),
            expected_values=json.dumps({key: current.get(key) for key in patch}),
        )))
        if outcome == 'changed':
            raise _not_undone(proposal, 'record_changed', CHANGED_SINCE)
        if outcome != 'ok':
            raise ServiceError(422, 'undo_refused',
                               'The record does not accept the earlier values any more. Nothing was undone; '
                               'correct it on its own page.', errors=_plain(detail))
        audit = _tag_audit(model.__name__, record_id, before_ids, proposal, {
            'applied_via': 'auto_apply_undo', 'undoes_audit_id': str(proposal.applied_audit_id or ''),
        })
        proposal.status = UNDONE_STATUS
        proposal.undone_by = request.user
        proposal.undone_by_username = str(request.user.username)[:150]
        proposal.undone_at = timezone.now()
        proposal.undo_note = note
        proposal.undo_audit_id = audit.pk
        _history(proposal, 'undone', request, note)
        proposal.save()
    return proposal

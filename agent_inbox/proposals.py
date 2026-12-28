"""Change proposals: storing them, and a person's decision on them.

Storing a proposal changes nothing by itself. Once stored, a change in the
automatic class is handed to ``agent_inbox.auto_apply``, which applies it at once
when AGENT_AUTO_APPLY_ENABLED is on and every check passes; every other proposal
waits for a person. Accepting one applies it
through the guarded MCP write path (``crm_app.mcp.update_record`` with
``expected_version`` and ``expected_values``, or ``create_record`` for a new
contact or task), run as the reviewer, inside one transaction with the
proposal's own update. The AuditLog row that path writes is tagged with the
proposal id. A refused or failed apply writes nothing to the target.

Rules a reviewer of this module should know:

- A reviewer is a person signed in to the website who did not make the
  proposal and did not record its evidence (``policy.review_refusal``).
- Every decision carries the ``seen_version`` the API returned with the
  proposal. If the proposal changed since (for example its current values were
  re-read after the record changed), the decision is refused with the fresh
  snapshot and nothing is applied.
- A contact created from a proposal gets every ``receives_*`` email flag off
  and is never primary. Which changes always wait for a person's click is listed
  in ``policy.CHANGE_CLASSES``.
- A deal is moved to Won or Lost, or has its value changed, only by a person's
  click: ``_apply`` gives the write path its authorization for that change alone,
  and never gives one for an automatic change. Moving a deal to an open stage takes
  its closing date away, and every close brings its own.
- Accepting sorts the change again, with the record as it is then. When the reasons
  it needs a person are not the ones the reviewer was shown, nothing is applied and
  the reviewer gets the fresh view.
- Values the record already has are left out of a field update before it is stored,
  so they cannot make a rejected change look like a new one.
- A newer proposal replaces an older open one only when both come from the
  same proposer and the newer one's evidence is not older. Proposals from
  different proposers for the same fields stay open side by side and are
  reported as conflicting.
- An agent account may link only an activity it recorded itself. Any other
  activity gets the same refusal, whatever the quote. Refused attempts count
  towards the proposer's daily cap.
- Only one open proposal per fingerprint. An agent may not raise a decided
  fingerprint again; a person may, and a person may reopen a rejected one.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from agent_inbox import policy
from agent_inbox.models import (
    APPLIED_STATUSES, APPLY_ERROR_MAX, AUTO_APPLIED_STATUS, DECIDED_STATUSES, DECISION_NOTE_MAX, EVIDENCE_QUOTE_MAX,
    MODEL_NAME_MAX, OPEN_STATUS, PATCH_VALUE_MAX, PROPOSER_KIND_CHOICES, RATIONALE_MAX, SOURCE_REF_MAX,
    SOURCE_SYSTEM_CHOICES, SOURCE_URL_MAX, UNDONE_STATUS, WAIT_DETAIL_MAX, Activity, ChangeProposal, ProposalRefusal,
)
from agent_inbox.redaction import in_lock_order, is_redacted_source, lock_source, rests_on_purged
from agent_inbox.validation import (
    ServiceError, bad, batch_field, checked_url, choice, has_control, optional_uuid, past_datetime, payload_sha256,
    quote_occurs_in, source_ref_field, strict_object, text_field, unprocessable, url_field, uuid_value,
)

PROPOSAL_KEYS = frozenset({
    'kind', 'target_collection', 'target_id', 'company_id', 'patch',
    'evidence_quote', 'evidence_source_system', 'evidence_source_ref', 'evidence_source_url',
    'evidence_occurred_at', 'activity_id', 'rationale', 'proposer_kind', 'model', 'prompt_version',
    'confidence', 'batch_key', 'click_because',
})
MULTILINE_FIELDS = frozenset({'notes', 'description'})
BULK_REJECT_MAX = 200
RECORD_CHANGED_DETAIL = (
    'The record changed after this proposal was made. Nothing was applied; the current values '
    'were re-read. Review them and accept again if the change is still right.'
)
STALE_VIEW_DETAIL = (
    'This proposal changed since it was loaded. Nothing was done; reload it and decide again.'
)
ACTIVITY_NOT_USABLE_DETAIL = (
    'activity_id must be a live activity of this company whose body you may read: one you recorded, '
    'or one recorded by a capture job or a person and not restricted'
)
# Refusals recorded so they count towards the daily cap.
COUNTED_REFUSAL_STATUSES = frozenset({400, 403, 404, 409, 422})


def _not_enabled():
    return ServiceError(403, 'not_enabled', policy.PROPOSALS_DISABLED_DETAIL)


def _plain(value):
    return json.loads(json.dumps(value, default=str))


def _collection(collection):
    from crm_app.mcp import _COLLECTION_MAP, _get_serializer_class

    model, path = _COLLECTION_MAP[collection]
    return model, _get_serializer_class(path)


def _same(serializer_class, key, current, proposed):
    from crm_app.mcp import _guarded_field_equal

    field = serializer_class().fields.get(key)
    if current in (None, '') and proposed in (None, ''):
        return True
    return _guarded_field_equal(field, current, proposed)


def _same_version(left, right):
    from crm_app.mcp import _guarded_version

    a, b = _guarded_version(left), _guarded_version(right)
    return a is not None and a == b


def _iso(value):
    return value.isoformat() if value else None


def expire_due():
    """Mark open proposals past their expiry as expired. Returns the number changed.

    Run on writes (a new proposal) and by ``manage.py expire_change_proposals``,
    never on a read: reads show a due proposal as expired (``effective_status``).
    """
    now = timezone.now()
    due = ChangeProposal.objects.filter(status=OPEN_STATUS, expires_at__lte=now)
    with transaction.atomic():
        ids = list(in_lock_order(due).values_list('pk', flat=True))
        return ChangeProposal.objects.filter(pk__in=ids).update(status='expired', updated_at=now) if ids else 0


def _is_due(proposal, now=None):
    return bool(proposal.expires_at) and proposal.expires_at <= (now or timezone.now())


def _store_expired_if_due(proposal):
    """Store an open proposal that is past its expiry as expired. True when it was."""
    if proposal.status == OPEN_STATUS and _is_due(proposal):
        proposal.status = 'expired'
        proposal.save()
        return True
    return False


def _expired_error():
    return ServiceError(409, 'expired', 'Proposal has expired', status='expired')


def effective_status(proposal):
    """The status a reader sees: an open proposal past its expiry reads as expired."""
    if proposal.status == OPEN_STATUS and _is_due(proposal):
        return 'expired'
    return proposal.status


EXPIRY_WARNING_DAYS = 7


def expiring_soon_count(queryset, days=EXPIRY_WARNING_DAYS):
    """How many of ``queryset`` are open and expire within ``days`` (one COUNT query)."""
    now = timezone.now()
    return queryset.filter(status=OPEN_STATUS, expires_at__gt=now,
                           expires_at__lte=now + timedelta(days=days)).count()


def with_effective_status(queryset, statuses):
    """Filter by the statuses a reader sees, without writing."""
    from django.db.models import Q

    now = timezone.now()
    condition = Q(status__in=[s for s in statuses if s not in ('proposed', 'expired')])
    if 'proposed' in statuses:
        condition |= Q(status=OPEN_STATUS, expires_at__gt=now)
    if 'expired' in statuses:
        condition |= Q(status='expired') | Q(status=OPEN_STATUS, expires_at__lte=now)
    return queryset.filter(condition)


# ------------------------------------------------------------------ what the reviewer saw
#
# A proposal watches the values its before/after shows: the fields it patches,
# which are also the fields of its stored snapshot (current_values). It is
# "changed since the suggestion" only when one of those values differs from the
# snapshot (compared as below), or when the target's state changed:
# - an update proposal's record was deleted ('missing'), moved to another company
#   ('moved': a contact whose company is no longer the proposal's), or made
#   inactive ('inactive': is_active false on the company or contact), or came back;
# - a new-contact proposal's duplicate check changed: a contact with the proposed
#   email or name now exists at the company ('duplicate'), or no longer does.
# A note only appends, to the notes as they are when it is accepted, so it watches
# the target's state and not the notes text. That text is not stored either: a
# person sees the notes as they are now, as context (current_notes).
# An edit to any other field of the record moves its updated_at but changes
# nothing here. updated_at is only the cheap signal to re-read the values.

# States in which a suggestion can never be accepted, whatever the reviewer saw:
# the record is gone, it now belongs to another company, or the contact to be
# created already exists at the company.
NEVER_ACCEPTABLE_STATES = frozenset({'missing', 'moved', 'duplicate'})
# States in which an accept must carry the reviewer's explicit acknowledgement:
# an inactive record (a contact created from a suggestion starts inactive, and a
# company's active flag is not always right). Applying never activates it.
ACKNOWLEDGE_STATES = {'inactive': 'acknowledge_inactive'}


def watched_fields(proposal):
    """The fields whose values a reviewer compares for this proposal (none for an append-only note)."""
    if proposal.kind == 'note':
        return []
    return sorted(set(proposal.patch or {}) | set(proposal.current_values or {}))


# Fields whose letter case carries no meaning.
_CASELESS_FIELDS = frozenset({'email'})


def _watched_value(key, value):
    """A value as compared for "changed": None and '' alike, spacing ignored, case where meaningless."""
    if value is None:
        return ''
    if not isinstance(value, str):
        return value
    text = ' '.join(value.split())
    if key in _CASELESS_FIELDS:
        return text.casefold()
    if key in ('website', 'linkedin_url'):
        return _fingerprint_value(key, text)
    return text


def _watched_same(serializer_class, key, left, right):
    return _watched_value(key, left) == _watched_value(key, right) or _same(serializer_class, key, left, right)


def _values_differ(serializer_class, proposal, current):
    snapshot_values = proposal.current_values or {}
    return any(not _watched_same(serializer_class, key, current.get(key), snapshot_values.get(key))
               for key in watched_fields(proposal))


def stored_state(proposal):
    if proposal.target_state:
        return proposal.target_state
    return 'no_duplicate' if proposal.kind == 'new_contact' else 'present'


def _state_from(is_active, company_id, proposal_company_id):
    """present | moved | inactive for a target that exists (moved wins over inactive)."""
    if company_id is not None and proposal_company_id is not None and str(company_id) != str(proposal_company_id):
        return 'moved'
    return 'inactive' if is_active is False else 'present'


def _parent_company_id(instance):
    from crm_app.models import Company
    return None if isinstance(instance, Company) else getattr(instance, 'company_id', None)


def _state_of(instance, proposal_company_id=None):
    return _state_from(getattr(instance, 'is_active', True), _parent_company_id(instance), proposal_company_id)


def target_state_reason(proposal):
    """A short sentence the review page can show as it is, or '' when there is nothing to say."""
    noun = {'contact': 'contact', 'company': 'company', 'opportunity': 'deal'}.get(proposal.target_collection, 'record')
    return {
        'inactive': (
            'This contact is inactive: nothing is emailed to it until someone activates it. Applying the change '
            'keeps it inactive.' if noun == 'contact' else
            f'This {noun} is marked inactive. Applying the change keeps it inactive.'
        ),
        'missing': 'This record no longer exists.',
        'moved': f'This {noun} now belongs to another company.',
        'duplicate': 'A contact with this email or name already exists at the company.',
    }.get(stored_state(proposal), '')


def _keys_by_company(rows):
    """{company id: (emails, names)} of (company id, email, name) rows, compared as watched values."""
    keys = {}
    for company_id, email, name in rows:
        emails, names = keys.setdefault(company_id, (set(), set()))
        if email:
            emails.add(_watched_value('email', email))
        if name:
            names.add(_watched_value('name', name).casefold())
    return keys


def _contact_keys(company_ids):
    """The emails and names of the companies' contacts; one query."""
    from crm_app.models import Contact

    return _keys_by_company(
        Contact.objects.filter(company_id__in=set(company_ids)).values_list('company_id', 'email', 'name'))


def _duplicate_answer(existing, company_id, patch):
    """'duplicate' when a contact of the company has the proposed email or name, else 'no_duplicate'."""
    emails, names = existing.get(company_id, (set(), set()))
    email = _watched_value('email', (patch or {}).get('email'))
    name = _watched_value('name', (patch or {}).get('name')).casefold()
    return 'duplicate' if (email and email in emails) or (name and name in names) else 'no_duplicate'


def _duplicate_states(proposals):
    """{proposal pk: 'duplicate' | 'no_duplicate'} for new-contact proposals, in one query."""
    existing = _contact_keys(p.company_id for p in proposals)
    return {p.pk: _duplicate_answer(existing, p.company_id, p.patch) for p in proposals}


def seen_version(proposal):
    """Digest of everything a decision is about. Changes whenever any of it changes.

    The record's own version (updated_at) is not part of it: an edit to a field
    the proposal does not watch leaves the reviewer's view valid.
    """
    return payload_sha256({
        'id': str(proposal.pk), 'status': proposal.status, 'kind': proposal.kind,
        'target': [proposal.target_collection, proposal.target_id], 'patch': proposal.patch,
        'current_values': proposal.current_values, 'target_state': stored_state(proposal),
        'target_changed_at': _iso(proposal.target_changed_at), 'click_reasons': proposal.click_reasons or [],
        # Every decision and reopening adds a history entry, so a view loaded
        # before a rejection and reopening no longer matches.
        'decisions': len(proposal.history or []),
    })[:40]


def current_notes(proposals):
    """{proposal id: the record's notes as they are now} for the open note proposals among these.

    Read when shown and never stored: the notes can quote a message that is purged later.
    Left out for a contact that has moved to another company. At most one query per collection.
    """
    rows = [p for p in proposals if p.kind == 'note' and effective_status(p) == OPEN_STATUS]
    result = {}
    for collection in {p.target_collection for p in rows}:
        group = [p for p in rows if p.target_collection == collection]
        model, _ = _collection(collection)
        owner = 'pk' if collection == 'company' else 'company_id'
        found = {str(pk): (company_id, notes) for pk, company_id, notes in model.objects.filter(
            pk__in={_uuid_or_none(p.target_id) for p in group}).values_list('pk', owner, 'notes')}
        for p in group:
            company_id, notes = found.get(str(p.target_id), (None, ''))
            if company_id == p.company_id:
                result[p.pk] = notes or ''
    return result


def shown_values(proposal, notes=None):
    """current_values for a person. ``notes`` is what current_notes gave for a whole page."""
    notes = current_notes([proposal]) if notes is None else notes
    return {'notes': notes[proposal.pk]} if proposal.pk in notes else proposal.current_values


def snapshot(proposal):
    return {
        'id': str(proposal.pk), 'seen_version': seen_version(proposal), 'status': proposal.status,
        'patch': proposal.patch, 'current_values': shown_values(proposal),
        'expected_version': proposal.expected_version, 'target_state': stored_state(proposal),
        'target_changed_at': _iso(proposal.target_changed_at),
        'wait_code': proposal.wait_code, 'wait_detail': proposal.wait_detail,
        'click_reasons': proposal.click_reasons or [],
    }


def _check_seen(proposal, body):
    if body.get('seen_version') != seen_version(proposal):
        raise ServiceError(409, 'stale_view', STALE_VIEW_DETAIL, proposal=_plain(snapshot(proposal)))


def _history(proposal, action, request, note):
    proposal.history = [*(proposal.history or []), {
        'action': action, 'by': str(request.user.username)[:150], 'at': timezone.now().isoformat(),
        'note': note,
    }]


# ------------------------------------------------------------------ the patch


def _clean_value(key, value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise bad(f'patch.{key} must be a string or null')
    value = value.replace('\r\n', '\n').replace('\r', '\n').strip()
    if len(value) > PATCH_VALUE_MAX:
        raise bad(f'patch.{key} must be at most {PATCH_VALUE_MAX} characters')
    if has_control(value, allow_newlines=key in MULTILINE_FIELDS):
        raise bad(f'patch.{key} contains control or invisible characters')
    return value


def _check_fields(kind, collection, keys):
    allowed = policy.allowed_fields(kind, collection)
    blocked = sorted(set(keys) - allowed)
    if blocked:
        raise unprocessable(
            'field_not_allowed',
            f'A {kind} proposal on {collection} may not change: {", ".join(blocked)}. '
            f'Allowed: {", ".join(sorted(allowed)) or "nothing"}.',
            blocked_fields=blocked, allowed_fields=sorted(allowed),
        )


def _clean_patch(kind, collection, patch):
    if not isinstance(patch, dict) or not patch:
        raise bad('patch must be a non-empty object of field -> proposed value')
    _check_fields(kind, collection, patch)
    cleaned = {key: _clean_value(key, value) for key, value in patch.items()}
    if kind == 'note' and not cleaned.get('notes'):
        raise bad('patch.notes must carry the text to append')
    missing = sorted(policy.PROPOSAL_REQUIRED_FIELDS.get(kind, frozenset()) - {
        key for key, value in cleaned.items() if value
    })
    if missing:
        raise bad(f'A {kind} proposal needs: {", ".join(missing)}')
    return cleaned


def _join_notes(current, text):
    current = (current or '').rstrip()
    return f'{current}{policy.NOTE_SEPARATOR}{text}' if current else text


def _serializer_check(serializer):
    if not serializer.is_valid():
        raise unprocessable('invalid_value', 'The proposed values do not pass the record\'s validation',
                            errors=_plain(serializer.errors))


def _check_task_relations(company_id, patch):
    from crm_app.models import Contact, Contract, Opportunity

    for key, model in (('related_contact', Contact), ('related_contract', Contract),
                       ('related_opportunity', Opportunity)):
        value = patch.get(key)
        if not value:
            continue
        pk = uuid_value(value, f'patch.{key}')
        obj = model.objects.filter(pk=pk).only('pk', 'company_id').first()
        if obj is None or obj.company_id != company_id:
            raise unprocessable('wrong_company', f'patch.{key} is not a record of this company')


def _check_opportunity(instance, patch):
    """What a closed deal needs, so that it lands in the right month of the sales figures."""
    if patch.get('lost_reason') == instance.DUPLICATE:
        raise unprocessable('invalid_value', 'Marking a deal as a duplicate is done by a person on the deal page')
    stage = patch.get('stage') or instance.stage
    # The deal as it would be afterwards. An update of something else is not held up by an older mismatch.
    if patch.get('stage') in policy.CLOSED_DEAL_STAGES and not patch.get('actual_close_date'):
        # A date the deal already has is from an earlier close.
        raise unprocessable('close_date_required',
                            f'Moving a deal to {stage} needs actual_close_date: the day it was {stage.lower()}')
    if 'stage' in patch or 'actual_close_date' in patch:
        closed_on = patch.get('actual_close_date', instance.actual_close_date)
        if stage in policy.CLOSED_DEAL_STAGES and not closed_on:
            raise unprocessable('close_date_required', f'A deal that is {stage} needs its actual_close_date')
        if stage not in policy.CLOSED_DEAL_STAGES and closed_on:
            raise unprocessable('invalid_value',
                                f'A deal in the stage {stage} is open and has no actual_close_date: '
                                'it cannot be kept or set')
    if patch.get('lost_reason') and stage != 'Lost':
        raise unprocessable('invalid_value', 'lost_reason applies only to a deal that is Lost')


def _only_changes(serializer_class, instance, current, patch):
    """The part of a field update that would change the record, with what a deal's stage brings along.

    A closing date stays with a close even when the record already has it, and a move
    to an open stage clears one that is there, so the reviewer sees both.
    """
    changes = {key: value for key, value in patch.items()
               if not _same(serializer_class, key, current.get(key), value)}
    if instance._meta.model_name == 'opportunity' and changes.get('stage'):
        if patch.get('actual_close_date'):
            changes['actual_close_date'] = patch['actual_close_date']  # with an open stage: _check_opportunity refuses
        elif changes['stage'] not in policy.CLOSED_DEAL_STAGES and instance.actual_close_date:
            changes['actual_close_date'] = None
    return changes


_PHONE_PUNCTUATION = re.compile(r'[\s().\-/]')


def _fingerprint_value(key, value):
    """The value as compared for duplicates: spacing, and case where it carries no meaning, ignored."""
    if not isinstance(value, str):
        return value
    text = ' '.join(value.split())
    if key == 'email':
        return text.casefold()
    if key in ('phone', 'mobile'):
        return _PHONE_PUNCTUATION.sub('', text)
    if key in ('website', 'linkedin_url'):
        scheme, sep, rest = text.partition('://')
        host, slash, path = rest.partition('/')
        return (f'{scheme.casefold()}{sep}{host.casefold()}{slash}{path}' if sep else text.casefold()).rstrip('/')
    return text


def _fingerprint(kind, collection, target_id, company_id, patch):
    patch = {key: _fingerprint_value(key, value) for key, value in patch.items()}
    if kind == 'new_contact':
        basis = {'kind': kind, 'company': str(company_id), 'email': patch.get('email') or ''}
    elif kind == 'note':
        basis = {'kind': kind, 'collection': collection, 'target': target_id, 'text': patch['notes']}
    elif kind == 'task':
        basis = {'kind': kind, 'company': str(company_id), 'patch': patch}
    else:
        basis = {'kind': kind, 'collection': collection, 'target': target_id, 'patch': patch}
    return payload_sha256({'v': 2, **basis})


# ------------------------------------------------------------------ create


def _resolve_target(body, kind):
    from crm_app.models import Company

    collections = policy.collections_for(kind)
    collection = body.get('target_collection') or (collections[0] if len(collections) == 1 else None)
    if collection not in collections:
        raise unprocessable(
            'collection_not_allowed',
            f'A {kind} proposal targets one of: {", ".join(collections)}. '
            'Contracts, quotes and invoices cannot be changed through proposals.',
        )
    company_id = optional_uuid(body, 'company_id')
    if kind in policy.CREATE_KINDS:
        if body.get('target_id'):
            raise bad(f'A {kind} proposal creates a record; leave target_id empty')
        company = Company.objects.filter(pk=company_id).first() if company_id else None
        if company is None:
            raise unprocessable('unknown_record', 'company_id is required and must exist')
        return collection, '', None, company
    target_uuid = uuid_value(body.get('target_id'), 'target_id')
    model, _ = _collection(collection)
    instance = model.objects.filter(pk=target_uuid).first()
    if instance is None:
        raise unprocessable('unknown_record', f'{collection} {target_uuid} does not exist')
    company = instance if collection == 'company' else instance.company
    if company_id and company_id != company.pk:
        raise unprocessable('wrong_company', 'company_id does not match the target record')
    return collection, str(target_uuid), instance, company


def _linked_activity(body, user, company):
    activity_id = optional_uuid(body, 'activity_id')
    if not activity_id:
        return None
    activity = Activity.objects.select_related('recorded_by').filter(pk=activity_id).first()
    if policy.is_agent_account(user):
        # One answer for every activity an agent cannot use, so nothing about
        # other recorders' activities can be learned from the reply.
        if (activity is None or activity.is_void or activity.company_id != company.pk
                or not policy.can_read_activity_body(user, activity)):
            raise unprocessable('activity_not_usable', ACTIVITY_NOT_USABLE_DETAIL)
        return activity
    if activity is None:
        raise unprocessable('unknown_record', 'activity_id does not exist')
    if activity.is_void:
        raise unprocessable('activity_void', 'activity_id refers to a voided activity')
    if activity.company_id != company.pk:
        raise unprocessable('wrong_company', 'activity_id belongs to another company')
    return activity


def _refuse_purged(ref):
    if is_redacted_source(ref):
        raise ServiceError(409, 'source_redacted',
                           'This source was removed under the mail-capture rules and cannot be cited')


def _hold_source(activity, ref):
    """Keep the cited message from being purged until this transaction ends; refuse when it already was.

    First in the transaction: a purge locks the message and then its suggestions, too.
    """
    if activity is not None:
        list(Activity.objects.select_for_update(no_key=True).filter(pk=activity.pk).values_list('pk'))
    elif ref:
        lock_source(ref)
    _refuse_purged(ref)


def _evidence(body, user, proposer_kind, company):
    quote = text_field(body, 'evidence_quote', EVIDENCE_QUOTE_MAX, multiline=True, allow_format=True)
    if proposer_kind in policy.EVIDENCE_REQUIRED_KINDS and not quote:
        raise unprocessable(
            'evidence_required',
            'evidence_quote is required: copy the exact words from the source that support the change',
        )
    activity = _linked_activity(body, user, company)
    systems = [value for value, _ in SOURCE_SYSTEM_CHOICES]
    if activity is not None:
        # The evidence source is the activity's; a different one is refused.
        given = {
            'evidence_source_system': (body.get('evidence_source_system'), activity.source_system),
            'evidence_source_ref': (
                source_ref_field(body, 'evidence_source_ref', activity.source_system, SOURCE_REF_MAX),
                activity.source_ref,
            ),
            # Links are compared in their checked form (host case, a default port).
            'evidence_source_url': (
                url_field(body, 'evidence_source_url', SOURCE_URL_MAX, activity.source_system),
                checked_url(activity.source_url, activity.source_system)[0] or activity.source_url,
            ),
        }
        for key, (value, actual) in given.items():
            if value not in (None, '') and value != actual:
                raise unprocessable('evidence_source_mismatch', f'{key} must match the linked activity')
        if body.get('evidence_occurred_at') not in (None, ''):
            stated = past_datetime(body['evidence_occurred_at'], 'evidence_occurred_at')
            if stated != activity.occurred_at:
                raise unprocessable('evidence_source_mismatch', 'evidence_occurred_at must match the linked activity')
        system, ref, url = activity.source_system, activity.source_ref, activity.source_url
        occurred_at = activity.occurred_at
    else:
        system = body.get('evidence_source_system') or ''
        if system not in [''] + systems:
            raise bad('evidence_source_system must be one of: ' + ', '.join(systems))
        ref = source_ref_field(body, 'evidence_source_ref', system, SOURCE_REF_MAX)
        url = url_field(body, 'evidence_source_url', SOURCE_URL_MAX, system)
        occurred_at = (past_datetime(body['evidence_occurred_at'], 'evidence_occurred_at')
                       if body.get('evidence_occurred_at') not in (None, '') else None)
    _refuse_purged(ref)
    verified = False
    if activity is not None and activity.body and quote:
        if not quote_occurs_in(quote, activity.body):
            raise unprocessable(
                'quote_not_verbatim', 'evidence_quote does not occur verbatim in the referenced activity body',
            )
        verified = True
    return {
        'evidence_quote': quote,
        'evidence_verified': verified,
        'evidence_source_system': system,
        'evidence_source_ref': ref,
        'evidence_source_url': url,
        'evidence_occurred_at': occurred_at,
        'evidence_recorder_is_agent': bool(
            activity is not None and activity.recorded_by is not None
            and policy.is_agent_account(activity.recorded_by)
        ),
        'activity': activity,
    }


def _proposer_kind(body, is_agent):
    kind = body.get('proposer_kind') or ('agent' if is_agent else 'human')
    choice({'proposer_kind': kind}, 'proposer_kind', PROPOSER_KIND_CHOICES)
    if is_agent and kind not in policy.AGENT_PROPOSER_KINDS:
        raise ServiceError(403, 'proposer_kind_not_allowed', 'An agent account proposes as agent or ai')
    return kind


def _confidence(body):
    value = body.get('confidence')
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
        raise bad('confidence must be a number from 0 to 1')
    return float(value)


def _own_automatic(kind, collection, target_id, company_id, patch, changes, user, evidence):
    """The caller's own change that was already applied automatically on this very evidence (a retry), or None.

    ``patch`` is the request, ``changes`` the part of it the record does not have. A
    retry asks for what was applied, plus at most values the record already had.
    """
    rows = ChangeProposal.objects.filter(
        kind=kind, target_collection=collection, target_id=target_id, company_id=company_id,
        proposer=user, status=AUTO_APPLIED_STATUS,
        evidence_quote=evidence['evidence_quote'], evidence_occurred_at=evidence['evidence_occurred_at'],
        evidence_source_system=evidence['evidence_source_system'], evidence_source_ref=evidence['evidence_source_ref'],
    ).order_by('-created_at')
    for row in rows:
        asked = {key: value for key, value in patch.items() if key in row.patch or key in changes}
        if _fingerprint(kind, collection, target_id, company_id, asked) == row.fingerprint:
            return row
    return None


def _said_again(decided, evidence):
    """Whether an applied field update is stated again by a source from after it was applied.

    A deal can go back a stage and then move on again. The record no longer has the
    value (that is refused earlier), so the newer statement is a new change.
    """
    applied_at = decided.auto_applied_at or decided.reviewed_at
    # Only a stored message has a date; one the agent states is a claim.
    occurred_at = evidence['activity'].occurred_at if evidence['activity'] is not None else None
    return (decided.kind == 'field_update' and decided.status in APPLIED_STATUSES
            and applied_at is not None and occurred_at is not None and occurred_at > applied_at)


def _existing_outcome(fingerprint, user, is_agent, evidence):
    """The caller's own open proposal (a replay), or None; raises for a duplicate."""
    open_row = ChangeProposal.objects.filter(fingerprint=fingerprint, status=OPEN_STATUS).first()
    if open_row is not None:
        if open_row.proposer_id == user.pk:
            return open_row
        extra = {} if is_agent else {'existing_proposal_id': str(open_row.pk)}
        raise ServiceError(409, 'duplicate_open', 'The same change is already waiting for review', **extra)
    if not is_agent:
        return None  # a person may raise a decided change again
    decided = (ChangeProposal.objects.filter(fingerprint=fingerprint, status__in=DECIDED_STATUSES)
               .order_by('-updated_at').first())
    if decided is None or _said_again(decided, evidence):
        return None
    if decided.status == 'rejected':
        raise ServiceError(409, 'previously_rejected',
                           'The same change was rejected before and is not raised again by an agent')
    if decided.status == UNDONE_STATUS:
        raise ServiceError(409, 'previously_undone',
                           'The same change was applied before and a person undid it; an agent does not raise it again')
    raise ServiceError(409, 'already_applied', 'The same change was already made')


def _check_cap(user):
    since = timezone.now() - timedelta(hours=24)
    cap = policy.proposal_daily_cap()
    used = (ChangeProposal.objects.filter(proposer=user, created_at__gte=since).count()
            + ProposalRefusal.objects.filter(proposer=user, created_at__gte=since).count())
    if used >= cap:
        raise ServiceError(429, 'daily_cap', f'Daily proposal cap of {cap} reached for this proposer '
                                            '(refused attempts count too)')


def create_proposal(user, body, *, via):
    """Store one proposal, and apply it at once when the rules allow that.

    Returns (proposal, replayed). ``proposal.status`` is ``auto_applied`` when the
    change was made, ``proposed`` when it waits for a person (``wait_code`` and
    ``wait_detail`` say why). Raises ServiceError when it is refused.

    With ``click_because``, a reason in plain English, the caller asks for a person: the
    change waits whatever the rules would allow. Without it the rules decide.
    """
    if not policy.proposals_enabled():
        raise _not_enabled()
    if user is None or not getattr(user, 'is_authenticated', False):
        raise ServiceError(401, 'not_authenticated', 'Authentication required')
    _check_cap(user)
    try:
        proposal, replayed = _create(user, body, via)
    except ServiceError as exc:
        if exc.status in COUNTED_REFUSAL_STATUSES:
            ProposalRefusal.objects.create(proposer=user, code=str(exc.code)[:40])
        raise
    if not replayed and proposal.wait_code != policy.CLICK_REQUESTED:
        from agent_inbox.auto_apply import attempt
        attempt(proposal)
    return proposal, replayed


def _create(user, body, via):
    strict_object(body, PROPOSAL_KEYS, required=('kind', 'patch'))
    expire_due()
    kind = body.get('kind')
    if kind not in policy.APPLICABLE_KINDS:
        raise unprocessable(
            'kind_not_allowed',
            f'kind must be one of: {", ".join(sorted(policy.APPLICABLE_KINDS))} (link and other are not enabled)',
        )
    is_agent = policy.is_agent_account(user)
    proposer_kind = _proposer_kind(body, is_agent)
    collection, target_id, instance, company = _resolve_target(body, kind)
    patch = _clean_patch(kind, collection, body.get('patch'))
    # Evidence comes before any comparison with the record, so a refusal about
    # the evidence never depends on the record's values.
    evidence = _evidence(body, user, proposer_kind, company)
    rationale = text_field(body, 'rationale', RATIONALE_MAX, multiline=True)
    model_name = text_field(body, 'model', MODEL_NAME_MAX)
    prompt_version = text_field(body, 'prompt_version', MODEL_NAME_MAX)
    confidence = _confidence(body)
    batch_key = batch_field(body)
    click_because = text_field(body, 'click_because', policy.CLICK_BECAUSE_MAX)
    wait = ({'wait_code': policy.CLICK_REQUESTED, 'wait_detail': policy.click_detail((click_because.rstrip('.'),))}
            if click_because else {})

    _, serializer_class = _collection(collection)
    asked, current = patch, {}
    if instance is not None:
        current = _plain(serializer_class(instance).data)
        if kind == 'field_update':
            patch = _only_changes(serializer_class, instance, current, patch)
    retried = _own_automatic(kind, collection, target_id, company.pk, asked, patch, user, evidence)
    if retried is not None:
        return retried, True

    current_values, expected_version = {}, ''
    if instance is not None:
        target_state = _state_of(instance, company.pk)
    elif kind == 'new_contact':
        target_state = _duplicate_answer(_contact_keys([company.pk]), company.pk, patch)
    else:
        target_state = ''
    if instance is not None:
        if collection == 'opportunity':
            _check_opportunity(instance, patch)
        current_values = {key: current.get(key) for key in patch}
        expected_version = str(current.get('updated_at') or '')
        if kind == 'field_update':
            if not patch:
                raise unprocessable('no_change', 'The record already has these values')
            _serializer_check(serializer_class(instance, data=patch, partial=True))
        else:
            current_values = {'notes': policy.NOTES_NOT_KEPT if current.get('notes') else ''}
            joined = _join_notes(current.get('notes'), patch['notes'])
            _serializer_check(serializer_class(instance, data={'notes': joined}, partial=True))
    else:
        if kind == 'task':
            _check_task_relations(company.pk, patch)
        _serializer_check(serializer_class(data={'company': str(company.pk), **patch}))

    fingerprint = _fingerprint(kind, collection, target_id, company.pk, patch)
    replayed = _existing_outcome(fingerprint, user, is_agent, evidence)
    if replayed is not None:
        return replayed, True

    try:
        with transaction.atomic():
            _hold_source(evidence['activity'], evidence['evidence_source_ref'])
            proposal = ChangeProposal.objects.create(
                company=company,
                target_collection=collection,
                target_id=target_id,
                kind=kind,
                patch=patch,
                current_values=current_values,
                expected_version=expected_version,
                target_state=target_state,
                click_reasons=list(policy.click_reasons(kind, collection, patch, instance)),
                rationale=rationale,
                proposer=user,
                proposer_username=str(user.username)[:150],
                proposer_kind=proposer_kind,
                proposed_via=via,
                model=model_name,
                prompt_version=prompt_version,
                confidence=confidence,
                fingerprint=fingerprint,
                batch_key=batch_key,
                expires_at=timezone.now() + timedelta(days=policy.proposal_expiry_days()),
                **wait,
                **evidence,
            )
            if kind == 'field_update':
                _supersede_older(proposal)
    except IntegrityError:
        replayed = _existing_outcome(fingerprint, user, is_agent, evidence)
        if replayed is not None:
            return replayed, True
        raise
    return proposal, False


def _not_older(new, old):
    """Whether evidence dated ``new`` may replace evidence dated ``old`` (unknown never replaces known)."""
    if new is None and old is None:
        return True
    if new is None or old is None:
        return False
    return new >= old


def _supersede_older(proposal):
    """The proposer's own open field update for exactly the same fields is replaced, unless its evidence is newer."""
    keys = set(proposal.patch)
    older = in_lock_order(ChangeProposal.objects.filter(
        status=OPEN_STATUS, kind='field_update', target_collection=proposal.target_collection,
        target_id=proposal.target_id, proposer=proposal.proposer,
    ).exclude(pk=proposal.pk))
    for row in older:
        if set(row.patch or {}) == keys and _not_older(proposal.evidence_occurred_at, row.evidence_occurred_at):
            row.status = 'superseded'
            row.superseded_by = proposal
            row.save(update_fields=['status', 'superseded_by', 'updated_at'])


def refresh_snapshots(proposals):
    """Re-compare open proposals with their targets; mark only those whose watched values or state changed.

    Cheap when nothing moved: one query per collection reads each target's
    version and active flag (plus one query for new-contact proposals' duplicate
    check). Only targets whose version moved are re-read, together, and compared
    value by value. A proposal is written only when a watched value or the
    target's state differs, and then with a conditional update, so concurrent
    reads cannot overwrite each other or a decision in progress.
    """
    rows = [p for p in proposals if p.status == OPEN_STATUS]
    by_collection = {}
    for proposal in rows:
        if proposal.kind in policy.UPDATE_KINDS and proposal.target_id:
            by_collection.setdefault(proposal.target_collection, []).append(proposal)
    for collection, group in by_collection.items():
        _refresh_collection(collection, group)
    creates = [p for p in rows if p.kind == 'new_contact']
    if creates:
        states = _duplicate_states(creates)
        for proposal in creates:
            if states[proposal.pk] != stored_state(proposal):
                _mark_changed(proposal, states[proposal.pk])


def _refresh_collection(collection, group):
    """Compare one collection's proposals with their targets in at most two reads, never the serializer.

    Read 1: version, active flag and parent company of every target. Read 2, only
    for targets whose version or state moved: exactly the watched fields. Where a
    watched value or the state changed the proposal is marked changed. Where the
    version moved but nothing watched did, the stored version is advanced so the
    next read is cheap again: one conditional UPDATE per such target, once, that
    leaves seen_version, target_changed_at and updated_at as they are.
    """
    model, serializer_class = _collection(collection)
    names = {field.name for field in model._meta.concrete_fields}
    has_company = 'company' in names and collection != 'company'
    columns = ['pk', 'updated_at'] + (['is_active'] if 'is_active' in names else []) + (
        ['company_id'] if has_company else [])
    found = {row['pk']: row for row in model.objects.filter(
        pk__in={_uuid_or_none(p.target_id) for p in group}).values(*columns)}
    moved = []
    for proposal in group:
        row = found.get(_uuid_or_none(proposal.target_id))
        if row is None:
            if stored_state(proposal) != 'missing':
                _mark_changed(proposal, 'missing')
            continue
        state = _state_from(row.get('is_active', True), row.get('company_id'), proposal.company_id)
        version = row['updated_at'].isoformat()
        if state != stored_state(proposal) or not _same_version(version, proposal.expected_version):
            moved.append((proposal, state, version))
    if not moved:
        return
    fields = sorted({key for proposal, _, _ in moved for key in watched_fields(proposal)} & names)
    current_rows = {}
    if fields:
        current_rows = {row['pk']: row for row in model.objects.filter(
            pk__in={_uuid_or_none(p.target_id) for p, _, _ in moved}).values('pk', *fields)}
    unchanged = {}
    for proposal, state, version in moved:
        current = current_rows.get(_uuid_or_none(proposal.target_id), {})
        if state != stored_state(proposal) or _values_differ(serializer_class, proposal, current):
            values = {**(proposal.current_values or {}),
                      **{key: current.get(key) for key in watched_fields(proposal)}}
            _mark_changed(proposal, state, values=values, version=version)
        else:
            unchanged.setdefault((proposal.target_id, proposal.expected_version, version), []).append(proposal)
    for (target_id, old_version, new_version), same in unchanged.items():
        ChangeProposal.objects.filter(
            pk__in=[p.pk for p in same], status=OPEN_STATUS, expected_version=old_version,
        ).update(expected_version=new_version)
        for proposal in same:
            proposal.expected_version = new_version


def _mark_changed(proposal, state, values=None, version=None):
    """Store what changed, unless another read or a decision got there first."""
    now = timezone.now()
    fields = {'target_state': state, 'target_changed_at': now, 'updated_at': now}
    if values is not None:
        fields.update(current_values=values, expected_version=version)
    updated = ChangeProposal.objects.filter(
        pk=proposal.pk, status=OPEN_STATUS, expected_version=proposal.expected_version,
        target_state=proposal.target_state,
    ).update(**fields)
    if updated:
        for name, value in fields.items():
            setattr(proposal, name, value)


def _uuid_or_none(value):
    from uuid import UUID
    try:
        return UUID(str(value))
    except ValueError:
        return None


def conflicts_for(proposals):
    """For each open field update: the other open field updates of the same record that share a field."""
    rows = [p for p in proposals if p.status == OPEN_STATUS and p.kind == 'field_update' and p.target_id]
    if not rows:
        return {}
    targets = {(p.target_collection, p.target_id) for p in rows}
    candidates = ChangeProposal.objects.filter(
        status=OPEN_STATUS, kind='field_update', target_id__in={t[1] for t in targets},
    ).only('id', 'target_collection', 'target_id', 'patch', 'proposer_id', 'proposer_username',
           'evidence_occurred_at', 'created_at')
    result = {}
    for p in rows:
        keys = set(p.patch or {})
        result[p.pk] = [
            other for other in candidates
            if other.pk != p.pk and (other.target_collection, other.target_id) == (p.target_collection, p.target_id)
            and keys & set(other.patch or {})
        ]
    return result


# ------------------------------------------------------------------ decisions


class _Refusal(Exception):
    """An apply that was refused; the proposal's own state change is kept."""

    def __init__(self, error):
        super().__init__(error.detail)
        self.error = error


def _require_person(request, proposal=None, *, needs_switch=True):
    if needs_switch and not policy.proposals_enabled():
        raise _not_enabled()
    refusal = policy.review_refusal(request, proposal)
    if refusal:
        if refusal == policy.NOT_CONFIGURED_DETAIL:
            code = 'review_not_configured'
        elif refusal == policy.NOT_LISTED_DETAIL:
            code = 'not_a_reviewer'
        elif proposal is not None and policy.review_refusal(request) is None:
            code = 'reviewer_is_party'
        else:
            code = 'human_review_required'
        raise ServiceError(403, code, policy.refusal_text(request, refusal))


def _locked(proposal_id):
    proposal = ChangeProposal.objects.select_for_update().filter(pk=proposal_id).first()
    if proposal is None:
        raise ServiceError(404, 'not_found', 'Proposal not found')
    return proposal


def _as_caller(request, call):
    """Run a crm_app.mcp write tool with ``request.user`` as the authenticated caller.

    That is the reviewer for an accept or an undo, and the agent itself for an
    automatic change.
    """
    from mcp_server.djangomcp import django_request_ctx

    token = django_request_ctx.set(request)
    try:
        return call()
    finally:
        django_request_ctx.reset(token)


def _tool_outcome(text):
    """('ok', data) | ('invalid', errors) | ('changed', msg) | ('error', msg) from a write tool's reply."""
    if text.startswith('Validation errors:'):
        try:
            return 'invalid', json.loads(text[len('Validation errors:'):])
        except ValueError:
            return 'invalid', text
    if text.startswith('Error:'):
        return 'error', text[len('Error:'):].strip()
    try:
        data = json.loads(text)
    except ValueError:
        return 'error', text
    if not isinstance(data, dict):
        return 'error', text
    error = data.get('error')
    if data.get('updated') is True or (data.get('id') and not error and data.get('created', True) is not False):
        return 'ok', data
    error = str(error or 'the write tool refused the change')
    if 'Stale expected_version' in error or 'Expected values no longer match' in error:
        return 'changed', error
    return 'error', error


def _final_patch(proposal, body, with_edits):
    applied = dict(proposal.patch)
    if not with_edits:
        return applied
    edits = body.get('edits') or {}
    drop = body.get('drop_fields') or []
    if not isinstance(edits, dict) or not isinstance(drop, list) or not all(isinstance(k, str) for k in drop):
        raise bad('edits must be an object and drop_fields a list of field names')
    if not edits and not drop:
        raise bad('accept-with-edits needs edits or drop_fields')
    outside = sorted((set(edits) | set(drop)) - set(proposal.patch))
    if outside:
        raise unprocessable('edit_not_allowed', 'Edits may change or drop only fields in the proposal: '
                            + ', '.join(outside))
    for key in drop:
        applied.pop(key, None)
    for key, value in edits.items():
        applied[key] = _clean_value(key, value)
    if 'stage' not in applied and 'actual_close_date' not in edits and proposal.patch.get(
            'stage') and applied.get('actual_close_date', '') is None:
        del applied['actual_close_date']  # it was cleared only because of the stage
    required = policy.PROPOSAL_REQUIRED_FIELDS.get(proposal.kind, frozenset())
    if not applied or any(not applied.get(key) for key in required):
        raise bad('Nothing applicable is left after the edits')
    if proposal.kind == 'note' and not applied.get('notes'):
        raise bad('The note text cannot be empty')
    return applied


def _mark_decided(proposal, request, note):
    proposal.reviewer = request.user
    proposal.reviewer_username = str(request.user.username)[:150]
    proposal.reviewed_at = timezone.now()
    proposal.decision_note = note


def _tag_audit(model_name, record_id, before_ids, proposal, extra=None):
    from crm_app.models import AuditLog

    rows = list(AuditLog.objects.filter(model_name=model_name, record_id=str(record_id))
                .exclude(pk__in=before_ids))
    if len(rows) != 1:
        raise RuntimeError(f'expected one audit row for the applied proposal, found {len(rows)}')
    row = rows[0]
    row.additional_data = {
        **(row.additional_data or {}),
        'via': 'change_proposal',
        'change_proposal_id': str(proposal.pk),
        'change_proposal_kind': proposal.kind,
        'change_proposal_proposer': proposal.proposer_username,
        'applied_via': 'change_proposal',
        **(extra or {}),
    }
    row.save(update_fields=['additional_data'])
    return row


def _record_changed(proposal, serializer_class, current, state='present'):
    proposal.current_values = {**(proposal.current_values or {}),
                               **{key: current.get(key) for key in watched_fields(proposal)}}
    proposal.expected_version = str(current.get('updated_at') or '')
    proposal.target_state = state
    proposal.target_changed_at = timezone.now()
    proposal.last_apply_error = RECORD_CHANGED_DETAIL[:APPLY_ERROR_MAX]
    if proposal.kind == 'field_update' and all(
        _same(serializer_class, key, current.get(key), value) for key, value in proposal.patch.items()
    ):
        proposal.status = 'superseded'
        proposal.last_apply_error = 'The record already has the proposed values.'
    proposal.save()
    reason = target_state_reason(proposal)
    return ServiceError(409, 'record_changed', f'{RECORD_CHANGED_DETAIL} {reason}'.strip(),
                        target_state=stored_state(proposal), target_state_reason=reason,
                        proposal=_plain(snapshot(proposal)))


def _not_acceptable(proposal, reason=None):
    """A state in which the suggestion can never be accepted, even by a reviewer who has seen it.

    Only last_apply_error is stored; the watched state stays what the reviewer saw.
    """
    reason = reason or target_state_reason(proposal)
    proposal.last_apply_error = reason[:APPLY_ERROR_MAX]
    proposal.save(update_fields=['last_apply_error', 'updated_at'])
    return ServiceError(409, 'not_acceptable', reason, target_state=stored_state(proposal),
                        target_state_reason=target_state_reason(proposal), proposal=_plain(snapshot(proposal)))


def _needs_acknowledgement(proposal):
    """The accept is allowed only with the reviewer's explicit acknowledgement; nothing is stored."""
    reason = target_state_reason(proposal)
    flag = ACKNOWLEDGE_STATES[stored_state(proposal)]
    return ServiceError(409, 'needs_acknowledgement', f'{reason} To apply it, accept again with {flag}: true.',
                        acknowledge=flag, target_state=stored_state(proposal), target_state_reason=reason,
                        proposal=_plain(snapshot(proposal)))


def _check_click_reasons(proposal, instance):
    """Refuse when the reasons a person must decide are not the ones the reviewer was shown."""
    reasons = list(policy.click_reasons(proposal.kind, proposal.target_collection, proposal.patch, instance))
    if reasons == (proposal.click_reasons or []):
        return
    proposal.click_reasons = reasons
    if reasons:
        proposal.wait_code, proposal.wait_detail = 'needs_click', policy.click_detail(reasons)[:WAIT_DETAIL_MAX]
        detail = f'Why this change needs a person is not what you were shown. {proposal.wait_detail}'
    else:
        proposal.wait_code = proposal.wait_detail = ''
        detail = 'The reason this change needed a person no longer holds.'
    proposal.save()
    raise _Refusal(ServiceError(409, 'click_reasons_changed',
                                f'{detail} Nothing was applied; look at it again and decide.',
                                proposal=_plain(snapshot(proposal))))


def _keep_error(proposal, error):
    proposal.last_apply_error = str(error.detail)[:APPLY_ERROR_MAX]
    proposal.save()
    return _Refusal(error)


NEW_CONTACT_INACTIVE_NOTE = (
    'Contact created inactive: activate it on the contact page once you have checked it. '
    'Until then it receives no email.'
)


def _new_contact_data(company_id, applied):
    """A contact created from a proposal is inactive, receives no email and is not primary.

    The CRM's default-recipient choices pick active contacts only (the suspended
    prospect sequences' last fallback is the one exception), so nothing is sent to
    it until a person has checked it and activated it.
    """
    from crm_app.serializers import ContactSerializer

    flags = {name: False for name, field in ContactSerializer().fields.items()
             if name.startswith('receives_') and not field.read_only}
    return {'company': str(company_id), **applied, **flags, 'is_primary': False, 'is_active': False}


def _deal_authorization(proposal, applied):
    """The write path's authorization for a deal's money or its closing: this exact patch, by this click."""
    return json.dumps({
        'kind': 'explicit_user_commercial', 'source_thread_id': f'change-proposal:{proposal.pk}',
        'record_id': str(proposal.target_id), 'authorized_changes': applied,
    })


def _apply(request, proposal, applied, acknowledged=frozenset(), *, automatic=None):
    """Apply ``applied`` to the target as ``request.user``. Returns (record id, audit row, reply) or raises _Refusal.

    ``automatic`` is None for a reviewer's accept. For a change applied without a
    person it is the extra audit data; the write path then gets no authorization
    for a deal's money or closing, so it refuses those whatever the caller decided.
    """
    from crm_app.mcp import create_record, update_record
    from crm_app.models import AuditLog, Contact

    model, serializer_class = _collection(proposal.target_collection)
    if proposal.kind in policy.UPDATE_KINDS:
        instance = model.objects.select_for_update().filter(pk=proposal.target_id).first()
        if instance is None:
            proposal.status = 'failed'
            proposal.target_state = 'missing'
            proposal.last_apply_error = 'The target record no longer exists.'
            proposal.save()
            raise _Refusal(ServiceError(409, 'target_missing', proposal.last_apply_error, target_state='missing',
                                        target_state_reason=target_state_reason(proposal)))
        current = _plain(serializer_class(instance).data)
        # Under the row lock: the values the reviewer saw must still be the record's.
        # An edit to a field the proposal does not watch does not block the accept.
        state = _state_of(instance, proposal.company_id)
        if state != stored_state(proposal) or _values_differ(serializer_class, proposal, current):
            raise _Refusal(_record_changed(proposal, serializer_class, current, state))
        if state in NEVER_ACCEPTABLE_STATES:
            raise _Refusal(_not_acceptable(proposal))
        if state in ACKNOWLEDGE_STATES and ACKNOWLEDGE_STATES[state] not in acknowledged:
            raise _Refusal(_needs_acknowledgement(proposal))
        if automatic is None:
            _check_click_reasons(proposal, instance)
        if proposal.target_collection == 'opportunity':
            try:
                _check_opportunity(instance, applied)
            except ServiceError as error:
                raise _keep_error(proposal, error) from None
        if proposal.kind == 'note':
            data = {'notes': _join_notes(current.get('notes'), applied['notes'])}
        else:
            data = applied
        # The write is guarded by the locked row's own version and values.
        expected = {key: current.get(key) for key in data}
        record_id = proposal.target_id
        before = set(AuditLog.objects.filter(model_name=model.__name__, record_id=record_id)
                     .values_list('pk', flat=True))
        reply = _as_caller(request, lambda: update_record(
            proposal.target_collection, record_id, json.dumps(data),
            expected_version=str(current.get('updated_at') or ''), expected_values=json.dumps(expected),
            **({'authorization_context': _deal_authorization(proposal, applied)}
               if proposal.target_collection == 'opportunity' and automatic is None else {}),
        ))
    else:
        if proposal.kind == 'task':
            try:
                _check_task_relations(proposal.company_id, applied)
            except ServiceError as error:
                raise _keep_error(proposal, error) from None
        before = set()
        if proposal.kind == 'new_contact':
            # One new-contact accept per company at a time: the duplicate check runs
            # under the company's row lock, so two accepts cannot both pass it.
            from crm_app.models import Company
            Company.objects.select_for_update().filter(pk=proposal.company_id).first()
            existing = _contact_keys([proposal.company_id])
            # The duplicate check must give the answer the reviewer saw...
            state = _duplicate_answer(existing, proposal.company_id, proposal.patch)
            if state != stored_state(proposal):
                proposal.target_state = state
                proposal.target_changed_at = timezone.now()
                proposal.last_apply_error = RECORD_CHANGED_DETAIL[:APPLY_ERROR_MAX]
                proposal.save()
                reason = target_state_reason(proposal)
                raise _Refusal(ServiceError(409, 'record_changed', f'{RECORD_CHANGED_DETAIL} {reason}'.strip(),
                                            target_state=state, target_state_reason=reason,
                                            proposal=_plain(snapshot(proposal))))
            # ...and the contact as it will be created (after any edits) must not exist yet.
            # The watched state stays what the reviewer saw: only the edits collided.
            if state == 'duplicate' and _duplicate_answer(existing, proposal.company_id, applied) == 'duplicate':
                raise _Refusal(_not_acceptable(proposal))
            if _duplicate_answer(existing, proposal.company_id, applied) == 'duplicate':
                raise _Refusal(_not_acceptable(
                    proposal, 'The edited contact already exists at the company: change the email or name.'))
            data = _new_contact_data(proposal.company_id, applied)
        else:
            data = {'company': str(proposal.company_id), **applied}
        reply = _as_caller(request, lambda: create_record(proposal.target_collection, json.dumps(data)))
        record_id = None

    outcome, detail = _tool_outcome(reply)
    if outcome == 'changed':
        instance = model.objects.get(pk=proposal.target_id)
        raise _Refusal(_record_changed(proposal, serializer_class, _plain(serializer_class(instance).data)))
    if outcome == 'invalid':
        raise _keep_error(proposal, unprocessable(
            'invalid_value', 'The record refused the values; edit or reject the proposal', errors=_plain(detail),
        ))
    if outcome == 'error':
        proposal.status = 'failed'
        proposal.last_apply_error = str(detail)[:APPLY_ERROR_MAX]
        proposal.save()
        raise _Refusal(unprocessable('apply_refused', proposal.last_apply_error))
    record_id = record_id or str(detail['id'])
    if proposal.kind == 'new_contact':
        # Model fields the serializer does not expose follow the same rule.
        flags = {field.name: False for field in Contact._meta.concrete_fields if field.name.startswith('receives_')}
        Contact.objects.filter(pk=record_id).update(**flags, is_primary=False, is_active=False)
    audit = _tag_audit(model.__name__, record_id, before, proposal, automatic)
    return record_id, audit, detail


def accept(request, proposal_id, body, *, with_edits=False):
    """Accept a proposal (optionally with edits) and apply it. Returns (proposal, tool_reply)."""
    _require_person(request)
    allowed = {'note', 'seen_version', *ACKNOWLEDGE_STATES.values()}
    if with_edits:
        allowed |= {'edits', 'drop_fields'}
    strict_object(body, allowed, required=('seen_version',))
    note = text_field(body, 'note', DECISION_NOTE_MAX, multiline=True)
    acknowledged = set()
    for flag in ACKNOWLEDGE_STATES.values():
        value = body.get(flag, False)
        if not isinstance(value, bool):
            raise bad(f'{flag} must be true or false')
        if value:
            acknowledged.add(flag)
    refused = None
    with transaction.atomic():
        proposal = _locked(proposal_id)
        if proposal.status != OPEN_STATUS:
            raise ServiceError(409, 'not_open', f'Proposal is {proposal.status}', status=proposal.status)
        _require_person(request, proposal)
        _check_seen(proposal, body)
        try:
            if _store_expired_if_due(proposal):
                raise _Refusal(_expired_error())
            if rests_on_purged(proposal):
                raise ServiceError(409, 'source_redacted',
                                   'The source message was deleted and its text is still being removed here. '
                                   'Nothing was applied; this suggestion will be closed.')
            applied = _final_patch(proposal, body, with_edits)
            # The allowlist is checked again: it may have narrowed since the proposal was made.
            _check_fields(proposal.kind, proposal.target_collection, applied)
            record_id, audit, reply = _apply(request, proposal, applied, frozenset(acknowledged))
        except _Refusal as refusal:
            # The proposal's own bookkeeping (expired, failed, refreshed values) is
            # committed; the target record was not written.
            refused = refusal.error
        else:
            proposal.status = 'edited' if applied != proposal.patch else 'accepted'
            proposal.applied_patch = applied
            proposal.applied_record_id = str(record_id)
            proposal.applied_audit_id = audit.pk
            proposal.last_apply_error = ''
            _mark_decided(proposal, request, note)
            _history(proposal, proposal.status, request, note)
            proposal.save()
    if refused is not None:
        raise refused
    return proposal, reply


def reject(request, proposal_id, body):
    _require_person(request)
    strict_object(body, {'reason', 'seen_version'}, required=('reason', 'seen_version'))
    reason = text_field(body, 'reason', DECISION_NOTE_MAX, required=True, multiline=True)
    with transaction.atomic():
        proposal = _locked(proposal_id)
        if proposal.status != OPEN_STATUS:
            raise ServiceError(409, 'not_open', f'Proposal is {proposal.status}', status=proposal.status)
        _require_person(request, proposal)
        _check_seen(proposal, body)
        # Like accept: a proposal past its expiry is stored as expired, not rejected.
        expired = _store_expired_if_due(proposal)
        if not expired:
            proposal.status = 'rejected'
            _mark_decided(proposal, request, reason)
            _history(proposal, 'rejected', request, reason)
            proposal.save()
    if expired:
        raise _expired_error()
    return proposal


def _duplicate_open():
    return ServiceError(409, 'duplicate_open', 'The same change is already waiting for review')


def reopen(request, proposal_id, body):
    """A person reopens a rejected proposal, with a note."""
    _require_person(request)
    strict_object(body, {'note', 'seen_version'}, required=('note', 'seen_version'))
    note = text_field(body, 'note', DECISION_NOTE_MAX, required=True, multiline=True)
    expired = False
    with transaction.atomic():
        # Together with its open twins, so that they are locked in the usual order.
        same = ChangeProposal.objects.filter(pk=proposal_id).values('fingerprint')
        list(in_lock_order(ChangeProposal.objects.filter(
            Q(pk=proposal_id) | Q(fingerprint__in=same, status=OPEN_STATUS))))
        proposal = _locked(proposal_id)
        if proposal.status == OPEN_STATUS and _is_due(proposal):
            # Reads show it as expired: store that and refuse, as accept and reject do.
            _require_person(request, proposal)
            expired = _store_expired_if_due(proposal)
        else:
            if proposal.status != 'rejected':
                raise ServiceError(409, 'not_rejected', f'Only a rejected proposal can be reopened; this one is '
                                                        f'{proposal.status}', status=proposal.status)
            _require_person(request, proposal)
            _check_seen(proposal, body)
            if not proposal.patch:
                raise ServiceError(409, 'source_redacted', 'The source message was deleted, so there is nothing '
                                                           'left to decide')
            # An open twin past its expiry no longer counts as waiting for review.
            # Read again: the same change may have been raised while this waited for the lock.
            twins = list(ChangeProposal.objects.filter(
                fingerprint=proposal.fingerprint, status=OPEN_STATUS).exclude(pk=proposal.pk))
            if [twin for twin in twins if not _store_expired_if_due(twin)]:
                raise _duplicate_open()
            _history(proposal, 'reopened', request, note)
            proposal.status = OPEN_STATUS
            proposal.reviewer = None
            proposal.reviewer_username = ''
            proposal.reviewed_at = None
            proposal.decision_note = ''
            proposal.expires_at = timezone.now() + timedelta(days=policy.proposal_expiry_days())
            try:
                with transaction.atomic():
                    proposal.save()
            except IntegrityError:
                # Raised again since that read: only one of the same change can be open.
                if not ChangeProposal.objects.filter(
                        fingerprint=proposal.fingerprint, status=OPEN_STATUS).exclude(pk=proposal.pk).exists():
                    raise
                raise _duplicate_open() from None
    if expired:
        raise _expired_error()
    return proposal


def bulk_reject(request, body):
    """Reject open proposals, each named with the seen_version the reviewer saw."""
    _require_person(request)
    strict_object(body, {'items', 'reason'}, required=('items', 'reason'))
    reason = text_field(body, 'reason', DECISION_NOTE_MAX, required=True, multiline=True)
    items = body.get('items')
    if not isinstance(items, list) or not 1 <= len(items) <= BULK_REJECT_MAX:
        raise bad(f'items must be a list of 1-{BULK_REJECT_MAX} {{id, seen_version}} objects')
    wanted = {}
    for item in items:
        if not isinstance(item, dict) or set(item) != {'id', 'seen_version'}:
            raise bad('each item must be {id, seen_version}')
        wanted[str(uuid_value(item['id'], 'items[].id'))] = item['seen_version']
    rejected, skipped = [], []
    with transaction.atomic():
        rows = {str(row.pk): row for row in in_lock_order(ChangeProposal.objects.filter(pk__in=list(wanted)))}
        for proposal_id, seen in wanted.items():
            proposal = rows.get(proposal_id)
            if proposal is None:
                continue
            if proposal.status != OPEN_STATUS:
                skipped.append({'id': proposal_id, 'status': proposal.status, 'code': 'not_open'})
                continue
            if policy.review_refusal(request, proposal):
                skipped.append({'id': proposal_id, 'status': proposal.status, 'code': 'reviewer_is_party'})
                continue
            if seen != seen_version(proposal):
                skipped.append({'id': proposal_id, 'status': proposal.status, 'code': 'stale_view',
                                'seen_version': seen_version(proposal)})
                continue
            if _store_expired_if_due(proposal):
                skipped.append({'id': proposal_id, 'status': 'expired', 'code': 'expired'})
                continue
            proposal.status = 'rejected'
            _mark_decided(proposal, request, reason)
            _history(proposal, 'rejected', request, reason)
            proposal.save()
            rejected.append(proposal_id)
    not_found = sorted(proposal_id for proposal_id in wanted if proposal_id not in rows)
    return {'rejected': rejected, 'skipped': skipped, 'not_found': not_found}

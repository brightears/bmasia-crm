"""Applying a safe change without a person, and undoing it.

``attempt`` runs once, right after ``proposals.create_proposal`` has stored a
proposal. It applies the change when all of this holds, checked under the locks of
the agent, the proposal and the record:

- the change is in the automatic class (``policy.classify``, with the record as it is now);
- AGENT_AUTO_APPLY_ENABLED is on and the proposer is an active agent by name
  (``policy.may_apply_automatically``; never decided by role);
- it rests on a message the server itself read and stored: the quote was found in a
  linked activity that ``policy.evidence_problem`` has nothing against. The date is that
  message's own, never the agent's claim;
- a name, email, phone, title, department or link stands whole in that quote
  (``policy.QUOTED_FIELDS``, which also says what is not checked this way), in an
  inbound message, and is not one of our own details;
- the record is there, active, with the company it was proposed for, and has the
  values the proposal was compared with;
- nobody changed the same fields after the source said it, except an earlier
  automatic change that rests on an older source, and the record's history says
  where the values that would be replaced came from;
- no person has rejected or undone the same value on that record, or the same
  contact or task at that company;
- no other open proposal wants a different value for the same thing;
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
import re
import unicodedata
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac

from agent_inbox import policy, redaction
from agent_inbox.models import (
    APPLIED_STATUSES, AUTO_APPLIED_STATUS, DECISION_NOTE_MAX, OPEN_STATUS, UNDONE_STATUS, WAIT_DETAIL_MAX,
    ChangeProposal,
)
from agent_inbox.proposals import (
    _apply, _as_caller, _check_seen, _collection, _duplicate_answer, _fingerprint_value, _history, _join_notes,
    _keys_by_company, _locked, _plain, _Refusal, _require_person, _same, _state_of, _tag_audit, _tool_outcome,
    conflicts_for, snapshot,
    target_state_reason,
)
from agent_inbox.validation import ServiceError, normalise_for_quote, payload_sha256, strict_object, text_field

logger = logging.getLogger(__name__)

# An audited write stores its AuditLog row in the same transaction as the record,
# a moment after the record's updated_at.
AUDIT_LAG = timedelta(seconds=30)
# Making a record can take more than one save.
CREATE_LAG = timedelta(seconds=1)

SWITCHED_OFF = 'switched_off'
NEEDS_CLICK = 'needs_click'
ALREADY_APPLIED = 'already_applied'

_FIXED_DETAIL = {
    SWITCHED_OFF: 'Automatic changes are switched off, so a person decides.',
    'not_an_agent': 'This account is not on the list of agents whose changes are applied automatically.',
    'untrusted_evidence': 'It does not rest on a message the CRM read from its source itself.',
    'source_redacted': 'The source message was deleted and its text is still being removed here.',
    'recorder_has_token': 'The account that stored the message has an API token, so it does not count as the '
                          "CRM's own mail reader. Remove the token.",
    'not_inbound': 'The message was not sent to us, and a new contact detail has to come from the client.',
    'own_value': 'This is one of our own details, not the client\'s.',
    'own_details_unknown': 'It cannot be told whether this detail is ours: our own domains or phone numbers are '
                           "not set up here, or it is a LinkedIn page that is not a person's.",
    'not_in_quote': 'The quote does not say the new value word for word.',
    'unexplained_value': 'The history of the record does not show where the current value came from.',
    'refused_before': 'A person rejected or undid the same thing before.',
    'conflict': 'Another open suggestion changes the same thing.',
    ALREADY_APPLIED: 'The same change was made a moment ago.',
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


def _writes_since(model, record_id, since=None):
    from crm_app.models import AuditLog

    rows = AuditLog.objects.filter(
        model_name=model.__name__, record_id=str(record_id), action__in=('CREATE', 'UPDATE', 'DELETE'))
    return rows if since is None else rows.filter(timestamp__gte=since)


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


def _recorded_value(row, model, field):
    """(known, value) of ``field`` after this audit row."""
    changes = row.changes if isinstance(row.changes, dict) else {}
    entry = changes.get(field)
    if isinstance(entry, dict):
        for key in ('new', 'after'):
            if key in entry:
                return True, entry[key]
    if row.action == 'CREATE' and changes and field not in changes:
        # The record was added without it, so it had the field's default.
        return True, _plain(model._meta.get_field(field).get_default())
    return False, None


def _as_created(instance, row):
    """Whether the record is still as this CREATE row left it.

    The website records that it made a record, but not with which values. They are
    the ones it has now if it was never saved again.
    """
    return (abs(row.timestamp - instance.created_at) <= AUDIT_LAG
            and abs(instance.updated_at - instance.created_at) <= CREATE_LAG)


def _check_explained(model, serializer_class, instance, current, fields):
    """Raise _Wait when the history does not say where one of the values to be replaced came from.

    A bulk write or an import can change a value without a history row and without
    moving updated_at. So the latest row that may concern the field has to name the
    value the record has now. An empty value needs no explanation: filling it loses nothing.
    """
    rows = list(_writes_since(model, instance.pk).order_by('-timestamp'))
    for field in fields:
        if current.get(field) in (None, ''):
            continue
        row = next((row for row in rows if row.action == 'CREATE' or _may_touch(row.changes, {field})), None)
        if row is not None and row.action == 'CREATE' and not row.changes and _as_created(instance, row):
            continue
        known, value = _recorded_value(row, model, field) if row is not None else (False, None)
        if not known or not _same(serializer_class, field, current.get(field), value):
            raise _Wait('unexplained_value')


# ------------------------------------------------------------------ what a person has said no to


def _content(value):
    """Text compared by its letters and digits only."""
    return re.sub(r'[\W_]+', ' ', unicodedata.normalize('NFKC', str(value or ''))).strip().casefold()


def _comparable(key, value):
    if key in ('phone', 'mobile'):
        return re.sub(r'\D', '', str(value or ''))
    if key in ('notes', 'name', 'title', 'description'):
        return _content(value)
    value = _fingerprint_value(key, value)
    return value.casefold() if isinstance(value, str) else value or ''


def refused_part(row):
    """The fields and values of an earlier proposal that a person said no to."""
    patch = row.patch or {}
    if row.status in ('rejected', UNDONE_STATUS):
        return patch
    if row.status == 'edited':
        applied = row.applied_patch or {}
        return {key: value for key, value in patch.items() if key not in applied or applied[key] != value}
    if row.status in APPLIED_STATUSES:
        return {}
    # Reopened after a rejection and never accepted: the rejection is the last word.
    return patch if any(entry.get('action') == 'rejected' for entry in row.history or []) else {}


# What makes a new contact or task the same one again.
_SAME_RECORD = {'new_contact': frozenset({'name', 'email', 'phone'}), 'task': frozenset({'title', 'description'})}


def _mark(field, value):
    """A keyed hash of one value; '' for an empty one."""
    return value and salted_hmac('agent_inbox.refused_marks', f'{field}\n{value}', algorithm='sha256').hexdigest()


def _details(patch):
    """The fields and values as compared. A number is the same number as phone or as mobile."""
    pairs = (('phone' if key == 'mobile' else key, _comparable(key, value)) for key, value in patch.items())
    return {(field, _mark(field, value)) for field, value in pairs}


def refused_marks(proposal):
    """What a purge keeps of the values a person refused, or None: enough to know them again, not to read them."""
    marks = _details(refused_part(proposal))
    return {'key': _mark('key', 'check'), 'marks': sorted(map(list, marks))} if marks else None


def _refused_details(row, wanted):
    kept = row.refused_marks
    if not kept:
        return _details(refused_part(row))
    marks = {(field, mark) for field, mark in kept['marks']}
    if kept['key'] == _mark('key', 'check'):
        return marks
    # SECRET_KEY was changed since, so the values cannot be compared: any value for these fields counts.
    fields = {field for field, _ in marks}
    return {(field, mark) for field, mark in wanted if field in fields}


def _same_again(kind, wanted, refused, refused_kind):
    shared = wanted & refused
    if kind in policy.UPDATE_KINDS:
        return bool(shared)
    # A new contact is also held against an email or a number that was refused on a record of the company.
    fields = _SAME_RECORD[kind] if refused_kind == kind else ('email', 'phone')
    return any(field in fields and mark for field, mark in shared)


def _check_not_refused_before(proposal):
    kinds = ('new_contact', 'field_update') if proposal.kind == 'new_contact' else (proposal.kind,)
    earlier = ChangeProposal.objects.filter(kind__in=kinds, company_id=proposal.company_id)
    if proposal.kind in policy.UPDATE_KINDS:
        earlier = ChangeProposal.objects.filter(
            kind=proposal.kind, target_collection=proposal.target_collection, target_id=proposal.target_id)
    rows = earlier.exclude(pk=proposal.pk).only(
        'kind', 'status', 'patch', 'applied_patch', 'history', 'refused_marks')
    wanted = _details(proposal.patch)
    if any(_same_again(proposal.kind, wanted, _refused_details(row, wanted), row.kind) for row in rows):
        raise _Wait('refused_before')


# ------------------------------------------------------------------ whether the quote says the value

# A run of digits with whatever may join the parts of one number. Two numbers without
# anything else between them read as one, which matches neither: unclear, so it waits.
_NUMBER = re.compile(r'(?:\(\+|\+)?[0-9(](?:[0-9\s()./,\-\u00ad\u2010-\u2015]*[0-9])?')
_EXTENSION = re.compile(r'\s*(?:ext|extension|x|#)[.:]?\s*[0-9]', re.IGNORECASE)
_PHONE_VALUE = re.compile(r'\+?[0-9][0-9\s().\-]*')
_PHONE_DIGITS_MIN = 6
# An address or a link with the punctuation of the sentence around it.
_TOKEN = re.compile(r'[^\s<>"]+')
_OPENING, _CLOSING = "([{'", ".,;:!?)]}'"
# These join two words into one longer one ("Ann-Marie", "pat@example.com").
_JOINERS = frozenset("-~'@./_&+\u2010\u2011\u2019")


def _in_word(char):
    """Letters and digits, and the marks and invisible joiners that belong to the letter before them."""
    return char.isalnum() or unicodedata.category(char)[0] == 'M' or unicodedata.category(char) == 'Cf'


def _continues(rest):
    """Whether the word goes on; ``rest`` is the text from its edge outwards."""
    return bool(rest) and (_in_word(rest[0]) or (rest[0] in _JOINERS and len(rest) > 1 and _in_word(rest[1])))


def _text_spans(value, text):
    if not any(char.isalnum() for char in value):
        return
    # "IT" is a department and "it" is not.
    flags = 0 if len(value) <= 3 else re.IGNORECASE
    for found in re.finditer(re.escape(value), text, flags):
        if not _continues(text[max(found.start() - 2, 0):found.start()][::-1]) and not _continues(
                text[found.end():found.end() + 2]):
            yield found.span()


def _phone_spans(value, text):
    digits = re.sub(r'[^0-9]', '', value)
    if not _PHONE_VALUE.fullmatch(value) or len(digits) < _PHONE_DIGITS_MIN:
        return
    for found in _NUMBER.finditer(text):
        start, end = found.span()
        same = (re.sub(r'[^0-9]', '', found[0]) == digits and ('+' in found[0]) == value.startswith('+'))
        if same and not _continues(text[max(start - 2, 0):start][::-1]) and not _continues(
                text[end:end + 2]) and not _EXTENSION.match(text, end):
            yield start, end


def _token_spans(value, text, *, email):
    def plain(token):
        if email:
            return token.lower().rpartition(':')[2]  # "mailto:" or "E:"
        # Text often leaves out https://. Another scheme is another address.
        scheme, sep, rest = token.rstrip('/').partition('://')
        if not sep:
            scheme, rest = 'https', scheme
        # Case has no meaning in the host, but it has in the path.
        host = re.split(r'[/?#]', rest, maxsplit=1)[0]
        return f'{scheme.lower()}://{host.lower()}{rest[len(host):]}'
    if not value.isascii():
        return
    for found in _TOKEN.finditer(text):
        token = found[0].lstrip(_OPENING)
        start = found.end() - len(token)
        token = token.rstrip(_CLOSING)
        if token and plain(token) == plain(value):
            yield start, start + len(token)


def _says(field, value, quote, body):
    """Whether the quote says this value, whole.

    The value is looked for in the message, at the place that was quoted: a quote
    that ends in the middle of a longer number, address or word does not say it.
    """
    value, quote, body = (normalise_for_quote(text) for text in (str(value), quote, body))
    if not value or not quote:
        return False
    if field in ('phone', 'mobile'):
        spans = _phone_spans(value, body)
    elif field in ('email', 'website', 'linkedin_url'):
        spans = _token_spans(value, body, email=field == 'email')
    else:
        spans = _text_spans(value, body)
    spans = list(spans)
    at = body.find(quote)
    while at >= 0:
        if any(at <= start and end <= at + len(quote) for start, end in spans):
            return True
        at = body.find(quote, at + 1)
    return False


def _check_quoted(proposal):
    if proposal.kind not in ('field_update', 'new_contact'):
        return
    values = {field: value for field, value in sorted(proposal.patch.items())
              if field in policy.QUOTED_FIELDS and value not in (None, '')}
    if values and proposal.activity.direction != 'inbound':
        raise _Wait('not_inbound')
    problems = {field: policy.own_value_problem(field, value) for field, value in values.items()}
    missing = [field for field, value in values.items()
               if not _says(field, value, proposal.evidence_quote, proposal.activity.body)]
    for code, fields in (
            ('own_value', [field for field in values if problems[field] == 'own_value']),
            ('not_in_quote', missing),
            ('own_details_unknown', [field for field in values if problems[field]])):
        if fields:
            names = ', '.join(field.replace('_', ' ') for field in fields)
            raise _Wait(code, f'{_FIXED_DETAIL[code]} Check: {names}.')


# ------------------------------------------------------------------ applying


def _check_class(proposal, instance):
    answer = policy.classify(proposal.kind, proposal.target_collection, proposal.patch, instance)
    if answer.name == policy.REFUSED:
        raise _Wait(NEEDS_CLICK, 'It changes something that is not on the list of allowed changes.')
    if answer.name != policy.AUTOMATIC:
        raise _Wait(NEEDS_CLICK, policy.click_detail(answer.click))


def _check_evidence(proposal):
    """The time the source said it. Raises _Wait unless a trusted, stored message carries the quote."""
    activity = proposal.activity
    problem = policy.evidence_problem(activity)
    if problem or not proposal.evidence_verified or activity.company_id != proposal.company_id:
        raise _Wait(problem or 'untrusted_evidence')
    return activity.occurred_at


def _check_state(proposal, instance):
    state = _state_of(instance, proposal.company_id)
    if state != 'present':
        proposal.target_state = state
        raise _Wait(state, target_state_reason(proposal))
    company = proposal.company
    if company.is_active is False:
        raise _Wait('inactive', 'The company is marked inactive.')


def _agree(mine, theirs):
    """Whether two field updates want the same for every field they share."""
    return all(_fingerprint_value(key, mine[key]) == _fingerprint_value(key, theirs[key])
               for key in set(mine) & set(theirs))


def _check_no_rival(proposal):
    now = timezone.now()
    if any(not _agree(proposal.patch, other.patch) for other in conflicts_for([proposal]).get(proposal.pk, ())):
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
        raise _Wait(ALREADY_APPLIED)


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
        'evidence_occurred_at': proposal.activity.occurred_at.isoformat(),
        'evidence_activity_id': str(proposal.activity_id or ''),
    }


def _undo_data(proposal, before, record):
    """What undo needs: the earlier values, the values as written, and a created record's version."""
    if proposal.kind in policy.CREATE_KINDS:
        return {'version': str(record.get('updated_at') or '')}
    if proposal.kind == 'note':
        # No text, neither this note's nor an earlier one's: a purged source must not leave a
        # copy here. How much was added at the end is enough, while the notes are as written.
        earlier, written, text = before['notes'], record.get('notes') or '', proposal.patch['notes']
        kept = (earlier or '').rstrip()
        if not written.endswith(text):
            raise _Wait('apply_error')
        return {'before': {'end': None if earlier is None else earlier[len(kept):]},
                'after': {'notes_sha256': payload_sha256(written),
                          'added': len(text) + (len(policy.NOTE_SEPARATOR) if kept else 0)}}
    return {'before': before, 'after': {key: record.get(key) for key in before}}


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
    if redaction.rests_on_purged(proposal):
        raise _Wait('source_redacted')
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
    if proposal.kind == 'field_update':
        now_there = _plain(serializer_class(instance).data)
        if all(_same(serializer_class, key, now_there.get(key), value) for key, value in proposal.patch.items()):
            # Another agent said the same and came first (all of it): nothing is left to do or to decide.
            proposal.status = 'superseded'
            proposal.wait_code, proposal.wait_detail = ALREADY_APPLIED, _FIXED_DETAIL[ALREADY_APPLIED]
            proposal.save()
            return
    _check_class(proposal, instance)
    if not policy.auto_apply_enabled():
        raise _Wait(SWITCHED_OFF)
    if not policy.may_apply_automatically(user):
        raise _Wait('not_an_agent')
    said_at = _check_evidence(proposal)
    _check_quoted(proposal)
    if updating:
        _check_state(proposal, instance)
    elif proposal.company.is_active is False:
        raise _Wait('inactive', 'The company is marked inactive.')
    # In this order: a suggestion that is rejected in between is seen by the second check.
    _check_no_rival(proposal)
    _check_not_refused_before(proposal)
    before = {}
    if updating:
        current = _plain(serializer_class(instance).data)
        if proposal.kind == 'field_update':
            _check_untouched_since(model, instance, set(proposal.patch), said_at)
            _check_explained(model, serializer_class, instance, current, sorted(proposal.patch))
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


CHANGED_SINCE = ('This was changed again after the automatic change, so the earlier value is not put back. '
                 'Only the latest change to a value can be undone; to go back further, correct the value on the '
                 "record's own page.")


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
    if proposal.kind == 'note':
        notes = current['notes'][:-proposal.undo_data['after']['added']]
        return {'notes': None if before['end'] is None else notes + before['end']}
    return {key: value for key, value in before.items() if current.get(key) != value}


def undo(request, proposal_id, body):
    """A listed reviewer takes back a change that was applied automatically.

    Works while AGENT_AUTO_APPLY_ENABLED or CHANGE_PROPOSALS_ENABLED is off. ``body``: {note, seen_version}.
    A contact added automatically stays, inactive as it was created; whatever
    already points to it (a task, say) goes on doing so.
    """
    from crm_app.mcp import update_record
    from crm_app.models import AuditLog

    _require_person(request, needs_switch=False)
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
        # The source may have been purged while the change stood; what was kept for the undo goes now.
        redaction.redact_if_purged(proposal)
        proposal.save()
    return proposal

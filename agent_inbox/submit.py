"""The one call server code uses to submit a change with evidence.

``submit_change`` is for code that runs inside the CRM without a web request, such
as an email reader running as its own service user. The MCP tool and the REST API
build their answer from the same ``ChangeOutcome``, so all three say the same.

    from agent_inbox.submit import submit_change

    outcome = submit_change(service_user, {
        'kind': 'field_update', 'target_collection': 'contact', 'target_id': str(contact.pk),
        'patch': {'phone': '+66 2 111 2222'},
        'evidence_quote': 'our new number is +66 2 111 2222',
        'activity_id': str(activity.pk),  # the stored message the quote stands in
    })
    outcome.outcome      # 'applied' | 'waiting' | 'refused'

The service user must be an agent by name: add its username to
AGENT_INBOX_AGENT_USERNAMES. It needs no API token, and its role is never looked at.
Whether a change is applied at once is decided in agent_inbox/auto_apply.py; nothing
is while AGENT_AUTO_APPLY_ENABLED is off. The keys of ``change`` are the ones the
REST API takes (proposals.PROPOSAL_KEYS). Text in ``change`` is stored and compared
as data; nothing here interprets it.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from agent_inbox import policy
from agent_inbox.auto_apply import ALREADY_APPLIED
from agent_inbox.models import APPLIED_STATUSES, OPEN_STATUS
from agent_inbox.validation import ServiceError

APPLIED = 'applied'
WAITING = 'waiting'
REFUSED = 'refused'
CLOSED_DETAIL = 'It was closed before it could be applied: a newer one took its place, or its source was deleted.'
WAITING_DETAIL = 'Stored for a person to decide. Nothing has been changed.'


@dataclass(frozen=True)
class ChangeOutcome:
    """What happened to one submitted change.

    ``outcome``  'applied' (the record has the change now), 'waiting' (stored; a
                 person decides) or 'refused' (nothing changed).
    ``code``     a stable word for why it waits or was refused; '' when applied, or
                 'already_applied' when another agent made the same change a moment before.
    ``detail``   the same in plain English.
    ``record_id``, ``audit_id``  the changed or created record and its AuditLog row, when applied.
    ``replayed`` the same change was submitted before; this is that earlier one.
    ``http_status``  the status the REST API gives for it.
    ``extra``    more about a refusal, for example the fields that are not allowed.
    """

    outcome: str
    code: str = ''
    detail: str = ''
    proposal_id: str = ''
    record_id: str = ''
    audit_id: str = ''
    replayed: bool = False
    http_status: int = 201
    extra: dict = field(default_factory=dict)


def outcome_of(proposal, replayed=False) -> ChangeOutcome:
    """The outcome of a proposal that create_proposal returned.

    Raises ServiceError, a refusal like any other, when the proposal was closed before it could be applied.
    """
    common = {'proposal_id': str(proposal.pk), 'replayed': replayed, 'http_status': 200 if replayed else 201}
    if proposal.status in APPLIED_STATUSES:
        return ChangeOutcome(APPLIED, detail='Applied automatically.', record_id=proposal.applied_record_id,
                             audit_id=str(proposal.applied_audit_id or ''), **common)
    if proposal.status == 'superseded' and proposal.wait_code == ALREADY_APPLIED:
        return ChangeOutcome(APPLIED, code=ALREADY_APPLIED, detail=proposal.wait_detail,
                             record_id=proposal.target_id, **common)
    if proposal.status == OPEN_STATUS:
        return ChangeOutcome(WAITING, code=proposal.wait_code or 'waiting',
                             detail=f'{WAITING_DETAIL} {proposal.wait_detail}'.strip(), **common)
    # Somebody, or a newer change by the same agent, got to it in the moment since it was stored.
    raise ServiceError(409, proposal.status, CLOSED_DETAIL, proposal_id=str(proposal.pk))


def refusal_of(error: ServiceError) -> ChangeOutcome:
    return ChangeOutcome(REFUSED, code=str(error.code), detail=str(error.detail), http_status=error.status,
                         proposal_id=error.extra.get('proposal_id', ''), extra=dict(error.extra))


def submit_change(user, change: dict, *, via: str = 'job') -> ChangeOutcome:
    """Submit one change as ``user``, an agent or service account. Never raises for a refusal.

    Sends nothing. Safe to repeat with the same change and evidence: the earlier
    outcome comes back with ``replayed`` True.
    """
    from agent_inbox.proposals import create_proposal

    try:
        if user is not None and getattr(user, 'is_authenticated', False) and not policy.is_agent_by_name(user):
            raise ServiceError(403, 'not_an_agent_account',
                               'submit_change is for agent accounts; add the username to AGENT_INBOX_AGENT_USERNAMES')
        return outcome_of(*create_proposal(user, change, via=via))
    except ServiceError as error:
        return refusal_of(error)

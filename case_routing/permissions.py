"""An agent changes only the cases it holds, whichever door it uses.

The case tools check this themselves (mcp_tools.py). These two functions cover the general
ticket routes: the REST API and update_record. People on the website are not limited.
"""
from django.db.models import Exists, Q
from rest_framework import permissions

from case_routing.models import CaseRoutingRule, RoutedCase
from case_routing.policy import acts_as_agent, is_agent_for_access, surely_agent

NOT_YOURS = 'This case is not routed to you. Only its holder works on it, or a person can assign it to you.'
USE_HANDOVER = ('The holder, team, company and category of a case follow the routing rules. '
                'Use hand_over_case to pass it on.')
UNREADABLE = 'This is not a valid ticket id.'
_ROUTING_FIELDS = frozenset({'assigned_to', 'assigned_to_id', 'assigned_team', 'company', 'company_id',
                             'category', 'user_id'})


def holds_case(user, case) -> bool:
    return user is not None and user.pk in {case.agent_id, case.person_id, case.ticket.assigned_to_id}


def read_ticket_id(named):
    """The ticket id as the serializers and views read it, which all leave it to the model field: text in
    any form of a UUID, or a whole number. ValueError for anything else."""
    from django.core.exceptions import ValidationError

    from crm_app.models import Ticket
    try:
        return Ticket._meta.pk.to_python(named)
    except (ValidationError, TypeError, ValueError, AttributeError, OverflowError) as exc:
        raise ValueError(UNREADABLE) from exc


def ticket_refusal(user, ticket_id, fields=()):
    """Why this agent account may not make this change to a ticket, or None. Plain tickets are not limited."""
    case = RoutedCase.objects.select_related('ticket').filter(ticket_id=ticket_id).first() if ticket_id else None
    if case is None:
        return None
    if not holds_case(user, case):
        return NOT_YOURS
    return USE_HANDOVER if _ROUTING_FIELDS & set(fields) else None


def mcp_case_refusal(collection, record_id, data='{}'):
    """The same for update_record and delete_record, where every caller signs in with a token.
    ``data`` is the JSON text of the update. '' when nothing speaks against the change."""
    import json

    from crm_app.services import agent_gate
    if collection != 'ticket':
        return ''
    try:
        ticket_id = read_ticket_id(record_id)
    except ValueError as exc:
        return f'Error: {exc}'
    try:
        fields = json.loads(data)
    except (TypeError, ValueError):
        fields = ()  # the tool itself answers for malformed data; who holds the case counts all the same
    refusal = ticket_refusal(agent_gate._current_user(), ticket_id, fields if isinstance(fields, dict) else ())
    return f'Error: {refusal}' if refusal else ''


class AgentKeepsToItsCases(permissions.BasePermission):
    """For the ticket, comment and attachment endpoints."""

    def has_permission(self, request, view):
        if request.method in permissions.SAFE_METHODS or not acts_as_agent(request):
            return True
        return self._may_name(request, 'ticket')

    def has_object_permission(self, request, view, obj):
        if request.method in permissions.SAFE_METHODS or not acts_as_agent(request):
            return True
        from crm_app.models import Ticket
        if not isinstance(obj, Ticket):
            return self._answer(request, obj.ticket_id)
        fields = request.data.keys() if hasattr(request.data, 'keys') else ()
        return self._answer(request, obj.pk, fields)

    def _may_name(self, request, key):
        """The ticket named in the request, if any. What cannot be read is refused, never let through."""
        named = request.data.get(key) if hasattr(request.data, 'get') else None
        if not named:
            return True
        try:
            return self._answer(request, read_ticket_id(named))
        except ValueError as exc:
            self.message = str(exc)
            return False

    def _answer(self, request, ticket_id, fields=()):
        refusal = ticket_refusal(request.user, ticket_id, fields)
        if refusal:
            self.message = refusal
        return refusal is None


class AgentLinksOnlyItsCases(AgentKeepsToItsCases):
    """For linking a help article: the request names the ticket as ``ticket_id``."""

    def has_permission(self, request, view):
        return not acts_as_agent(request) or self._may_name(request, 'ticket_id')

    def has_object_permission(self, request, view, obj):
        return True  # the article itself is not part of the case


# ------------------------------------------------------------------ reading


def readable_q(user):
    """The notes or files (rows with a ``ticket``) an agent may read: of plain tickets and of the cases it holds."""
    return (Q(ticket__routed_case=None) | Q(ticket__routed_case__agent=user)
            | Q(ticket__routed_case__person=user) | Q(ticket__assigned_to=user))


def only_readable(queryset, request):
    """``queryset`` for this reader. Whether a rule names the account is asked inside the same query."""
    allowed = readable_q(request.user)
    if not surely_agent(request):
        allowed |= ~Exists(CaseRoutingRule.objects.filter(agent=request.user))
    return queryset.filter(allowed)


def may_read_notes(request, ticket) -> bool:
    """The same for one ticket. Without a request it is the server itself that reads."""
    case = getattr(ticket, 'routed_case', None)
    if case is None or request is None or holds_case(request.user, case):
        return True
    known = getattr(request, '_case_reader_is_agent', None)  # one query per request, not per ticket
    if known is None:
        known = request._case_reader_is_agent = acts_as_agent(request)
    return not known


def may_read_evidence(request, case) -> bool:
    """People read the evidence of every case, an agent only that of the cases it holds."""
    user = getattr(request, 'user', None)
    if user is None:
        return False
    return holds_case(user, case) or not (acts_as_agent(request) or is_agent_for_access(user))

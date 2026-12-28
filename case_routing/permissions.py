"""An agent changes only the cases it holds, whichever door it uses.

The case tools check this themselves (mcp_tools.py). These two functions cover the general
ticket routes: the REST API and update_record. People on the website are not limited.
"""
from rest_framework import permissions

from case_routing.models import RoutedCase
from case_routing.policy import acts_as_agent, is_agent_user

NOT_YOURS = 'This case is not routed to you. Only its holder works on it, or a person can assign it to you.'
USE_HANDOVER = ('The holder, team, company and category of a case follow the routing rules. '
                'Use hand_over_case to pass it on.')
_ROUTING_FIELDS = frozenset({'assigned_to', 'assigned_to_id', 'assigned_team', 'company', 'company_id',
                             'category', 'user_id'})


def holds_case(user, case) -> bool:
    return user is not None and user.pk in {case.agent_id, case.person_id, case.ticket.assigned_to_id}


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
    import uuid

    from crm_app.services import agent_gate
    if collection != 'ticket':
        return ''
    try:
        ticket_id, fields = uuid.UUID(str(record_id)), json.loads(data)
    except (TypeError, ValueError):
        return ''  # the tool itself answers for a malformed id or malformed data
    refusal = ticket_refusal(agent_gate._current_user(), ticket_id, fields if isinstance(fields, dict) else ())
    return f'Error: {refusal}' if refusal else ''


class AgentKeepsToItsCases(permissions.BasePermission):
    """For the ticket, comment and attachment endpoints."""

    def has_permission(self, request, view):
        if request.method in permissions.SAFE_METHODS or not acts_as_agent(request):
            return True
        named = request.data.get('ticket') if hasattr(request.data, 'get') else None
        if not named:
            return True
        import uuid
        try:
            return self._answer(request, uuid.UUID(str(named)))
        except ValueError:
            return True  # the serializer refuses a malformed id

    def has_object_permission(self, request, view, obj):
        if request.method in permissions.SAFE_METHODS or not acts_as_agent(request):
            return True
        from crm_app.models import Ticket
        if not isinstance(obj, Ticket):
            return self._answer(request, obj.ticket_id)
        fields = request.data.keys() if hasattr(request.data, 'keys') else ()
        return self._answer(request, obj.pk, fields)

    def _answer(self, request, ticket_id, fields=()):
        refusal = ticket_refusal(request.user, ticket_id, fields)
        if refusal:
            self.message = refusal
        return refusal is None


def may_read_evidence(request, case) -> bool:
    """People read the evidence of every case, an agent only that of the cases it holds."""
    user = getattr(request, 'user', None)
    if user is None:
        return False
    return holds_case(user, case) or not (acts_as_agent(request) or is_agent_user(user))

"""REST surface for the Renewals page (/renewals in the app).

GET /api/v1/renewals/?year=2026&month=11[&entity=th|hk][&basis=funnel|calendar]
GET /api/v1/renewals/?view=open&year=2026[&entity=th|hk][&basis=funnel|calendar]

basis=funnel (default): the tab for month N holds terms ending from the last day
of N-1 to the day before the last day of N, as the renewal funnel sheets do.

PATCH /api/v1/renewals/<contract id>/tracking/ {"version": ..., "followup_1_on": "2027-01-05", "remark": ...}

Signed-in users only (the project default). The list only reads. ``tracking`` notes the
follow-up dates, the music-off date and the remark of one term, for a person signed in to the
website; it changes no contract (``services/renewal_tracking.py``). The Renewal Book
endpoint and MCP tool are unchanged; each row here embeds the Renewal Book row for the
term. See ``services/renewals_page_service.py``.
"""
import re

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from agent_inbox.validation import ServiceError
from crm_app.models import AuditLog
from crm_app.permissions import PersonSignedInToWebsite
from crm_app.services.mcp_audit import _client_ip
from crm_app.services.renewal_tracking import save_tracking
from crm_app.services.renewals_page_service import build_renewals_view


def add_person_names(trackings):
    """``updated_by_name`` next to ``updated_by``: the person's name, or '' when the account has none. One query."""
    usernames = {tracking['updated_by'] for tracking in trackings} - {''}
    people = get_user_model().objects.filter(username__in=usernames) if usernames else ()
    names = {person.username: person.get_full_name() for person in people}
    for tracking in trackings:
        tracking['updated_by_name'] = names.get(tracking['updated_by'], '')


class RenewalsView(APIView):
    def get(self, request):
        params = request.query_params
        today = timezone.localdate()
        view = params.get('view') or 'month'
        for name in ('year', 'month'):
            raw = params.get(name)
            if raw and not re.fullmatch(r'[0-9]{1,4}', raw.strip()):
                return self._bad(f'{name} must be a whole number')
        try:
            data = build_renewals_view(
                year=params.get('year') or today.year,
                month=params.get('month') or (today.month if view == 'month' else None),
                view=view,
                entity=params.get('entity') or '',
                basis=params.get('basis') or 'funnel',
                today=today,
            )
        except ValueError as exc:
            message = str(exc)
            # Only the service's own messages reach the client, never Python's.
            return self._bad(message if ' must ' in f' {message} ' else 'bad parameters')
        except TypeError:
            return self._bad('bad parameters')
        add_person_names([row['tracking'] for row in data['rows']])
        response = Response(data)
        response['Cache-Control'] = 'private, no-store'
        return response

    @staticmethod
    def _bad(message):
        return Response(
            {'error': message, 'example': '/api/v1/renewals/?year=2026&month=11&entity=th'},
            status=status.HTTP_400_BAD_REQUEST,
        )


class PersonNotesRenewals(PersonSignedInToWebsite):
    message = 'Renewal notes are edited here by people signed in to the website; the agent has its own tool.'


class RenewalTrackingView(APIView):
    permission_classes = [PersonNotesRenewals]

    def patch(self, request, contract_id):
        def audit(changes, created):
            AuditLog.objects.create(
                user=request.user, action='CREATE' if created else 'UPDATE', model_name='RenewalTracking',
                record_id=str(contract_id),
                ip_address=_client_ip(request.META),
                user_agent=request.META.get('HTTP_USER_AGENT', ''), changes=changes,
                additional_data={'timestamp': timezone.now().isoformat(), 'view': 'RenewalTrackingView'},
            )

        if not isinstance(request.data, dict):
            return Response({'detail': 'Body must be a JSON object', 'code': 'invalid'}, status=400)
        try:
            tracking, changed = save_tracking(request.user, contract_id, dict(request.data), by_agent=False, audit=audit)
        except ServiceError as exc:
            body = exc.body()
            if body.get('current'):
                add_person_names([body['current']])
            return Response(body, status=exc.status)
        add_person_names([tracking])
        return Response({'contract_id': str(contract_id), 'changed': changed, 'tracking': tracking})

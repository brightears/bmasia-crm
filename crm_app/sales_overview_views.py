"""Read-only REST surface for the Sales page (/sales in the app).

GET /api/v1/sales-overview/?year=2026[&section=&product=&market=&industry=]
GET /api/v1/sales-overview/deals/?outcome=won&closed_year=2026&product=beatbreeze&market=thailand

Every figure in the first answer carries the ``filters`` that open its list in the second.
A Sales user gets the figures of their own deals, as on the Opportunities page.
An Owner gets the totals only, by year and tab, and is refused the deal lists.
Logic and definitions: ``services/sales_overview.py``.
"""
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from crm_app.dates import business_today
from crm_app.permissions import CanReadSales, CanReadSalesTotals
from crm_app.read_only_role import is_owner
from crm_app.services.sales_overview import (
    SCOPE_KEYS, build_deal_list, build_overview, build_owner_totals, parse_filters, parse_year,
)


class _SalesView(APIView):
    permission_classes = [CanReadSales]

    def get(self, request):
        params = {key: value for key, value in request.query_params.items() if key != 'format'}
        try:
            data = self.build(request.user, params, business_today())
        except PermissionError as exc:
            raise PermissionDenied(str(exc)) from None
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        response = Response(data)
        response['Cache-Control'] = 'private, no-store'
        return response


class SalesOverviewView(_SalesView):
    permission_classes = [CanReadSalesTotals]

    @staticmethod
    def build(user, params, today):
        if is_owner(user):
            return build_owner_totals(user, params, today)
        year = parse_year(params.pop('year', None) or today.year)
        return build_overview(user, parse_filters(params, allowed=SCOPE_KEYS), year, today)


class SalesDealsView(_SalesView):
    @staticmethod
    def build(user, params, today):
        return build_deal_list(user, parse_filters(params), today)

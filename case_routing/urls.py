"""Routes under /api/v1/ (included from bmasia_crm/urls.py)."""
from django.urls import path
from rest_framework.routers import SimpleRouter

from case_routing.api import CaseQuietDayViewSet, CaseRoutingRuleViewSet, CaseRoutingStatusView

router = SimpleRouter()
router.register(r'case-routing/rules', CaseRoutingRuleViewSet, basename='case-routing-rule')
router.register(r'case-routing/quiet-days', CaseQuietDayViewSet, basename='case-routing-quiet-day')

urlpatterns = [path('case-routing/status/', CaseRoutingStatusView.as_view(), name='case-routing-status'),
               *router.urls]

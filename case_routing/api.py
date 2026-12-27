"""Routing rules and quiet days: read and changed by an administrator signed in to the website.

Agent accounts have the Admin role, so the role alone is not enough here: an agent must not
be able to route other people's cases to itself.
"""
from django.db import transaction
from rest_framework import mixins, viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from case_routing import policy
from case_routing.models import CaseQuietDay, CaseRoutingRule
from case_routing.routing import setup_problems
from case_routing.serializers import CaseQuietDaySerializer, CaseRoutingRuleSerializer, person_name
from crm_app.models import AuditLog
from crm_app.permissions import IsAdminRole, PersonSignedInToWebsite


class PersonOnly(PersonSignedInToWebsite):
    message = 'Case routing is set up by a person signed in to the website.'

    def has_permission(self, request, view):
        return super().has_permission(request, view) and not policy.acts_as_agent(request)


ADMINISTRATOR = [IsAuthenticated, IsAdminRole, PersonOnly]


def _audit(request, action, instance, data):
    AuditLog.objects.create(
        user=request.user, action=action, model_name=type(instance).__name__, record_id=str(instance.pk),
        changes={key: {'new': None if value is None else str(value)} for key, value in data.items()},
        additional_data={'via': 'case_routing'},
    )


class CaseRoutingRuleViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin,
                             mixins.UpdateModelMixin, viewsets.GenericViewSet):
    """No delete: a rule is switched off, so that old cases still say why they went where they did."""
    queryset = CaseRoutingRule.objects.select_related('company', 'agent', 'person').order_by('name')
    serializer_class = CaseRoutingRuleSerializer
    permission_classes = ADMINISTRATOR
    pagination_class = None

    @transaction.atomic
    def perform_create(self, serializer):
        rule = serializer.save(updated_by=self.request.user)
        _audit(self.request, 'CREATE', rule, serializer.validated_data)

    @transaction.atomic
    def perform_update(self, serializer):
        rule = serializer.save(updated_by=self.request.user)
        _audit(self.request, 'UPDATE', rule, serializer.validated_data)


class CaseQuietDayViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, mixins.DestroyModelMixin,
                          viewsets.GenericViewSet):
    queryset = CaseQuietDay.objects.all()
    serializer_class = CaseQuietDaySerializer
    permission_classes = ADMINISTRATOR
    pagination_class = None

    @transaction.atomic
    def perform_create(self, serializer):
        _audit(self.request, 'CREATE', serializer.save(), serializer.validated_data)

    @transaction.atomic
    def perform_destroy(self, instance):
        _audit(self.request, 'DELETE', instance, {'date': instance.date, 'name': instance.name})
        instance.delete()


class CaseRoutingStatusView(APIView):
    """Switches, topics, agent accounts and what is still missing."""
    permission_classes = ADMINISTRATOR

    def get(self, request):
        return Response({
            'routing_enabled': policy.routing_enabled(),
            'notifications_enabled': policy.notifications_enabled(),
            'topics': [{'value': value, 'label': label} for value, label in policy.TOPIC_CHOICES],
            'agents': [{'value': str(user.pk), 'label': person_name(user)} for user in policy.agent_accounts()],
            'problems': setup_problems(),
        })

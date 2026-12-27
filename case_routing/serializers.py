"""The case part of a ticket, the routing rules and the quiet days, as the website reads them."""
from rest_framework import serializers

from case_routing.models import CaseQuietDay, CaseRoutingRule, RoutedCase
from case_routing.notifications import told_state
from case_routing.policy import is_agent_account

# For TicketViewSet.get_queryset, so that a page of tickets needs no query per row.
TICKET_SELECT = ('routed_case__agent', 'routed_case__person', 'routed_case__previous_case__ticket')
TICKET_PREFETCH = ('routed_case__notifications', 'routed_case__evidence')


def person_name(user):
    return (user.get_full_name() or user.username) if user else None


def case_of_ticket(ticket, request=None, with_evidence=False):
    """None for a plain ticket. ``evidence`` is None unless asked for and allowed."""
    try:
        case = ticket.routed_case
    except RoutedCase.DoesNotExist:
        return None
    evidence = list(case.evidence.all())
    data = {
        'topic': case.topic,
        'topic_label': case.get_topic_display(),
        'agent': case.agent_id,
        'agent_name': person_name(case.agent),
        'person': case.person_id,
        'person_name': person_name(case.person),
        'reason': case.reason,
        'assigned_at': case.assigned_at,
        'told': told_state(case),
        'evidence_count': len(evidence),
        'evidence': None,
        'previous_ticket': None,
    }
    if not with_evidence:
        return data
    if case.previous_case:
        data['previous_ticket'] = {'id': case.previous_case.ticket_id,
                                   'ticket_number': case.previous_case.ticket.ticket_number}
    from case_routing.permissions import may_read_evidence
    if request is not None and may_read_evidence(request, case):
        data['evidence'] = [{
            'id': row.pk, 'source': row.get_source_system_display(), 'source_ref': row.source_ref,
            'source_url': row.source_url, 'quote': row.quote, 'summary': row.summary,
            'occurred_at': row.occurred_at, 'recorded_by': row.recorded_by_username,
            'created_at': row.created_at,
        } for row in evidence]
    return data


class CaseRoutingRuleSerializer(serializers.ModelSerializer):
    topic_label = serializers.CharField(source='get_topic_display', read_only=True)
    company_name = serializers.CharField(source='company.name', read_only=True, default=None)
    agent_name = serializers.SerializerMethodField()
    person_name = serializers.SerializerMethodField()

    class Meta:
        model = CaseRoutingRule
        fields = ['id', 'name', 'topic', 'topic_label', 'company', 'company_name', 'agent', 'agent_name',
                  'person', 'person_name', 'team', 'tell_person', 'is_active', 'note', 'updated_at']
        read_only_fields = ['id', 'updated_at']
        validators = []  # the uniqueness rules are explained below in plain words

    def get_agent_name(self, obj):
        return person_name(obj.agent)

    def get_person_name(self, obj):
        return person_name(obj.person)

    def validate(self, attrs):
        def value(name, default=None):
            return attrs[name] if name in attrs else getattr(self.instance, name, default)

        topic, company = value('topic', ''), value('company')
        agent, person = value('agent'), value('person')
        errors = {}
        if not topic and company is None:
            errors['topic'] = 'Choose a topic, or a company whose cases all go to the same place.'
        for name, user in (('agent', agent), ('person', person)):
            if name in attrs and user is not None and not user.is_active:
                errors[name] = 'This account is not active.'
            elif name in attrs and user is not None and user.role == 'Owner':
                errors[name] = 'This account may read sales totals only and cannot hold cases.'
            elif name == 'agent' and name in attrs and user is not None and not is_agent_account(user):
                errors[name] = 'This is not an agent account. Choose it as the person instead.'
        if agent is not None and agent == person:
            errors['person'] = 'The agent and the person must be two accounts.'
        if value('is_active', True):
            if agent is None and person is None:
                errors['person'] = 'Choose an agent, a person, or both.'
            if topic == 'unclear' and company is None and person is None:
                errors['person'] = 'Unclear cases need a person.'
            twin = CaseRoutingRule.objects.filter(is_active=True, topic=topic, company=company)
            if self.instance is not None:
                twin = twin.exclude(pk=self.instance.pk)
            if twin.exists():
                errors['topic'] = 'There is already an active rule for this.'
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class CaseQuietDaySerializer(serializers.ModelSerializer):
    class Meta:
        model = CaseQuietDay
        fields = ['id', 'date', 'name']

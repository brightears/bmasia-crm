"""Filters of the opportunity list (/api/v1/opportunities/)."""
import django_filters.rest_framework as filters
from django.db.models import Q

from crm_app.models import Opportunity

NOT_SET = ('not_set', 'Not set')


class OpportunityFilter(filters.FilterSet):
    # "Not set" is its own answer: blank does not mean the customer is undecided.
    service_type = filters.ChoiceFilter(choices=[*Opportunity.SERVICE_TYPE_CHOICES, NOT_SET], method='choice_or_not_set')
    deal_kind = filters.ChoiceFilter(choices=[*Opportunity.DEAL_KIND_CHOICES, NOT_SET], method='choice_or_not_set')
    market = filters.ChoiceFilter(choices=Opportunity.MARKET_CHOICES, method='effective_market')
    is_duplicate = filters.BooleanFilter(method='duplicates')
    no_owner = filters.BooleanFilter(field_name='owner', lookup_expr='isnull')

    class Meta:
        model = Opportunity
        fields = ['company', 'company__billing_entity', 'stage', 'owner', 'lead_source', 'is_active',
                  'is_partner', 'partner_company', 'lost_reason', 'duplicate_of']

    def duplicates(self, queryset, name, value):
        copies = Q(duplicate_of__isnull=False) | Q(lost_reason=Opportunity.DUPLICATE)
        return queryset.filter(copies if value else ~copies)

    def choice_or_not_set(self, queryset, name, value):
        if value == NOT_SET[0]:
            return queryset.filter(Q(**{name: ''}) | Q(**{f'{name}__isnull': True}))
        return queryset.filter(**{name: value})

    def effective_market(self, queryset, name, value):
        """The same rule as ``Opportunity.effective_market``."""
        thailand = Q(market='thailand') | (Q(market='') & (
            Q(company__country__iexact='thailand')
            | Q(company__country='', company__billing_entity=Opportunity.THAI_ENTITY)))
        return queryset.filter(thailand if value == 'thailand' else ~thailand)

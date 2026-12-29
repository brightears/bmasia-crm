"""Read-only: rules and quiet days are changed on the website's Case routing page, which checks them."""
from django.contrib import admin

from case_routing.models import CaseQuietDay, CaseRoutingRule, UnfinishedPurge


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CaseRoutingRule)
class CaseRoutingRuleAdmin(ReadOnlyAdmin):
    list_display = ('name', 'topic', 'company', 'agent', 'person', 'tell_person', 'is_active')
    list_filter = ('is_active', 'topic')


@admin.register(CaseQuietDay)
class CaseQuietDayAdmin(ReadOnlyAdmin):
    list_display = ('date', 'name')


@admin.register(UnfinishedPurge)
class UnfinishedPurgeAdmin(ReadOnlyAdmin):
    list_display = ('created_at', 'last_tried_at', 'attempts', 'last_error', 'source_ref')
    list_filter = ('last_error',)

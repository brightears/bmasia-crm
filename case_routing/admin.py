from django.contrib import admin

from case_routing.models import CaseQuietDay, CaseRoutingRule


@admin.register(CaseRoutingRule)
class CaseRoutingRuleAdmin(admin.ModelAdmin):
    list_display = ('name', 'topic', 'company', 'agent', 'person', 'tell_person', 'is_active')
    list_filter = ('is_active', 'topic')
    raw_id_fields = ('company', 'agent', 'person')
    readonly_fields = ('updated_by',)

    def save_model(self, request, obj, form, change):
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CaseQuietDay)
class CaseQuietDayAdmin(admin.ModelAdmin):
    list_display = ('date', 'name')

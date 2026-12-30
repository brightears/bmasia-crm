"""Read-only log of the mail reader, for superusers. It shows counts and codes, never mail text."""
from django.contrib import admin

from mail_to_crm.models import MailReadRun, MailReadState


class ReadOnlyAdmin(admin.ModelAdmin):
    def _superuser(self, request):
        return bool(request.user.is_active and request.user.is_superuser)

    def has_module_permission(self, request):
        return self._superuser(request)

    def has_view_permission(self, request, obj=None):
        return self._superuser(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(MailReadRun)
class MailReadRunAdmin(ReadOnlyAdmin):
    list_display = ('started_at', 'outcome', 'reason', 'model', 'calls', 'cost_usd', 'messages_done',
                    'messages_for_person', 'messages_failed', 'changes_applied', 'changes_waiting',
                    'cases_opened', 'findings_dropped')
    list_filter = ('outcome', 'model')


@admin.register(MailReadState)
class MailReadStateAdmin(ReadOnlyAdmin):
    list_display = ('message_id', 'status', 'reason', 'attempts', 'checked_at', 'reported_at')
    list_filter = ('status', 'reason')
    fields = ('message_id', 'status', 'reason', 'attempts', 'checked_at', 'reported_at', 'reported_weight', 'run')

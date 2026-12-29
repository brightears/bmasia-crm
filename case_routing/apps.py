from django.apps import AppConfig
from django.conf import settings


class CaseRoutingConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'case_routing'
    verbose_name = 'Case routing'

    def ready(self):
        import case_routing.signals  # noqa: F401 - keeps a case in step with its ticket
        from case_routing.purge import connect
        connect(getattr(settings, 'AGENT_INBOX_MAIL_PURGED_SIGNAL', ''))  # and with mail that is deleted

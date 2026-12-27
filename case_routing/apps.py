from django.apps import AppConfig


class CaseRoutingConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'case_routing'
    verbose_name = 'Case routing'

    def ready(self):
        import case_routing.signals  # noqa: F401 - keeps a case in step with its ticket

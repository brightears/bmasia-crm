from django.apps import AppConfig


class MailCaptureConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'mail_capture'
    verbose_name = 'Mail capture'

    def ready(self):
        # Only a check: the app has no start-up side effects.
        from django.core import checks
        checks.register(check_body_retention)


def check_body_retention(app_configs=None, **kwargs):
    """A retention that cannot be read deletes nothing; say so whenever a management command runs its checks."""
    from django.core.checks import Warning

    from .conf import body_retention_problem

    problem = body_retention_problem()
    return [Warning(problem, id='mail_capture.W001')] if problem else []

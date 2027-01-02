from django.apps import AppConfig


class BeatBreezeLinkConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'beat_breeze_link'
    verbose_name = 'Beat Breeze link'

    def ready(self):
        from beat_breeze_link.timeline import register
        register()

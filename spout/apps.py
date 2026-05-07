from django.apps import AppConfig


class SpoutConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'spout'

    def ready(self):
        try:
            from . import signals  # noqa: F401
        except ImportError:
            pass
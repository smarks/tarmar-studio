from django.apps import AppConfig


class ExpeditionsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "expeditions"

    def ready(self):
        # Registers the words of the way back to a dashboard, and what the
        # way back does with a character just made (tarmar-studio #427).
        from . import return_links  # noqa: F401

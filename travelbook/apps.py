"""Project-level configuration, applied before every domain app."""

from django.apps import AppConfig


class TravelBookConfig(AppConfig):
    """Validates the configuration when Django starts, in every process."""

    name = "travelbook"
    label = "travelbook"

    def ready(self):
        from django.conf import settings
        from django.core.exceptions import ImproperlyConfigured

        from travelbook.core.config import validate_settings

        problems = validate_settings(settings)
        if problems:
            raise ImproperlyConfigured("Invalid configuration:\n- " + "\n- ".join(problems))

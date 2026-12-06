from django.apps import AppConfig


class ApiConfig(AppConfig):
    """JSON API entry points under ``/api/v1/``: thin, they call services."""

    name = "travelbook.api"
    label = "api"

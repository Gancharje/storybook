from django.apps import AppConfig


class CoreConfig(AppConfig):
    """Shared kernel: reference syntax and resolvers, errors, storage interface."""

    name = "travelbook.core"
    label = "core"

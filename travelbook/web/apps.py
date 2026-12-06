from django.apps import AppConfig


class WebConfig(AppConfig):
    """Server-rendered pages and operational endpoints: thin entry points."""

    name = "travelbook.web"
    label = "web"

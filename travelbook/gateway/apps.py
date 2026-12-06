from django.apps import AppConfig


class GatewayConfig(AppConfig):
    """Gateway: provider adapters, the model call and money ledger, telemetry."""

    name = "travelbook.gateway"
    label = "gateway"

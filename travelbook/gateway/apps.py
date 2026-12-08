from django.apps import AppConfig


class GatewayConfig(AppConfig):
    """Gateway: provider adapters, the model call and money ledger, telemetry.

    When Django starts, in every process, the model configuration is verified
    against the dated snapshot: a combination that could spend by accident --
    a paid mode without a readable snapshot, a model the snapshot does not
    list -- does not start (``travelbook.gateway.config.problems``). The mode
    itself and the key are verified by ``travelbook.apps`` before this."""

    name = "travelbook.gateway"
    label = "gateway"

    def ready(self):
        from django.conf import settings

        from travelbook.gateway import config

        config.verify(settings)

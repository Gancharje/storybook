from django.apps import AppConfig


class GatewayConfig(AppConfig):
    """Gateway: provider adapters, the model call and money ledger, telemetry.

    When Django starts, in every process, the model configuration is verified
    against the dated snapshot: a combination that could spend by accident --
    a paid mode without a readable snapshot, a model the snapshot does not
    list -- does not start (``travelbook.gateway.config.problems``). The mode
    itself and the key are verified by ``travelbook.apps`` before this. In a
    paid mode the caps of the budget are read at start-up too (PR-07, ruling
    L4): what cannot be read stops the process before a transport exists.
    Offline, nothing can be spent, and a caps file that cannot be read is
    left to the completer, which refuses when it is asked."""

    name = "travelbook.gateway"
    label = "gateway"

    def ready(self):
        from django.conf import settings

        from travelbook.gateway import budget, config

        config.verify(settings)
        paid = (
            getattr(settings, "LLM_MODE", "offline") == "live"
            or getattr(settings, "ART_PROVIDER", "local") == "runware"
        )
        if paid:
            budget.read_caps()

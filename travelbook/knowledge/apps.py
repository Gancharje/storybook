from django.apps import AppConfig


class KnowledgeConfig(AppConfig):
    """Knowledge: L1 and L2 results, evidence, claims, memory, topics."""

    name = "travelbook.knowledge"
    label = "knowledge"

    def ready(self):
        # Say who answers for the references this module owns.
        from travelbook.knowledge import refs

        refs.register_resolvers()

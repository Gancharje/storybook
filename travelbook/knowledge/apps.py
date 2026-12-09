from django.apps import AppConfig


class KnowledgeConfig(AppConfig):
    """Knowledge: L1 and L2 results, evidence, claims, memory, topics."""

    name = "travelbook.knowledge"
    label = "knowledge"

    def ready(self):
        # Say who answers for the references this module owns.
        from travelbook.knowledge import refs

        refs.register_resolvers()

        # Say who runs the operations of L1. Both makers are called here, at
        # the worker's start: a blank model setting or id is refused now, and
        # the start ends with the error — never a per-job retry.
        from travelbook.knowledge import l1_job

        l1_job.register()

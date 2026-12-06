from django.apps import AppConfig


class KnowledgeConfig(AppConfig):
    """Knowledge: L1 and L2 results, evidence, claims, memory, topics."""

    name = "travelbook.knowledge"
    label = "knowledge"

    def ready(self):
        # Say who answers for the references this module owns.
        from travelbook.jobs import services as jobs
        from travelbook.knowledge import grouping, refs, visual

        refs.register_resolvers()
        jobs.register_handler("l1", visual.worker_prepare)
        jobs.register_handler("barrier_l1", visual.prepare_barrier)
        jobs.register_handler("l2", grouping.worker_prepare)

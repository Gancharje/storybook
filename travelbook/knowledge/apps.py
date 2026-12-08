from django.apps import AppConfig


class KnowledgeConfig(AppConfig):
    """Knowledge: the results of L1, L2 and L3, evidence, claims, memory,
    topics and the plan of the interview."""

    name = "travelbook.knowledge"
    label = "knowledge"

    def ready(self):
        # Say who answers for the references this module owns.
        from travelbook.knowledge import refs

        refs.register_resolvers()
        # The handlers of the jobs (``l1_job``, ``l2_job``, ``l3_job``) are
        # registered here once the runner of PR-05 and the gateway of PR-06
        # are in this base: ``l3_job.register(jobs.registry, gateway.complete)``
        # is the call for the plan; nothing is imported for it until then.

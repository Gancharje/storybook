from django.apps import AppConfig


class KnowledgeConfig(AppConfig):
    """Knowledge: the results of L1 and L2, evidence, claims, memory, topics."""

    name = "travelbook.knowledge"
    label = "knowledge"

    def ready(self):
        # Say who answers for the references this module owns.
        from travelbook.knowledge import refs

        refs.register_resolvers()
        # The handlers of the jobs of this module (``l1_job``, ``l2_job``)
        # are registered here once the runner of PR-05 and the gateway of
        # PR-06 are in this base; the handler of the plan is the
        # interview's (``interview.apps``).

from django.apps import AppConfig


class KnowledgeConfig(AppConfig):
    """Knowledge: the results of L1, L2 and L3, evidence, claims, memory,
    topics and the plan of the interview -- and, since PR-13, the extraction
    of a boundary of the interview."""

    name = "travelbook.knowledge"
    label = "knowledge"

    def ready(self):
        # Say who answers for the references this module owns.
        from travelbook.knowledge import refs

        refs.register_resolvers()
        # The handler of L4 (PR-13), under the name the runner knows it by:
        # the registry is given a maker, and the completer of the gateway is
        # built once, lazily, at the first job -- in a worker, never here.
        # Offline it answers from fixtures; live it stands behind the budget
        # guard of PR-07, which the mode of the gateway decides. The handlers
        # of L1, L2 and L3 are registered at integration, not here.
        from travelbook.gateway import runtime
        from travelbook.jobs import registry
        from travelbook.knowledge import l4_job

        l4_job.register_maker(registry, runtime.default_completer)

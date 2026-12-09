from django.apps import AppConfig


class InterviewConfig(AppConfig):
    """Interview: the L3 plan, sessions, step budget, interactions, L4 dispatch."""

    name = "travelbook.interview"
    label = "interview"

    def ready(self):
        # Say who answers for the reference this module owns. The knowledge
        # module reaches an answer through the registry and never through here.
        from travelbook.interview import refs

        refs.register_resolvers()
        # The handler of the job of the plan (``l3_job``) is registered here
        # once the runner of PR-05 and the gateway of PR-06 are in this base:
        # ``l3_job.register(jobs.registry, gateway.complete)`` is the call
        # for it, under the operation ``l3``; nothing is imported for it
        # until then.
        return None

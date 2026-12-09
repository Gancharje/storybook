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
        # The handlers of the jobs of this module are registered here once the
        # runner of PR-05 and the gateway of PR-06 are in this base:
        # ``l3_job.register(jobs.registry, gateway.complete)`` is the call for
        # the plan, under the operation ``l3``; the one for the extraction of
        # a boundary (PR-13), under ``l4``, gives the registry a maker --
        # ``l4_job.register_maker(jobs.registry, runtime.default_completer)``
        # -- so the completer is built once, lazily, where it is first
        # needed: at the first job, in a worker, never a client in a web
        # process. Nothing is imported for either until then.
        return None

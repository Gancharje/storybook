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
        # runner of PR-05 and the gateway of PR-06 are in this base -- each
        # registration hands the registry a MAKER of the completer, never a
        # built one: ``l4_job.register_maker(jobs.registry,
        # runtime.default_completer)`` is the call for the extraction of a
        # boundary (PR-13), under ``l4``, and the plan's registration, under
        # ``l3``, hands a maker the same way (``l3_job`` gains its maker at
        # the jobs sync -- a completer built here would make a client of the
        # provider in a web process, where no job runs). The completer is
        # built once, lazily, where it is first needed: at the first job, in
        # a worker. Nothing is imported for either until then.
        return None

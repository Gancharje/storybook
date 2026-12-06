from django.apps import AppConfig


class InterviewConfig(AppConfig):
    """Interview: the L3 plan, sessions, step budget, interactions, L4 dispatch."""

    name = "travelbook.interview"
    label = "interview"

    def ready(self):
        from travelbook.interview import interpretation, planner, refs
        from travelbook.jobs import services as jobs

        refs.register_resolvers()
        jobs.register_handler("l3", planner.worker_prepare)
        jobs.register_handler("l4", interpretation.worker_prepare)

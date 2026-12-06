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

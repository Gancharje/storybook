from django.apps import AppConfig


class ArtworkConfig(AppConfig):
    """Artwork: component lifecycle, producers (crops, vector, generated art)."""

    name = "travelbook.artwork"
    label = "artwork"

    def ready(self):
        # The production of one component is one operation of the job runner
        # (``travelbook.jobs.registry``): the worker asks here for the handler
        # when it claims a job of the operation.
        from travelbook.artwork import production
        from travelbook.jobs import registry

        registry.register(production.OPERATION, production.handle)

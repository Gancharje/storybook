from django.apps import AppConfig


class ArtworkConfig(AppConfig):
    """Artwork: component lifecycle, producers (crops, vector, generated art)."""

    name = "travelbook.artwork"
    label = "artwork"

    def ready(self):
        from travelbook.artwork import recovery, services, verification
        from travelbook.catalog.verified import register_verifier
        from travelbook.jobs import registry

        register_verifier(verification.reconstruct, verification.check_current)
        services.register()
        registry.register_reconciler("artwork_orphans", recovery.reconcile)

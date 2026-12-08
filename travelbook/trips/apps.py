from django.apps import AppConfig


class TripsConfig(AppConfig):
    """Trips: trip, revision, the phase state machine, assets, private uploads."""

    name = "travelbook.trips"
    label = "trips"

    def ready(self):
        # Say who answers for the references this module owns.
        from travelbook.trips import refs

        refs.register_resolvers()

from django.apps import AppConfig


class TripsConfig(AppConfig):
    """Trips: trip, revision, the phase state machine, assets, private uploads."""

    name = "travelbook.trips"
    label = "trips"

    def ready(self):
        # Say who answers for the references this module owns.
        from travelbook.trips import refs

        refs.register_resolvers()
        # Say what a deletion takes away of this module's own rows (PR-30):
        # the answers of the trip's requests and its photo rows go with the
        # tombstone, inside the deletion's transaction.
        from travelbook.trips import cleanup

        cleanup.register_rows_of("trips", cleanup.trips_rows)

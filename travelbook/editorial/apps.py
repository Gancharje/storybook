from django.apps import AppConfig


class EditorialConfig(AppConfig):
    """Editorial: the L5 plan, writing and review, narrative and its units."""

    name = "travelbook.editorial"
    label = "editorial"

    def ready(self) -> None:
        # Imported here: the resolvers read the models, which exist only once
        # every application is loaded.
        from travelbook.editorial import refs

        refs.register_resolvers()

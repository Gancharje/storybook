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
        # The handler of the plan job is registered here too (l5_job says how
        # the completer of the mode is made): in every process, after the
        # maker of the completer returned.
        from travelbook.editorial import l5_job

        l5_job.register()

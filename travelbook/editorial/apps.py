from django.apps import AppConfig


class EditorialConfig(AppConfig):
    """Editorial: the L5 plan, writing and review, narrative and its units."""

    name = "travelbook.editorial"
    label = "editorial"

    def ready(self):
        from travelbook.editorial import supplement
        from travelbook.interview import interpretation

        interpretation.register_supplement_handler(supplement.worker_prepare)

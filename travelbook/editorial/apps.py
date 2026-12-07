from django.apps import AppConfig


class EditorialConfig(AppConfig):
    """Editorial: the L5 plan, writing and review, narrative and its units."""

    name = "travelbook.editorial"
    label = "editorial"

    def ready(self):
        from travelbook.editorial import literary, supplement, writing
        from travelbook.interview import interpretation
        from travelbook.jobs import services as jobs

        interpretation.register_supplement_handler(supplement.worker_prepare)
        jobs.register_handler("l5_plan", literary.worker_prepare)
        jobs.register_handler("l5_write", writing.worker_prepare)

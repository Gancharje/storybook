from django.apps import AppConfig


class EditorialConfig(AppConfig):
    """Editorial: the L5 plan, writing and review, narrative and its units."""

    name = "travelbook.editorial"
    label = "editorial"

    def ready(self):
        from travelbook.catalog.refs import register_manuscript_eligibility
        from travelbook.core import refs
        from travelbook.editorial import (
            generation,
            l5_job,
            l5_review_job,
            l5_write_job,
            manuscripts,
            snapshot,
        )
        from travelbook.editorial.refs import unit
        from travelbook.knowledge.materialization import register_graph_reader

        l5_job.register()
        l5_write_job.register()
        l5_review_job.register()
        generation.register()
        refs.register("unit", unit)
        register_manuscript_eligibility(manuscripts.component_is_current)
        register_graph_reader(snapshot.materialization_graph)

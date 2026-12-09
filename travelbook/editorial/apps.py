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
        # The three handlers of the literary flow (PR-18) are registered
        # here, in every process: l5_plan, l5_write and l5_review, each made
        # with the completer of the mode and the builder of the snapshot of
        # PR-15 -- which is not wired yet, so the builder refuses its job
        # with 422 invalid_input before anything is built, resolved or paid
        # (l5_job says how the completer of the mode is made: offline it is
        # built here at the start, live it is resolved on its first call).
        from travelbook.editorial import flow, l5_job
        from travelbook.gateway import runtime

        complete = (
            l5_job.LazyCompleter() if runtime.mode() == "live" else runtime.default_completer()
        )
        flow.register_handlers(complete, l5_job._unbuilt_snapshot)

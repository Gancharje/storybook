"""Jobs: the job model, the task registry, leases, the reconciler."""

from django.apps import AppConfig


class JobsConfig(AppConfig):
    """Jobs: the job model, the task registry, leases, the reconciler."""

    name = "travelbook.jobs"
    label = "jobs"

    def ready(self):
        # The handler of the Compose smoke test, in every process — a worker
        # must know it too (``travelbook.jobs.smoke``). The handlers of the
        # layers are registered by their own apps.
        from travelbook.jobs import smoke

        smoke.register()

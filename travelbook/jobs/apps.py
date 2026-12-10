"""Jobs: the job model, the task registry, leases, the reconciler."""

from django.apps import AppConfig
from django.conf import settings


class JobsConfig(AppConfig):
    """Jobs: the job model, the task registry, leases, the reconciler."""

    name = "travelbook.jobs"
    label = "jobs"

    def ready(self):
        # The handler of the smoke test of the Compose stack is registered
        # only where ``JOBS_SMOKE`` is on: the worker of the stack the CI
        # starts, where a handler registered in one container has to run in
        # another. Nowhere else — it is no work of the product. The handlers
        # of the layers are registered by their own apps.
        if settings.JOBS_SMOKE:
            from travelbook.jobs import smoke

            smoke.register()

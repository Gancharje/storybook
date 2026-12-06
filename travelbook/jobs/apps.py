from django.apps import AppConfig


class JobsConfig(AppConfig):
    """Jobs: the job model, the task registry, leases, the reconciler."""

    name = "travelbook.jobs"
    label = "jobs"

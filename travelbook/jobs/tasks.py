"""Only job IDs cross the broker. The service owns all transitions."""

from celery import shared_task

from travelbook.jobs import services


@shared_task(
    name="travelbook.jobs.run_job",
    acks_late=True,
    reject_on_worker_lost=True,
    ignore_result=True,
    soft_time_limit=300,
    time_limit=330,
)
def run_job(job_id: str):
    services.run(job_id)


@shared_task(name="travelbook.jobs.reconcile", ignore_result=True)
def reconcile_jobs():
    services.reconcile()

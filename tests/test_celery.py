"""The Celery application: configured from settings, tasks live in ``jobs``."""

from celery import shared_task
from celery._state import get_current_app

import travelbook
from tests.process import last_line, run_process


def test_there_is_exactly_one_application_and_it_is_the_default():
    assert travelbook.celery_app.main == "travelbook"
    assert get_current_app() is travelbook.celery_app


def test_worker_defaults_of_the_test_profile():
    conf = travelbook.celery_app.conf
    assert conf.broker_url == "memory://"  # the test profile replaces the broker
    # Late acknowledgement and single-message prefetch keep a job safe when a
    # worker dies: its message is delivered again instead of being lost.
    assert conf.task_acks_late is True
    assert conf.worker_prefetch_multiplier == 1
    assert conf.worker_concurrency == 2
    assert conf.task_track_started is True
    assert conf.timezone == "UTC"
    assert conf.broker_connection_retry_on_startup is True


def test_tasks_run_in_process_in_the_test_profile():
    assert travelbook.celery_app.conf.task_always_eager is True
    assert travelbook.celery_app.conf.task_eager_propagates is True


def test_the_broker_follows_the_environment():
    """Outside the test profile the broker is the configured Redis URL."""
    result = run_process(
        "travelbook.settings.base",
        {"REDIS_URL": "redis://127.0.0.1:6379/5"},
        "-c",
        "import travelbook.settings.base as b; print(b.CELERY_BROKER_URL)",
    )
    assert last_line(result) == "redis://127.0.0.1:6379/5"


def test_the_worker_reads_its_concurrency_from_the_environment():
    result = run_process(
        "travelbook.settings.base",
        {"CELERY_WORKER_CONCURRENCY": "3"},
        "-c",
        "import travelbook.settings.base as b; print(b.CELERY_WORKER_CONCURRENCY)",
    )
    assert last_line(result) == "3"


def test_a_task_round_trip_through_delay():
    """The application can execute a task through ``delay``; the test task is
    registered and removed here, so nothing leaks into the application."""

    @shared_task(name="travelbook.test.ping")
    def ping():
        return "pong"

    try:
        assert ping.delay().get(timeout=5) == "pong"
    finally:
        travelbook.celery_app.tasks.pop("travelbook.test.ping", None)


def test_only_durable_queue_tasks_are_registered():
    import travelbook.jobs.tasks

    names = {name for name in travelbook.celery_app.tasks if name.startswith("travelbook.")}
    assert names == {"travelbook.jobs.tasks.run_job", "travelbook.jobs.tasks.reconcile_jobs"}

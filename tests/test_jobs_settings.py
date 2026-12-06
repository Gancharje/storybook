"""The settings of the jobs (PR-05): their defaults, how the environment sets
them, and what the start-up refuses."""

from types import SimpleNamespace

import pytest
from django.conf import settings

from tests import process
from tests.test_settings import filler, valid
from travelbook.core import config

# --- Defaults ----------------------------------------------------------------------


def test_the_defaults_of_the_jobs():
    assert settings.JOBS_LEASE_SECONDS == 60
    assert settings.JOBS_MAX_ATTEMPTS == 4
    assert settings.JOBS_RETRY_BASE_SECONDS == 5
    assert settings.JOBS_RETRY_MAX_SECONDS == 300
    assert settings.JOBS_RESEND_AFTER == 120
    assert settings.CELERY_TASK_SOFT_TIME_LIMIT == 1200
    assert settings.CELERY_TASK_TIME_LIMIT == 1260
    assert settings.CELERY_BEAT_SCHEDULER == "celery.beat.Scheduler"


def test_the_message_of_the_reconciler_never_expires():
    """The pass shares the queue of the jobs. A message that expired — after
    fifty seconds — never ran behind a backlog longer than that: the jobs
    lost their reconciler exactly when workers were busy. It runs late now,
    and every pass costs a few queries."""
    assert settings.CELERY_BEAT_SCHEDULE == {
        "travelbook.jobs.reconcile": {"task": "travelbook.jobs.tasks.reconcile", "schedule": 60.0}
    }


def test_the_eager_adapter_is_on_in_the_test_profile_alone():
    assert settings.JOBS_EAGER is True
    result = process.run_process(
        "travelbook.settings.base",
        {},
        "-c",
        "import travelbook.settings.base as b; print(b.JOBS_EAGER)",
    )
    assert process.last_line(result) == "False"
    # In production the environment cannot turn it on: the profile fixes it.
    result = process.run_process(
        "travelbook.settings.production",
        {"DJANGO_SECRET_KEY": "k" * 60, "ALLOWED_HOSTS": "localhost", "JOBS_EAGER": "true"},
        "-c",
        "import travelbook.settings.production as p; print(p.JOBS_EAGER)",
    )
    assert process.last_line(result) == "False"
    # Elsewhere a true in the environment is read.
    result = process.run_process(
        "travelbook.settings.base",
        {"JOBS_EAGER": "true"},
        "-c",
        "import travelbook.settings.base as b; print(b.JOBS_EAGER)",
    )
    assert process.last_line(result) == "True"


def test_the_environment_sets_the_jobs_settings():
    result = process.run_process(
        "travelbook.settings.base",
        {
            "JOBS_LEASE_SECONDS": "15",
            "JOBS_MAX_ATTEMPTS": "2",
            "JOBS_RETRY_BASE_SECONDS": "2",
            "JOBS_RETRY_MAX_SECONDS": "9",
            "JOBS_RESEND_AFTER": "45",
        },
        "-c",
        "import travelbook.settings.base as b; "
        "print(b.JOBS_LEASE_SECONDS, b.JOBS_MAX_ATTEMPTS, b.JOBS_RETRY_BASE_SECONDS, "
        "b.JOBS_RETRY_MAX_SECONDS, b.JOBS_RESEND_AFTER)",
    )
    assert process.last_line(result) == "15 2 2 9 45"


def test_the_handler_of_the_smoke_test_is_registered_where_the_ci_stack_alone_says_so():
    """``JOBS_SMOKE`` is off in every profile: no deployment knows the
    operation of the smoke test. The stack the CI starts turns it on, for its
    worker."""
    assert settings.JOBS_SMOKE is False
    # The start-up of the application reads the configuration: a key it accepts.
    production = {"DJANGO_SECRET_KEY": filler(60), "ALLOWED_HOSTS": "localhost"}
    stack = {**production, "JOBS_SMOKE": "true"}
    setting = "import travelbook.settings.production as p; print(p.JOBS_SMOKE)"
    started = (
        "import django; django.setup(); "
        "from travelbook.jobs import registry; print('smoke' in registry.registered())"
    )
    # A deployment: the setting is off and nothing registers the handler at its start.
    for code in (setting, started):
        result = process.run_process("travelbook.settings.production", production, "-c", code)
        assert process.last_line(result) == "False", code
    # The stack of the CI tells its worker: the setting is on, the handler is registered.
    for code in (setting, started):
        result = process.run_process("travelbook.settings.production", stack, "-c", code)
        assert process.last_line(result) == "True", code


# --- What the start-up refuses -----------------------------------------------------


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("JOBS_LEASE_SECONDS", 0),
        ("JOBS_MAX_ATTEMPTS", 0),
        ("JOBS_RETRY_BASE_SECONDS", -1),
        ("JOBS_RETRY_MAX_SECONDS", 0),
        ("JOBS_RESEND_AFTER", 0),
    ],
)
def test_a_setting_of_the_jobs_is_a_positive_integer(name, value):
    problems = config.validate_settings(SimpleNamespace(**{**vars(valid()), name: value}))
    assert problems[0] == f"{name}: must be at least 1, got {value}"
    if name == "JOBS_RETRY_MAX_SECONDS":
        # A cap of zero is below the base as well: both are said.
        assert problems[1:] == ["JOBS_RETRY_MAX_SECONDS: must not be below JOBS_RETRY_BASE_SECONDS"]
    assert len(problems) == (2 if name == "JOBS_RETRY_MAX_SECONDS" else 1)


def test_the_retry_cap_is_not_below_its_base():
    values = {**vars(valid()), "JOBS_RETRY_MAX_SECONDS": 1}
    assert config.validate_settings(SimpleNamespace(**values)) == [
        "JOBS_RETRY_MAX_SECONDS: must not be below JOBS_RETRY_BASE_SECONDS"
    ]
    values = {**vars(valid()), "JOBS_RETRY_BASE_SECONDS": 2, "JOBS_RETRY_MAX_SECONDS": 2}
    assert config.validate_settings(SimpleNamespace(**values)) == []


def test_the_hard_limit_of_a_task_is_longer_than_the_soft_one():
    values = {**vars(valid()), "CELERY_TASK_SOFT_TIME_LIMIT": 10, "CELERY_TASK_TIME_LIMIT": 10}
    assert config.validate_settings(SimpleNamespace(**values)) == [
        "CELERY_TASK_TIME_LIMIT: must be longer than CELERY_TASK_SOFT_TIME_LIMIT"
    ]
    values = {**vars(valid()), "CELERY_TASK_SOFT_TIME_LIMIT": 10, "CELERY_TASK_TIME_LIMIT": 11}
    assert config.validate_settings(SimpleNamespace(**values)) == []

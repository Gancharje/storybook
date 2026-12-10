"""Shared fixtures: temporary private storage, an existing static root, and
what a test of the records needs: a trip and the records of the handoff's
synthetic example."""

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model

from tests import handoff
from travelbook.core import refs
from travelbook.trips import services

PHRASE = "a passphrase chosen for a test account"


@pytest.fixture
def registry(monkeypatch):
    """A resolver a test registers is gone when the test ends.

    Lane A — PR-04: the application answers for ``asset`` at start-up now. A
    test that registers a resolver for a kind takes the kind over for the time
    of the test — ``refs.register`` would refuse a second owner — and the
    answer of the application is back when the test ends.
    """
    before = dict(refs._resolvers)
    owned = refs.KINDS

    def register(kind, resolver):
        if kind not in owned:
            raise ValueError(f"no such kind of reference: {kind}")
        refs._resolvers[kind] = resolver

    monkeypatch.setattr(refs, "register", register)
    yield refs
    refs._resolvers.clear()
    refs._resolvers.update(before)


@pytest.fixture
def world(registry):
    """The records of the kinds that have no model yet (photos, answers,
    topics), as far as a test lets them exist."""
    known = handoff.Known()
    known.install()
    return known


@pytest.fixture
def trip(db):
    """A trip of a person, in its first revision."""
    user = get_user_model().objects.create_user("owner", password=PHRASE)
    return services.create_trip(user, language="ru", consent=True)


@pytest.fixture(autouse=True)
def private_media(settings, tmp_path):
    """Point private storage at a temporary directory for every test.

    The directory is not created: a test that needs usable storage creates it.
    """
    root = tmp_path / "private-media"
    settings.MEDIA_ROOT_PRIVATE = root
    return root


# The operations whose message is never handed to a worker by itself in a
# test. A boundary of the interview queues the extraction of L4, and the test
# profile delivers at once (``JOBS_EAGER``): the app's registered handler
# would run at every answer that ends a funnel, find no fixture for the
# walked
# interview, and leave a failed extraction and a failed job no test asked
# for. The job row stands as the command left it -- ``queued`` -- and a test
# that wants the road hands the message to a worker itself, as a worker
# process receives it (``runner.execute``, ``tasks.run``).
HELD_BACK = frozenset({"l4"})


@pytest.fixture
def handed_over() -> list[str]:
    """The ids of the jobs of ``HELD_BACK`` that this test's commands queued
    and were not handed to a worker: the messages a worker would receive."""
    return []


@pytest.fixture
def road_at_the_commit() -> None:
    """A test that takes it has the profile's own road: the job of L4 a
    command queues is handed to a worker at the commit, as in production.
    Only a test that registered the handler of ``l4`` takes it -- the app's
    would find no fixture (``HELD_BACK``)."""


@pytest.fixture(autouse=True)
def nothing_of_l4_runs_by_itself(request, monkeypatch, handed_over):
    """``tasks.deliver`` hands a job of ``HELD_BACK`` to ``handed_over``
    instead of a worker; every other job is delivered as the profile says,
    and so is every job of a test that takes ``road_at_the_commit``. Every
    road to a worker goes through ``tasks.deliver`` -- the commit of the
    enqueue, a retry, a resume and the reconciler --, so one place holds
    them all."""
    if "road_at_the_commit" in request.fixturenames:
        return
    from travelbook.jobs import tasks
    from travelbook.jobs.models import Job

    deliver = tasks.deliver

    def deliver_but_hold(job_id: str) -> bool:
        if Job.objects.filter(pk=job_id, operation__in=HELD_BACK).exists():
            handed_over.append(job_id)
            return True
        return deliver(job_id)

    monkeypatch.setattr(tasks, "deliver", deliver_but_hold)


@pytest.fixture(scope="session", autouse=True)
def static_root(tmp_path_factory):
    """WhiteNoise warns at start-up when the configured static root is missing.

    The directory lives in the test's temporary area, not in the checkout, and
    is restored when the session ends.
    """
    original = settings.STATIC_ROOT
    settings.STATIC_ROOT = tmp_path_factory.mktemp("static")
    yield settings.STATIC_ROOT
    settings.STATIC_ROOT = original

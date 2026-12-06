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
def registry():
    """A resolver a test registers is gone when the test ends."""
    before = dict(refs._resolvers)
    if "asset" in before:
        refs.unregister("asset", before["asset"])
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

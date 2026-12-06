"""Shared fixtures: temporary private storage and an existing static root."""

import pytest
from django.conf import settings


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

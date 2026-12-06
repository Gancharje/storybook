"""The custom user model: created at bootstrap so it never has to be replaced."""

import pytest
from django.apps import apps
from django.conf import settings
from django.contrib.auth import authenticate, get_user_model

pytestmark = pytest.mark.django_db

# A throwaway phrase used only inside these tests (thrown away with the database).
SAMPLE_PHRASE = "a phrase for this test only"


def test_the_project_uses_its_own_user_model():
    assert settings.AUTH_USER_MODEL == "accounts.User"
    assert get_user_model() is apps.get_model("accounts", "User")


def test_a_user_is_created_with_an_explicit_passphrase_and_can_authenticate():
    user = get_user_model().objects.create_user("maria", password=SAMPLE_PHRASE)
    assert user.check_password(SAMPLE_PHRASE)
    assert not user.check_password("wrong")
    assert user.is_active and not user.is_staff and not user.is_superuser
    # The stock authentication backend accepts the right phrase and nothing else.
    assert authenticate(username="maria", password=SAMPLE_PHRASE) == user
    assert authenticate(username="maria", password="wrong") is None
    assert authenticate(username="maria", password="") is None


def test_no_account_exists_on_a_fresh_database():
    """No default credential: a fresh database holds no account at all."""
    assert get_user_model().objects.count() == 0
    assert authenticate(username="admin", password="admin") is None

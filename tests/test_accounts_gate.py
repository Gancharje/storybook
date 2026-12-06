"""Accounts: the gate in front of creating one, and the invitation.

The gate is open in a test run (and on a person's own machine) and closed to
an invitation in production. Both are exercised here against PostgreSQL.
"""

import contextlib
import hashlib
import io
import re
import threading
import time
from datetime import timedelta
from pathlib import Path

import psycopg
import pytest
from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.db import IntegrityError, connection, transaction
from django.test import override_settings
from django.utils import timezone

from travelbook.accounts import services
from travelbook.accounts.models import Invite
from travelbook.core.errors import ApiError

# Throwaway phrases for the test accounts (thrown away with the database).
PHRASE = "a passphrase chosen for a test account"
pytestmark = pytest.mark.django_db
User = get_user_model()
INVITE = {"SIGNUP_MODE": "invite"}


def refused(**fields):
    """Sign up and return what the service said, field by field."""
    with pytest.raises(ApiError) as caught:
        services.sign_up(**fields)
    error = caught.value
    assert error.status == 400 and error.code == "invalid"
    return error.details


def test_an_account_is_created_with_the_persons_own_passphrase():
    user = services.sign_up(username="maria", email="Maria@Example.test", password=PHRASE)
    assert User.objects.count() == 1
    assert user == User.objects.first()
    assert user.check_password(PHRASE) and not user.check_password(PHRASE + "!")
    assert user.email == "maria@example.test"
    # An ordinary account: nothing that would open the administration.
    assert user.is_active and not user.is_staff and not user.is_superuser
    assert Invite.objects.count() == 0


def test_a_name_with_spaces_around_it_is_stored_trimmed():
    user = services.sign_up(username="  maria  ", password=PHRASE)
    assert user.username == "maria"


@pytest.mark.parametrize("phrase", ["", "   ", "short", "12345678", "pass" + "word", None, 1234])
def test_a_passphrase_that_fails_the_validators_is_refused(phrase):
    details = refused(username="maria", password=phrase)
    assert details["password"]
    assert User.objects.count() == 0


@pytest.mark.parametrize("name", ["ab", "a" * 151, "with space", "tab\there", "", None, 42])
def test_a_name_outside_the_rules_is_refused(name):
    assert refused(username=name, password=PHRASE)["username"]
    assert User.objects.count() == 0


def test_a_taken_name_is_refused_without_a_second_account():
    services.sign_up(username="maria", password=PHRASE)
    details = refused(username="maria", password=PHRASE + " other words")
    assert details["username"] == ["This name is already taken."]
    assert User.objects.count() == 1


@pytest.mark.parametrize(
    ("username", "email", "phrase"),
    [
        # The name and the address are what a person is most likely to reuse.
        ("lisbontraveller", "", "lisbontraveller"),
        ("lisbontraveller", "", "LisbonTraveller!"),
        ("maria", "maria@example.test", "maria@example.test"),
        ("maria", "maria@example.test", "Maria@Example.test!"),
    ],
)
def test_a_passphrase_that_repeats_the_name_or_the_address_is_refused(username, email, phrase):
    """Django's fourth rule compares with the account itself: it needs the
    name and the address of the account being made, not only the passphrase.

    Each phrase here passes the three other rules (length, common, digits)."""
    assert refused(username=username, email=email, password=phrase)["password"]
    assert User.objects.count() == 0


def test_a_passphrase_that_merely_contains_a_short_name_is_accepted():
    # Five letters of the name inside a longer, different passphrase is no likeness.
    assert services.sign_up(username="maria", password=f"around-{PHRASE}").check_password(
        f"around-{PHRASE}"
    )


def test_a_malformed_address_is_refused_and_a_blank_one_accepted():
    assert refused(username="maria", email="not-an-address", password=PHRASE)["email"]
    assert services.sign_up(username="maria", email="  ", password=PHRASE).email == ""


def long_address(length):
    """An address of exactly ``length`` characters, valid but for its length."""
    head = "a" * 64 + "@"
    left = length - len(head) - len("com")
    labels = []
    while left > 0:
        take = min(30, left - 1)
        if left - take - 1 == 1:  # one character cannot be a label and its dot
            take -= 1
        labels.append("b" * take)
        left -= take + 1
    return head + ".".join([*labels, "com"])


def test_an_address_longer_than_the_record_holds_is_refused_not_a_failure():
    """The validator of Django takes up to 320 characters; the record holds
    254. What does not fit is refused on the field, before any insert."""
    too_long = long_address(services.EMAIL_MAX_LENGTH + 1)
    assert len(too_long) == 255
    assert refused(username="maria", email=too_long, password=PHRASE)["email"] == [
        "Enter a valid address of at most 254 characters, or leave the field empty."
    ]
    assert User.objects.count() == 0
    # The longest that fits is kept.
    fits = long_address(services.EMAIL_MAX_LENGTH)
    assert len(fits) == 254
    assert services.sign_up(username="maria", email=fits, password=PHRASE).email == fits


def test_every_problem_is_named_in_one_answer():
    details = refused(username="x", email="nope", password="short")
    assert set(details) == {"username", "email", "password"}


@override_settings(**INVITE)
def test_with_the_gate_closed_an_invitation_is_required():
    details = refused(username="maria", password=PHRASE)
    assert details["invite_code"] == ["An invitation is required to create an account."]
    assert refused(username="maria", password=PHRASE, invite_code="   ")["invite_code"]
    assert User.objects.count() == 0


@override_settings(**INVITE)
def test_an_unknown_invitation_is_refused():
    details = refused(username="maria", password=PHRASE, invite_code="not-a-real-code")
    assert details["invite_code"] == ["This invitation is not valid."]
    assert User.objects.count() == 0


def test_nothing_in_the_application_makes_an_account_outside_the_sign_up():
    """The gate holds because no request can reach another way to an account:
    the sign-up service is the only code of the application that asks the
    user model for one. Django's own management commands are not code of the
    application; they run on the server."""
    package = Path(__file__).resolve().parents[1] / "travelbook"
    asking = re.compile(r"\.(create_user|create_superuser)\(")
    callers = [
        path.relative_to(package).as_posix()
        for path in sorted(package.rglob("*.py"))
        if asking.search(path.read_text(encoding="utf-8"))
    ]
    assert callers == ["accounts/services.py"]


@override_settings(**INVITE)
def test_an_invitation_makes_one_account_and_is_then_spent():
    code = services.issue_invite()
    invite = Invite.objects.get()
    assert invite.code_hash == hashlib.sha256(code.encode()).hexdigest()
    # The code itself is nowhere in the record.
    assert code not in " ".join(str(value) for value in invite.__dict__.values())

    user = services.sign_up(username="maria", password=PHRASE, invite_code=f"  {code} ")
    invite.refresh_from_db()
    assert invite.used_at is not None and invite.used_by == user
    assert User.objects.count() == 1

    details = refused(username="peter", password=PHRASE, invite_code=code)
    assert details["invite_code"] == ["This invitation is not valid."]
    assert User.objects.count() == 1


def test_with_the_gate_open_a_code_is_neither_needed_nor_spent():
    code = services.issue_invite()
    services.sign_up(username="maria", password=PHRASE, invite_code=code)
    # A code that is not needed is not looked at either.
    services.sign_up(username="peter", password=PHRASE, invite_code="anything")
    invite = Invite.objects.get()
    assert invite.used_at is None and invite.used_by is None
    assert User.objects.count() == 2


@override_settings(**INVITE)
def test_an_expired_invitation_is_refused():
    code = services.issue_invite(days=3)
    Invite.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    assert refused(username="maria", password=PHRASE, invite_code=code)["invite_code"]
    assert User.objects.count() == 0


@override_settings(**INVITE)
def test_an_invitation_is_not_spent_by_a_sign_up_that_is_refused_after_taking_it():
    """The invitation is locked first, then the account is made. When that
    fails — a name that is taken — the invitation is still unused."""
    User.objects.create_user("maria", password=PHRASE)
    code = services.issue_invite()
    details = refused(username="maria", password=PHRASE, invite_code=code)
    assert details["username"] == ["This name is already taken."]
    invite = Invite.objects.get()
    assert invite.used_at is None and invite.used_by is None

    # The same code still makes the account it was meant for.
    peter = services.sign_up(username="peter", password=PHRASE, invite_code=code)
    invite.refresh_from_db()
    assert invite.used_by == peter and User.objects.count() == 2


@override_settings(**INVITE)
def test_a_code_that_cannot_be_encoded_is_refused_like_any_other_unknown_code():
    """A lone surrogate passes JSON decoding; it cannot be hashed as UTF-8."""
    for code in ("x\ud800y", "\udfff"):
        assert refused(username="maria", password=PHRASE, invite_code=code)["invite_code"] == [
            "This invitation is not valid."
        ]
    assert User.objects.count() == 0


def test_an_invitation_needs_a_positive_number_of_days():
    for days in (0, -1):
        with pytest.raises(ValueError):
            services.issue_invite(days=days)
    assert Invite.objects.count() == 0


def test_the_command_refuses_a_number_of_days_that_is_not_positive():
    with pytest.raises(CommandError) as caught:
        call_command("createinvite", days=0, stdout=io.StringIO(), stderr=io.StringIO())
    assert "a positive number of days" in str(caught.value)
    assert Invite.objects.count() == 0


def test_the_command_prints_a_code_once_and_stores_only_its_hash():
    out = io.StringIO()
    call_command("createinvite", stdout=out, stderr=io.StringIO())
    code = out.getvalue().strip()
    assert len(code) >= 40
    invite = Invite.objects.get()
    assert invite.code_hash == hashlib.sha256(code.encode()).hexdigest()
    assert invite.created_by is None
    assert invite.expires_at > timezone.now() + timedelta(days=13)
    # The record of the invitation, as Django shows it, holds no code either.
    assert str(invite) == f"Invite {invite.id} (unused)"


@pytest.mark.django_db(transaction=True)
def test_one_invitation_makes_one_account_when_two_sign_up_at_the_same_moment():
    """Two requests with the same code at once: the row lock lets one through."""
    code = services.issue_invite()
    outcome = {}
    both_here = threading.Barrier(2)

    def attempt(name):
        try:
            both_here.wait(timeout=30)
            outcome[name] = services.sign_up(username=name, password=PHRASE, invite_code=code)
        except ApiError:
            outcome[name] = None
        finally:
            # Each thread has its own connection; the test's teardown needs them closed.
            connection.close()

    with override_settings(**INVITE):
        first = threading.Thread(target=attempt, args=("first",))
        second = threading.Thread(target=attempt, args=("second",))
        first.start()
        second.start()
        first.join(60)
        second.join(60)

    assert not first.is_alive() and not second.is_alive()
    created = [user for user in outcome.values() if user is not None]
    assert len(created) == 1, outcome
    assert User.objects.count() == 1
    invite = Invite.objects.get()
    assert invite.used_by == created[0]


# Whether any other session of this database is waiting for a lock right now.
WAITING_FOR_A_LOCK = (
    "select exists(select 1 from pg_stat_activity "
    "where wait_event_type = 'Lock' and backend_type = 'client backend' "
    "and datname = current_database() and pid <> pg_backend_pid())"
)


@pytest.mark.django_db(transaction=True)
def test_a_sign_up_waits_while_another_holds_the_invitation_and_finds_it_spent():
    """The same, with the order forced: one sign-up keeps its transaction open
    on the invitation, the other waits for it on a lock of the database and
    then finds it spent."""
    code = services.issue_invite()
    outcome = {}

    def attempt():
        try:
            outcome["user"] = services.sign_up(username="second", password=PHRASE, invite_code=code)
        except ApiError as error:
            outcome["refused"] = error.details
        finally:
            # Each thread has its own connection; the test's teardown needs it closed.
            connection.close()

    # Asked through a connection of its own: inside a transaction that began
    # earlier, pg_stat_activity does not list a session that started later.
    # (The context manager of psycopg closes no connection: ``closing`` does.)
    #
    # The mode is read when the second sign-up runs, so it stays closed until
    # that one is over, whatever a slow machine makes of the time.
    watcher = psycopg.connect(**connection.get_connection_params(), autocommit=True)
    with contextlib.closing(watcher), override_settings(**INVITE):
        other = threading.Thread(target=attempt)
        try:
            with transaction.atomic():
                # The first sign-up has not committed yet: it still holds the
                # invitation.
                services.sign_up(username="first", password=PHRASE, invite_code=code)
                other.start()
                deadline = time.monotonic() + 60
                while not watcher.execute(WAITING_FOR_A_LOCK).fetchone()[0]:
                    assert other.is_alive() and time.monotonic() < deadline, (
                        "the second sign-up did not wait for the first",
                        outcome,
                    )
                    time.sleep(0.05)
        finally:
            # Committed, or rolled back after a failure: the thread ends.
            if other.ident is not None:
                other.join(60)
    assert not other.is_alive()
    assert outcome == {"refused": {"invite_code": ["This invitation is not valid."]}}
    assert [user.username for user in User.objects.all()] == ["first"]


def test_the_record_cannot_say_used_without_saying_by_whom():
    user = User.objects.create_user("maria", password=PHRASE)
    invite = Invite.objects.create(code_hash="0" * 64, expires_at=timezone.now())
    with pytest.raises(IntegrityError), transaction.atomic():
        Invite.objects.filter(pk=invite.pk).update(used_at=timezone.now())
    with pytest.raises(IntegrityError), transaction.atomic():
        Invite.objects.create(code_hash="1" * 64, expires_at=timezone.now(), used_by=user)

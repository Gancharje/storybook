"""Abuse protection (PR-30): the throttle in front of signing in and signing
up, and the quota of trips one account may hold.

The limits are the product's, not a test's: they are the constants of
``accounts.services`` and ``trips.rules``, and every test reads them from
there. What is proved: an account that is hammered with wrong passphrases
stops answering after the limit and answers again when the window has passed;
a successful sign-in forgets the failures; the sign-up gate refuses one name
that is hammered and the whole page when refused sign-ups pile up (the
invitation code cannot be guessed a million times); the quota of trips holds
when two requests create at the same moment; and what another account does is
untouched.
"""

import threading
from datetime import timedelta

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client
from django.utils import timezone

from travelbook.accounts import models as accounts_models
from travelbook.accounts import services as accounts
from travelbook.trips import rules, services
from travelbook.trips.models import Trip

pytestmark = pytest.mark.django_db

PHRASE = "a passphrase chosen for a test account"
User = get_user_model()

THROTTLED = {
    "code": "throttled",
    "retryable": True,
}


def minutes(n: int) -> timedelta:
    return timedelta(minutes=n)


# --- The throttle in front of signing in -------------------------------------------


def failures(kind, identity) -> int:
    return accounts_models.Attempt.objects.filter(kind=kind, identity=identity).count()


def test_a_name_hammered_with_wrong_passphrases_stops_answering_and_then_answers_again():
    User.objects.create_user("maria", password=PHRASE)
    for _ in range(accounts.SIGN_IN_FAILURES_LIMIT):
        accounts.record_sign_in_failure("maria")
    assert accounts.sign_in_throttled("maria")
    # The window is the product's word: the same name is welcome again once it
    # has passed, without anybody clearing anything.
    later = timezone.now() + accounts.SIGN_IN_FAILURE_WINDOW + timedelta(seconds=1)
    assert not accounts.sign_in_throttled("maria", now=later)


def test_the_window_and_the_limit_are_the_products_not_a_tests():
    assert accounts.SIGN_IN_FAILURES_LIMIT >= 1
    assert timedelta(seconds=0) < accounts.SIGN_IN_FAILURE_WINDOW
    assert accounts.SIGN_UP_FAILURES_LIMIT >= 1
    assert accounts.SIGN_UP_GLOBAL_FAILURES_LIMIT > accounts.SIGN_UP_FAILURES_LIMIT
    assert timedelta(seconds=0) < accounts.SIGN_UP_FAILURE_WINDOW


def test_a_name_asked_less_often_than_the_limit_answers():
    for _ in range(accounts.SIGN_IN_FAILURES_LIMIT - 1):
        accounts.record_sign_in_failure("maria")
    assert not accounts.sign_in_throttled("maria")


def test_another_name_is_never_held_for_one_names_failures():
    for _ in range(accounts.SIGN_IN_FAILURES_LIMIT):
        accounts.record_sign_in_failure("maria")
    assert not accounts.sign_in_throttled("peter")


def test_the_name_is_read_the_same_however_it_is_written():
    """Case and space around the name make one name; a character inside it is
    another name, and its failures count for itself alone."""
    for attempt in range(accounts.SIGN_IN_FAILURES_LIMIT):
        around = " " * attempt
        accounts.record_sign_in_failure(f"{around}MaRiA{around} ")
    assert accounts.sign_in_throttled("maria")
    assert accounts.sign_in_throttled("MARIA")
    # One row per attempt, all under the one name the throttle keeps.
    assert failures("sign_in", "maria") == accounts.SIGN_IN_FAILURES_LIMIT
    assert accounts_models.Attempt.objects.exclude(identity="maria").count() == 0
    accounts.record_sign_in_failure("maria!")
    assert not accounts.sign_in_throttled("maria!")


def test_a_successful_sign_in_forges_the_failures():
    accounts.record_sign_in_failure("maria")
    accounts.clear_sign_in_failures("maria")
    assert not accounts.sign_in_throttled("maria")
    assert failures("sign_in", "maria") == 0


def test_what_is_kept_of_an_attempt_is_the_name_the_hashed_address_and_the_moment():
    """The address a refusal came from is kept as a salted hash alone: the
    clear text appears nowhere in the table, and the hash is not the address
    read again."""
    address = "203.0.113.7"
    accounts.record_sign_in_failure("maria", address=address)
    (row,) = accounts_models.Attempt.objects.all()
    assert row.kind == "sign_in" and row.identity == "maria"
    assert row.created_at is not None
    assert row.address_hash != "" and len(row.address_hash) == 64
    assert address not in row.address_hash
    assert address not in str(list(accounts_models.Attempt.objects.values()))
    # The salt is the deployment's: the same address hashes the same way, and
    # a refusal from another address keeps another hash.
    accounts.record_sign_in_failure("maria", address=address)
    accounts.record_sign_in_failure("maria", address="203.0.113.8")
    hashes = {row.address_hash for row in accounts_models.Attempt.objects.all()}
    assert len(hashes) == 2


# --- The hold is the name and the address together (PR-30, second round) ------------


def test_failures_from_one_address_do_not_hold_the_name_from_another():
    """A third party from one address cannot lock the name out from another:
    the hold counts the failures of the name from the address that made them,
    and the right passphrase from another address signs in."""
    for _ in range(accounts.SIGN_IN_FAILURES_LIMIT):
        accounts.record_sign_in_failure("maria", address="203.0.113.7")
    assert accounts.sign_in_throttled("maria", address="203.0.113.7")
    assert not accounts.sign_in_throttled("maria", address="203.0.113.8")
    assert not accounts.sign_in_throttled("maria")


def test_a_name_refused_from_many_addresses_is_held_for_every_address():
    """The name alone has a much higher bound: a distributed guess past it
    holds the name whatever address the next attempt brings."""
    for number in range(accounts.SIGN_IN_NAME_FAILURES_LIMIT):
        accounts.record_sign_in_failure("maria", address=f"203.0.113.{number}")
    assert accounts.sign_in_throttled("maria", address="203.0.113.200")


def test_the_hold_tells_how_long_it_still_has():
    """A held answer carries ``Retry-After`` — the seconds of the wait — and
    the sentence names the minutes."""
    User.objects.create_user("maria", password=PHRASE)
    client = Client()
    for _ in range(accounts.SIGN_IN_FAILURES_LIMIT):
        assert sign_in(client, "maria", "a wrong passphrase").status_code == 200
    held = sign_in(client, "maria", "a wrong passphrase")
    assert held.status_code == 429
    seconds = int(held["Retry-After"])
    assert 0 < seconds <= accounts.SIGN_IN_FAILURE_WINDOW.total_seconds()
    # The sentence the answer was built with: the minutes the wait names are
    # the minutes the header counts.
    assert accounts.throttle_message(timedelta(seconds=seconds)) in held.content.decode()


def test_the_global_sign_up_hold_tells_how_long_it_still_has():
    """The page's own hold, too: the answer carries ``Retry-After`` and the
    sentence names the minutes."""
    client = Client()
    client.get("/accounts/signup/")
    token = client.cookies[settings.CSRF_COOKIE_NAME].value
    for number in range(accounts.SIGN_UP_GLOBAL_FAILURES_LIMIT):
        accounts.record_sign_up_failure(f"name-{number}", address="203.0.113.7")
    held = client.post(
        "/accounts/signup/",
        {
            "username": "a-name-nobody-tried",
            "password": "a passphrase the person chose themselves",
            "csrfmiddlewaretoken": token,
        },
        REMOTE_ADDR="203.0.113.7",
    )
    assert held.status_code == 429
    assert int(held["Retry-After"]) > 0
    assert "minutes" in held.content.decode()


def test_a_hold_from_one_address_does_not_refuse_the_right_passphrase_from_another():
    User.objects.create_user("maria", password=PHRASE)
    attacker = Client()
    for _ in range(accounts.SIGN_IN_FAILURES_LIMIT):
        assert (
            sign_in(attacker, "maria", "a wrong passphrase", address="203.0.113.7").status_code
            == 200
        )
    held_again = sign_in(attacker, "maria", "a wrong passphrase", address="203.0.113.7")
    assert held_again.status_code == 429
    # The person, from another address: the right passphrase signs in.
    person = Client()
    assert sign_in(person, "maria", PHRASE, address="203.0.113.8").status_code == 302
    assert "_auth_user_id" in person.session


def test_the_release_command_lets_a_name_sign_in_again():
    User.objects.create_user("maria", password=PHRASE)
    address = "203.0.113.7"
    for _ in range(accounts.SIGN_IN_FAILURES_LIMIT):
        accounts.record_sign_in_failure("maria", address=address)
    assert accounts.sign_in_throttled("maria", address=address)
    call_command("release_signin", "MARIA")
    assert not accounts.sign_in_throttled("maria", address=address)
    client = Client()
    assert sign_in(client, "maria", PHRASE).status_code == 302


# --- The rows the window cannot count any more --------------------------------------


def test_the_rows_older_than_the_window_go_at_the_next_write():
    """The table stays as small as the window is: when the next refusal is
    written, the rows the window cannot count any more are taken away."""
    stale = accounts_models.Attempt.objects.create(
        kind=accounts_models.Attempt.Kind.SIGN_IN, identity="maria"
    )
    accounts_models.Attempt.objects.filter(pk=stale.pk).update(
        created_at=timezone.now() - accounts.SIGN_IN_FAILURE_WINDOW - timedelta(seconds=1)
    )
    accounts.record_sign_in_failure("maria", address="203.0.113.7")
    kept = accounts_models.Attempt.objects.filter(identity="maria")
    assert kept.count() == 1
    assert kept.get().address_hash != ""  # the new refusal alone


# --- The throttle in front of signing up -------------------------------------------


def test_a_name_whose_sign_ups_are_refused_again_and_again_is_held():
    for _ in range(accounts.SIGN_UP_FAILURES_LIMIT):
        accounts.record_sign_up_failure("take-this-name")
    assert accounts.sign_up_throttled("take-this-name")
    assert not accounts.sign_up_throttled("another-name")
    later = timezone.now() + accounts.SIGN_UP_FAILURE_WINDOW + timedelta(seconds=1)
    assert not accounts.sign_up_throttled("take-this-name", now=later)


def test_the_sign_up_page_holds_when_refused_sign_ups_pile_up():
    """The invitation code is 256 bits: the throttle exists so that it cannot
    be guessed a million times. When refusals pile up over every name, the
    page refuses the next attempt whatever name it brings."""
    for number in range(accounts.SIGN_UP_GLOBAL_FAILURES_LIMIT):
        accounts.record_sign_up_failure(f"name-{number}")
    assert accounts.sign_up_throttled("a-name-nobody-tried-before")


def test_nothing_of_the_throttle_reaches_a_request_that_is_not_a_post():
    client = Client()
    assert client.get("/accounts/signup/").status_code == 200
    for number in range(accounts.SIGN_UP_GLOBAL_FAILURES_LIMIT):
        accounts.record_sign_up_failure(f"name-{number}")
    # The page is still drawn: only making an account is refused.
    assert client.get("/accounts/signup/").status_code == 200


# --- The throttle as the pages answer -----------------------------------------------


def sign_in(client, username, password, address=None):
    client.get("/accounts/login/")
    token = client.cookies[settings.CSRF_COOKIE_NAME].value
    extra = {} if address is None else {"REMOTE_ADDR": address}
    return client.post(
        "/accounts/login/",
        {"username": username, "password": password, "csrfmiddlewaretoken": token},
        **extra,
    )


def test_the_sign_in_page_refuses_after_the_failed_attempts():
    User.objects.create_user("maria", password=PHRASE)
    client = Client()
    for _ in range(accounts.SIGN_IN_FAILURES_LIMIT):
        response = sign_in(client, "maria", "a wrong passphrase")
        assert response.status_code == 200
    held = sign_in(client, "maria", "a wrong passphrase")
    assert held.status_code == 429
    assert (
        accounts.throttle_message(timedelta(seconds=int(held["Retry-After"])))
        in held.content.decode()
    )
    # Even the right passphrase waits for the window: the limit is what holds.
    assert sign_in(client, "maria", PHRASE).status_code == 429
    # And nobody is signed in: the session holds no account.
    assert "_auth_user_id" not in client.session


def test_the_sign_in_page_remembers_nothing_when_the_passphrase_was_right():
    User.objects.create_user("maria", password=PHRASE)
    client = Client()
    for _ in range(accounts.SIGN_IN_FAILURES_LIMIT - 1):
        assert sign_in(client, "maria", "a wrong passphrase").status_code == 200
    assert failures("sign_in", "maria") == accounts.SIGN_IN_FAILURES_LIMIT - 1
    assert sign_in(client, "maria", PHRASE).status_code == 302
    assert failures("sign_in", "maria") == 0


def test_the_sign_in_page_of_another_name_is_untouched():
    User.objects.create_user("maria", password=PHRASE)
    User.objects.create_user("peter", password=PHRASE)
    client = Client()
    for _ in range(accounts.SIGN_IN_FAILURES_LIMIT):
        sign_in(client, "maria", "a wrong passphrase")
    assert sign_in(client, "peter", "a wrong passphrase").status_code == 200


def test_the_sign_up_page_says_the_throttle_and_makes_no_account():
    """A valid form that the service refuses — the name is taken — is one
    failure; the attempt after the limit is refused by the page before the
    service is asked, and no account exists beyond the one taken name."""
    User.objects.create_user("taken", password=PHRASE)
    client = Client()
    client.get("/accounts/signup/")
    token = client.cookies[settings.CSRF_COOKIE_NAME].value

    def attempt():
        return client.post(
            "/accounts/signup/",
            {
                "username": "taken",
                "password": "a passphrase the person chose themselves",
                "csrfmiddlewaretoken": token,
            },
        )

    for _ in range(accounts.SIGN_UP_FAILURES_LIMIT):
        assert attempt().status_code == 200
    refused = attempt()
    assert refused.status_code == 429
    assert (
        accounts.throttle_message(timedelta(seconds=int(refused["Retry-After"])))
        in refused.content.decode()
    )
    assert User.objects.count() == 1


def test_a_sign_up_that_is_accepted_keeps_the_throttle_quiet():
    client = Client()
    client.get("/accounts/signup/")
    token = client.cookies[settings.CSRF_COOKIE_NAME].value
    response = client.post(
        "/accounts/signup/",
        {
            "username": "fresh",
            "password": "a passphrase the person chose for once",
            "csrfmiddlewaretoken": token,
        },
    )
    assert response.status_code == 302
    assert failures("sign_up", "fresh") == 0


# --- The quota of trips one account may hold -----------------------------------------


def fill(user, count) -> list[Trip]:
    return [services.create_trip(user, language="en", consent=True) for _ in range(count)]


def test_an_account_holds_at_most_its_trips_and_the_limit_is_the_products():
    maria = User.objects.create_user("maria", password=PHRASE)
    fill(maria, rules.TRIPS_PER_OWNER)
    with pytest.raises(services.ApiError) as caught:
        services.create_trip(maria, language="en", consent=True)
    error = caught.value
    assert (error.status, error.code) == (429, "throttled")
    assert Trip.objects.filter(owner=maria).count() == rules.TRIPS_PER_OWNER


def test_the_quota_counts_the_trips_that_are_not_deleted():
    maria = User.objects.create_user("maria", password=PHRASE)
    trips = fill(maria, rules.TRIPS_PER_OWNER)
    # A trip removed the way the product removes one (its row stays, its flag
    # says deleted) frees the place.
    Trip.objects.filter(pk=trips[0].pk).update(active=False, deleted_at=timezone.now())
    services.create_trip(maria, language="en", consent=True)  # the freed place is taken
    assert Trip.objects.filter(owner=maria, active=True).count() == rules.TRIPS_PER_OWNER


def test_another_account_is_never_held_for_one_accounts_quota():
    maria = User.objects.create_user("maria", password=PHRASE)
    peter = User.objects.create_user("peter", password=PHRASE)
    fill(maria, rules.TRIPS_PER_OWNER)
    trip = services.create_trip(peter, language="en", consent=True)
    assert trip.owner_id == peter.pk


@pytest.mark.django_db(transaction=True)
def test_two_requests_of_one_account_at_once_cannot_pass_the_quota_together():
    """The check and the insert are one step under the account's row lock: of
    two requests that arrive with one place left, one makes the trip and the
    other is refused. The race is run five times, with an account of its own
    each: a single race can pass by the scheduling of two short transactions
    alone, and the lock is what makes the answer certain."""
    for round_number in range(5):
        maria = User.objects.create_user(f"maria-{round_number}", password=PHRASE)
        fill(maria, rules.TRIPS_PER_OWNER - 1)
        barrier = threading.Barrier(2)
        outcomes: list = [None, None]

        def create(index: int, maria=maria, barrier=barrier, outcomes=outcomes) -> None:
            from django.db import connection

            try:
                barrier.wait(timeout=30)
                outcomes[index] = services.create_trip(maria, language="en", consent=True)
            except Exception as error:  # what a thread raised is what the test reads
                outcomes[index] = error
            finally:
                connection.close()

        threads = [threading.Thread(target=create, args=(index,)) for index in (0, 1)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        made = [item for item in outcomes if isinstance(item, Trip)]
        refused = [item for item in outcomes if isinstance(item, services.ApiError)]
        assert len(made) == 1 and len(refused) == 1, [repr(item) for item in outcomes]
        assert (refused[0].status, refused[0].code) == (429, "throttled")
        assert Trip.objects.filter(owner=maria, active=True).count() == rules.TRIPS_PER_OWNER


def test_the_quota_answers_through_the_api_in_the_one_error_shape():
    maria = User.objects.create_user("maria", password=PHRASE)
    fill(maria, rules.TRIPS_PER_OWNER)
    client = Client()
    client.force_login(maria)
    client.get("/api/v1/trips")
    token = client.cookies[settings.CSRF_COOKIE_NAME].value
    response = client.post(
        "/api/v1/trips",
        data='{"language": "en", "consent": true}',
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token,
    )
    assert response.status_code == 429
    body = response.json()
    assert (body["code"], body["retryable"]) == ("throttled", True)
    assert body["message"] == services.TRIPS_QUOTA_MESSAGE.format(limit=rules.TRIPS_PER_OWNER)
    assert response["Cache-Control"] == "private, no-store"

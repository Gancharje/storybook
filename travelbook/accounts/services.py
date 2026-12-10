"""Accounts: the gate in front of creating one, and the invitation.

The gate is a property of the profile, not of a request: ``SIGNUP_MODE`` is
``open`` where a person works on their own machine and ``invite`` in
production, where hosted processing is for invited testers only (spec/06,
spec/08). Every entry point a request can reach — the sign-up page now, an
endpoint later — goes through ``sign_up``; none can go around the gate. The
management commands of Django itself (``createsuperuser``,
``changepassword``) remain what they are in every Django project: the
operator's, on the server, and reachable by no request.

An invitation is a random code shown once and stored only as its hash. It is
redeemed under a row lock, so two sign-ups presenting the same code at the
same moment produce one account, not two.
"""

from __future__ import annotations

import hashlib
import math
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError
from django.core.validators import EmailValidator
from django.db import IntegrityError, transaction
from django.utils import timezone

from travelbook.accounts.models import Attempt, Invite
from travelbook.core.errors import invalid

# 256 bits, url-safe.
INVITE_CODE_BYTES = 32
MIN_USERNAME_LENGTH = 3
MAX_USERNAME_LENGTH = 150
# What the record holds. The validator of Django alone would take up to 320
# characters, and the insert would then fail.
EMAIL_MAX_LENGTH = 254
SIGNUP_MESSAGE = "The account could not be created."
_INVITE_REQUIRED = "An invitation is required to create an account."
# One sentence for an unknown, a used and an expired code alike.
_INVITE_REFUSED = "This invitation is not valid."
_USERNAME_HELP = f"Use {MIN_USERNAME_LENGTH} to {MAX_USERNAME_LENGTH} letters, digits or @/./+/-/_."
_EMAIL_HELP = (
    f"Enter a valid address of at most {EMAIL_MAX_LENGTH} characters, or leave the field empty."
)

_USERNAME = UnicodeUsernameValidator()
_EMAIL = EmailValidator()

# --- The throttle (PR-30) ----------------------------------------------------------
# The limits of what the pages accept: refused attempts to sign in or to sign
# up are counted over a window, and past the limit the next attempt waits for
# it to pass. They are the product's numbers, not a setting of an environment:
# the deployment cannot open them, and a test reads them from here.
#
# Signing in: a name that is asked for with a wrong passphrase again and again
# is held for the window. A name that is held cannot be signed into even with
# the right passphrase — that is the point; a successful sign-in forgets the
# failures at once. The count is the name AND the address the attempt came
# from (PR-30, second round): one address cannot hold a name out from another.
# A name refused from many addresses has its own, much higher bound, so that
# a guess spread over addresses still holds.
SIGN_IN_FAILURES_LIMIT = 5
SIGN_IN_NAME_FAILURES_LIMIT = 50
SIGN_IN_FAILURE_WINDOW = timedelta(minutes=15)
# Signing up: one name whose sign-up the service refuses again and again is
# held for its window — the name and the address together, with a much higher
# bound for the name over every address; and the refusals of every name
# together are counted too, past a wider bound. That last count is what keeps
# an invitation code from being guessed: a code is 256 bits, so the only way
# to try many of them is many refused sign-ups, and the page stops answering
# long before a million of them.
SIGN_UP_FAILURES_LIMIT = 10
SIGN_UP_NAME_FAILURES_LIMIT = 50
SIGN_UP_FAILURE_WINDOW = timedelta(hours=1)
SIGN_UP_GLOBAL_FAILURES_LIMIT = 200
THROTTLE_MESSAGE = "Too many attempts. Try again in {minutes} minutes."


def _identity(value) -> str:
    """The name an attempt was made under, as the throttle reads it: trimmed,
    lower cased, and never longer than the record holds."""
    if not isinstance(value, str):
        return ""
    return value.strip().lower()[:EMAIL_MAX_LENGTH]


def _address_hash(address) -> str:
    """The client address as the throttle keeps it: salted with the
    deployment's key and hashed — the address itself is never stored, as the
    invitation's code is never stored. An address that was not given hashes
    to the empty string: those attempts count with the attempts of no
    address."""
    if not isinstance(address, str) or not address.strip():
        return ""
    salted = f"travelbook.throttle.address:{settings.SECRET_KEY}:{address.strip()}"
    return hashlib.sha256(salted.encode("utf-8")).hexdigest()


def _held_for(
    kind,
    identity,
    *,
    limit,
    window,
    address_hash: str | None = None,
    now=None,
    every_name=False,
) -> timedelta | None:
    """How long the counted rows still hold: the count falls below the limit
    when the oldest row that keeps it above leaves the window. ``None`` when
    the count is below the limit already. ``address_hash`` of ``None`` does
    not read the address: the rows of every address count together."""
    moment = timezone.now() if now is None else now
    rows = Attempt.objects.filter(kind=kind, created_at__gt=moment - window)
    if not every_name:
        rows = rows.filter(identity=identity)
        if address_hash is not None:
            rows = rows.filter(address_hash=address_hash)
    moments = sorted(rows.values_list("created_at", flat=True))
    if len(moments) < limit:
        return None
    return moments[len(moments) - limit] + window - moment


def _write_refusal(kind, identity, *, window, now=None, address=None) -> None:
    moment = timezone.now() if now is None else now
    Attempt.objects.bulk_create(
        [Attempt(kind=kind, identity=identity, address_hash=_address_hash(address))]
    )
    # What the window cannot count any more is taken away when the next
    # failure is written, so that the table stays as small as the window is.
    Attempt.objects.filter(kind=kind, created_at__lt=moment - window).delete()


def sign_in_hold(identity, *, address=None, now=None) -> timedelta | None:
    """How long attempts to sign in under the name are held: the failures of
    the name from the address given hold it past the limit; the failures of
    the name from every address hold it past the much higher bound. The
    longest of the holds is the answer; ``None`` when nothing holds. An empty
    identity is never held — there is no name to hold."""
    identity = _identity(identity)
    if not identity:
        return None
    moment = timezone.now() if now is None else now
    holds = (
        _held_for(
            Attempt.Kind.SIGN_IN,
            identity,
            limit=SIGN_IN_FAILURES_LIMIT,
            window=SIGN_IN_FAILURE_WINDOW,
            address_hash=_address_hash(address),
            now=moment,
        ),
        _held_for(
            Attempt.Kind.SIGN_IN,
            identity,
            limit=SIGN_IN_NAME_FAILURES_LIMIT,
            window=SIGN_IN_FAILURE_WINDOW,
            now=moment,
        ),
    )
    held = [hold for hold in holds if hold is not None]
    return max(held) if held else None


def sign_in_throttled(identity, *, address=None, now=None) -> bool:
    """Whether the name is held: it was refused too many times inside the
    window, from the address given or from addresses enough of them."""
    return sign_in_hold(identity, address=address, now=now) is not None


def record_sign_in_failure(identity, *, address=None, now=None) -> None:
    """One more refused attempt to sign in under the name, from the address."""
    identity = _identity(identity)
    if not identity:
        return
    _write_refusal(
        Attempt.Kind.SIGN_IN, identity, window=SIGN_IN_FAILURE_WINDOW, now=now, address=address
    )


def release_sign_in(identity) -> int:
    """The operator's way out (PR-30): a name the throttle holds is released
    by taking its refused attempts away. Answers how many rows went."""
    identity = _identity(identity)
    if not identity:
        return 0
    deleted, _per_row = Attempt.objects.filter(
        kind=Attempt.Kind.SIGN_IN, identity=identity
    ).delete()
    return deleted


def clear_sign_in_failures(identity) -> None:
    """The name signed in: whatever it failed before is forgotten."""
    identity = _identity(identity)
    if identity:
        Attempt.objects.filter(kind=Attempt.Kind.SIGN_IN, identity=identity).delete()


def sign_up_hold(identity, *, address=None, now=None) -> timedelta | None:
    """How long making an account is refused: the page itself is held when
    the refusals of every name together are past the page's bound; a name
    whose sign-ups are refused is held — the name and the address together,
    and the name over every address at a much higher bound. The longest of
    the holds is the answer; ``None`` when nothing holds."""
    identity = _identity(identity)
    moment = timezone.now() if now is None else now
    holds = [
        _held_for(
            Attempt.Kind.SIGN_UP,
            "",
            limit=SIGN_UP_GLOBAL_FAILURES_LIMIT,
            window=SIGN_UP_FAILURE_WINDOW,
            now=moment,
            every_name=True,
        )
    ]
    if identity:
        holds.append(
            _held_for(
                Attempt.Kind.SIGN_UP,
                identity,
                limit=SIGN_UP_FAILURES_LIMIT,
                window=SIGN_UP_FAILURE_WINDOW,
                address_hash=_address_hash(address),
                now=moment,
            )
        )
        holds.append(
            _held_for(
                Attempt.Kind.SIGN_UP,
                identity,
                limit=SIGN_UP_NAME_FAILURES_LIMIT,
                window=SIGN_UP_FAILURE_WINDOW,
                now=moment,
            )
        )
    held = [hold for hold in holds if hold is not None]
    return max(held) if held else None


def sign_up_throttled(identity, *, address=None, now=None) -> bool:
    """Whether making an account is refused for now."""
    return sign_up_hold(identity, address=address, now=now) is not None


def record_sign_up_failure(identity, *, address=None, now=None) -> None:
    """One more sign-up the service refused, under this name, from the
    address, and on the page's own count."""
    identity = _identity(identity)
    _write_refusal(
        Attempt.Kind.SIGN_UP, identity, window=SIGN_UP_FAILURE_WINDOW, now=now, address=address
    )


def throttle_message(hold: timedelta) -> str:
    """The sentence a held request is answered with: it names the minutes the
    wait still has, never fewer than one."""
    minutes = max(1, math.ceil(hold.total_seconds() / 60))
    return THROTTLE_MESSAGE.format(minutes=minutes)


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def issue_invite(*, created_by=None, days: int | None = None) -> str:
    """Create an invitation and return its code: the only moment it exists."""
    if days is None:
        days = settings.INVITE_VALID_DAYS
    if days <= 0:
        raise ValueError("an invitation needs a positive number of days")
    code = secrets.token_urlsafe(INVITE_CODE_BYTES)
    Invite.objects.create(
        code_hash=_hash(code),
        created_by=created_by,
        expires_at=timezone.now() + timedelta(days=days),
    )
    return code


def _take_invite(code) -> Invite:
    """Lock the invitation a code names, or refuse it. Not yet marked as used."""
    if not isinstance(code, str) or not code.strip():
        raise invalid(SIGNUP_MESSAGE, {"invite_code": [_INVITE_REQUIRED]})
    try:
        code_hash = _hash(code.strip())
    except UnicodeEncodeError:
        # Text that cannot exist in UTF-8 (a lone surrogate that came through
        # a JSON escape): no invitation was ever issued for it.
        raise invalid(SIGNUP_MESSAGE, {"invite_code": [_INVITE_REFUSED]}) from None
    # Looked up by hash, so that nothing depends on the code's characters, and
    # under a lock, so that the second of two simultaneous sign-ups waits and
    # then finds the invitation used.
    invite = Invite.objects.select_for_update().filter(code_hash=code_hash).first()
    expired = invite is not None and invite.expires_at <= timezone.now()
    if invite is None or invite.used_at is not None or expired:
        raise invalid(SIGNUP_MESSAGE, {"invite_code": [_INVITE_REFUSED]})
    return invite


def sign_up(*, username: str, email: str = "", password=None, invite_code=None):
    """Create an account and return the user, or refuse with field errors.

    ``password`` is validated and never defaulted. The refusal is an
    ``ApiError`` whose ``details`` name the fields and say why.
    """
    problems: dict[str, list[str]] = {}

    # Whatever else arrives is treated as nothing: a number is not a name.
    username = username.strip() if isinstance(username, str) else ""
    try:
        if not MIN_USERNAME_LENGTH <= len(username) <= MAX_USERNAME_LENGTH:
            raise ValidationError("wrong length")
        _USERNAME(username)
    except ValidationError:
        problems["username"] = [_USERNAME_HELP]

    email = email.strip().lower() if isinstance(email, str) else ""
    if email:
        try:
            if len(email) > EMAIL_MAX_LENGTH:
                raise ValidationError("longer than the record holds")
            _EMAIL(email)
        except ValidationError:
            problems["email"] = [_EMAIL_HELP]

    if not isinstance(password, str) or not password.strip():
        problems["password"] = ["Enter a passphrase."]
    else:
        try:
            # Judged against the account being made: whether the passphrase
            # looks like its name or its address is one of the rules.
            validate_password(password, user=get_user_model()(username=username, email=email))
        except ValidationError as error:
            problems["password"] = list(error.messages)

    if problems:
        raise invalid(SIGNUP_MESSAGE, problems)

    with transaction.atomic():
        invite = _take_invite(invite_code) if settings.SIGNUP_MODE == "invite" else None
        try:
            user = get_user_model().objects.create_user(
                username=username, email=email, password=password
            )
        except IntegrityError:
            raise invalid(SIGNUP_MESSAGE, {"username": ["This name is already taken."]}) from None
        if invite is not None:
            invite.used_at = timezone.now()
            invite.used_by = user
            invite.save(update_fields=["used_at", "used_by"])
    return user

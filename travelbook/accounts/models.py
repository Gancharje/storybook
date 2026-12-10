import uuid

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """A TravelBook account.

    A custom model from the first migration, so that project-scoped fields can
    be added later without replacing the user model. An account is made only
    through ``travelbook.accounts.services.sign_up``: with a passphrase the
    person chose, and in production only with an invitation. Nothing here is a
    default credential.
    """


class Invite(models.Model):
    """A single-use invitation: in production the only way to an account.

    The code itself is never stored. Its SHA-256 is, so that a leaked database
    copy holds nothing that could be used to sign up.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code_hash = models.CharField(max_length=64, unique=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="invites_issued",
        help_text="Null when a management command issued the invitation.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    used_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="invitation_used",
    )

    class Meta:
        constraints = [
            # Used means by someone: the two are written together or not at all.
            models.CheckConstraint(
                condition=(
                    models.Q(used_at__isnull=True, used_by__isnull=True)
                    | models.Q(used_at__isnull=False, used_by__isnull=False)
                ),
                name="accounts_invite_used_together",
            ),
        ]

    def __str__(self) -> str:
        state = "unused" if self.used_at is None else "used"
        return f"Invite {self.id} ({state})"


class Attempt(models.Model):
    """One refused attempt to make an account or to sign in (PR-30).

    The throttle of ``travelbook.accounts.services`` counts these rows over a
    window: after the limit, the name — or, for sign-ups, the whole page —
    waits until the window has passed. A row holds the attempted name, lower
    cased, and the moment: never a passphrase, never an invitation code. The
    client address is kept as a salted hash alone — the address itself is
    never stored — so that a hold is the name and the address together, and
    one address cannot lock a name out from another.
    Old rows are deleted when the next failure of their kind is written.
    """

    class Kind(models.TextChoices):
        SIGN_IN = "sign_in", "Signing in"
        SIGN_UP = "sign_up", "Signing up"

    id = models.BigAutoField(primary_key=True)
    kind = models.CharField(max_length=8, choices=Kind.choices)
    identity = models.CharField(max_length=254)
    address_hash = models.CharField(max_length=64, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(kind__in=("sign_in", "sign_up")),
                name="accounts_attempt_kind",
            ),
        ]
        indexes = [
            # What the throttle counts: the failures of one name in the window.
            models.Index(
                fields=["kind", "identity", "created_at"], name="accounts_attempt_identity"
            ),
            # What the sign-up throttle counts over every name at once.
            models.Index(fields=["kind", "created_at"], name="accounts_attempt_kind_at"),
        ]

    def __str__(self) -> str:
        return f"{self.get_kind_display()} refused for {self.identity}"

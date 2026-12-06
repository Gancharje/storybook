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

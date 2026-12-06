from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    """A TravelBook account.

    A custom model from the first migration, so that project-scoped fields can
    be added later without replacing the user model. Sign-up, invitations and
    the access gate arrive with their own PR; nothing here is a default
    credential.
    """

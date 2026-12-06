"""Forms of the pages.

A form checks what the browser sent and hands it to the service, which
decides: the sign-up gate and the rules of a trip live in the services alone.
What a service refuses comes back as errors on the fields it named.
"""

from django import forms
from django.contrib.auth.forms import AuthenticationForm

from travelbook.accounts import services as accounts
from travelbook.core.errors import ApiError
from travelbook.trips import services
from travelbook.trips.rules import NAME_MAX_LENGTH


def _show_refusal(form, error: ApiError) -> None:
    """Put what a service refused on the fields it named; what it said
    nothing for on a field is said above the form, never dropped."""
    said_on_a_field = False
    for field, messages in (error.details or {}).items():
        if not messages:
            continue
        form.add_error(field if field in form.fields else None, messages)
        said_on_a_field = True
    if not said_on_a_field:
        form.add_error(None, error.message)


class SignUpForm(forms.Form):
    """The fields of an account. The account is made by ``create_account``,
    after the form was found valid: a field the browser got wrong must stop
    the account before anything is made."""

    username = forms.CharField(min_length=accounts.MIN_USERNAME_LENGTH, max_length=150)
    email = forms.EmailField(
        required=False,
        max_length=accounts.EMAIL_MAX_LENGTH,
        help_text="Optional.",
    )
    # Not stripped: spaces belong to a passphrase as much as any other character.
    password = forms.CharField(
        widget=forms.PasswordInput,
        strip=False,
        help_text="At least 8 characters, not a common one, not only digits.",
    )
    invite_code = forms.CharField(required=False, max_length=64, label="Invitation code")

    def __init__(self, *args, invite_required=False, **kwargs):
        super().__init__(*args, **kwargs)
        if invite_required:
            # The browser asks for the field; whether it is needed, and what
            # is said when it is missing or wrong, is the service's word alone.
            self.fields["invite_code"].widget.attrs["required"] = True

    def create_account(self):
        """The account, or ``None`` when the service refused and said why."""
        try:
            return accounts.sign_up(
                username=self.cleaned_data["username"],
                email=self.cleaned_data.get("email", ""),
                password=self.cleaned_data["password"],
                invite_code=self.cleaned_data.get("invite_code") or None,
            )
        except ApiError as error:
            _show_refusal(self, error)
            return None


class LoginForm(AuthenticationForm):
    """Django's own sign-in form: one message for an unknown name and a wrong
    passphrase alike."""

    username = forms.CharField(max_length=150)
    password = forms.CharField(widget=forms.PasswordInput, strip=False)


class TripForm(forms.Form):
    """The fields of a new trip. The service is called by ``create``."""

    name = forms.CharField(required=False, max_length=NAME_MAX_LENGTH, help_text="Optional.")
    language = forms.ChoiceField(choices=services.LANGUAGE_CHOICES)
    consent = forms.BooleanField(
        required=True,
        label="I agree that the photos and stories of this trip are sent to the "
        "configured AI provider for processing.",
    )

    def create(self, user):
        """The new trip, or ``None`` when the service refused and said why."""
        try:
            return services.create_trip(
                user,
                language=self.cleaned_data.get("language"),
                name=self.cleaned_data.get("name", ""),
                consent=True,
            )
        except ApiError as error:
            _show_refusal(self, error)
            return None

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
    """Put what a service refused on the fields it named."""
    for field, messages in (error.details or {}).items():
        form.add_error(field if field in form.fields else None, messages)


class SignUpForm(forms.Form):
    """The fields of an account. ``user`` is set when the service created one."""

    username = forms.CharField(min_length=accounts.MIN_USERNAME_LENGTH, max_length=150)
    email = forms.EmailField(required=False, help_text="Optional.")
    password = forms.CharField(
        widget=forms.PasswordInput,
        help_text="At least 8 characters, not a common one, not only digits.",
    )
    invite_code = forms.CharField(required=False, max_length=64, label="Invitation code")

    def __init__(self, *args, invite_required=False, **kwargs):
        super().__init__(*args, **kwargs)
        if invite_required:
            self.fields["invite_code"].required = True

    def clean(self):
        cleaned = super().clean()
        try:
            self.user = accounts.sign_up(
                username=cleaned.get("username", ""),
                email=cleaned.get("email", ""),
                password=cleaned.get("password", ""),
                invite_code=cleaned.get("invite_code") or None,
            )
        except ApiError as error:
            _show_refusal(self, error)
            raise forms.ValidationError(accounts.SIGNUP_MESSAGE, code="refused") from None
        return cleaned


class LoginForm(AuthenticationForm):
    """Django's own sign-in form: one message for an unknown name and a wrong
    passphrase alike."""

    username = forms.CharField(max_length=150)
    password = forms.CharField(widget=forms.PasswordInput)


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

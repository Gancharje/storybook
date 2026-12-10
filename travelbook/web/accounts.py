"""The pages of an account: sign up, sign in, sign out.

The session is Django's own, with its cookie flags from the settings profile.
Sign-in and sign-out are Django's views: they rotate or flush the session and
follow only a ``next`` address of this site.

The throttle of PR-30 sits in front of the two forms (``accounts.services``):
a name whose attempts are refused again and again waits for its window — the
name and the address the attempts came from together — and the sign-up page
waits when refused sign-ups pile up over every name. A held request is
answered 429 with ``Retry-After`` and a sentence that names the minutes. A
refused attempt is counted when the service refuses it; a form the browser
itself got wrong is free.
"""

import math

from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.views import LoginView, LogoutView
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters

from travelbook.accounts import services as accounts
from travelbook.web.forms import LoginForm, SignUpForm


def _retry_after(hold) -> str:
    """The header a held request is answered with: whole seconds until the
    hold lifts, never fewer than one."""
    return str(max(1, math.ceil(hold.total_seconds())))


@sensitive_post_parameters()
@never_cache
def signup(request):
    """Create an account with a passphrase the person chose, then sign them in.

    Whether an invitation is needed is read from the profile, here and in the
    service: the page only decides whether the browser asks for the field.
    The account is made once the form is valid — as on the sign-in page, the
    passphrase is never shown back and the page is not kept by a cache.
    """
    if request.user.is_authenticated:
        return redirect("trips")
    invite_required = settings.SIGNUP_MODE == "invite"
    form = SignUpForm(invite_required=invite_required)
    if request.method == "POST":
        address = request.META.get("REMOTE_ADDR", "")
        hold = accounts.sign_up_hold(request.POST.get("username"), address=address)
        if hold is not None:
            form = SignUpForm(request.POST, invite_required=invite_required)
            form.add_error(None, accounts.throttle_message(hold))
            response = render(
                request,
                "web/signup.html",
                {"form": form, "invite_required": invite_required},
                status=429,
            )
            response["Retry-After"] = _retry_after(hold)
            return response
        form = SignUpForm(request.POST, invite_required=invite_required)
        if form.is_valid():
            user = form.create_account()
            if user is not None:
                login(request, user)
                return redirect("trips")
            # The service refused: one refusal of this name, and one more on
            # the count the whole page keeps.
            accounts.record_sign_up_failure(request.POST.get("username"), address=address)
    return render(request, "web/signup.html", {"form": form, "invite_required": invite_required})


class SignIn(LoginView):
    template_name = "web/login.html"
    form_class = LoginForm
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        """The throttle first: a name over its limit waits, and is told for
        how long — the header carries the seconds, the sentence the minutes.
        Then Django's own view — a redirect means the passphrase was right and
        the name's failures are forgotten, a rendered form means it was wrong
        and they count."""
        identity = request.POST.get("username")
        address = request.META.get("REMOTE_ADDR", "")
        hold = accounts.sign_in_hold(identity, address=address)
        if hold is not None:
            form = self.get_form()
            form.add_error(None, accounts.throttle_message(hold))
            held = self.form_invalid(form)
            held.status_code = 429
            held["Retry-After"] = _retry_after(hold)
            return held
        response = super().post(request, *args, **kwargs)
        if response.status_code == 302:
            accounts.clear_sign_in_failures(identity)
        else:
            accounts.record_sign_in_failure(identity, address=address)
        return response


class SignOut(LogoutView):
    """A POST only. Django's view: the session is flushed, not left behind."""

"""The pages of an account: sign up, sign in, sign out.

The session is Django's own, with its cookie flags from the settings profile.
Sign-in and sign-out are Django's views: they rotate or flush the session and
follow only a ``next`` address of this site.
"""

from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.views import LoginView, LogoutView
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters

from travelbook.web.forms import LoginForm, SignUpForm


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
        form = SignUpForm(request.POST, invite_required=invite_required)
        if form.is_valid():
            user = form.create_account()
            if user is not None:
                login(request, user)
                return redirect("trips")
    return render(request, "web/signup.html", {"form": form, "invite_required": invite_required})


class SignIn(LoginView):
    template_name = "web/login.html"
    form_class = LoginForm
    redirect_authenticated_user = True


class SignOut(LogoutView):
    """A POST only. Django's view: the session is flushed, not left behind."""

"""The pages of an account: sign up, sign in, sign out.

The session is Django's own, with its cookie flags from the settings profile.
Sign-in and sign-out are Django's views: they rotate or flush the session and
follow only a ``next`` address of this site.
"""

from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.views import LoginView, LogoutView
from django.shortcuts import redirect, render

from travelbook.web.forms import LoginForm, SignUpForm


def signup(request):
    """Create an account with a passphrase the person chose, then sign them in.

    Whether an invitation is needed is read from the profile, here and in the
    service: the page only decides whether to show the field as required.
    """
    if request.user.is_authenticated:
        return redirect("trips")
    invite_required = settings.SIGNUP_MODE == "invite"
    form = SignUpForm(invite_required=invite_required)
    if request.method == "POST":
        form = SignUpForm(request.POST, invite_required=invite_required)
        if form.is_valid():
            login(request, form.user)
            return redirect("trips")
    return render(request, "web/signup.html", {"form": form, "invite_required": invite_required})


class SignIn(LoginView):
    template_name = "web/login.html"
    form_class = LoginForm
    redirect_authenticated_user = True


class SignOut(LogoutView):
    """A POST only. Django's view: the session is flushed, not left behind."""

"""The members the contract's answers have, and the one test a photo passes.

The session (``travelbook.interview.services``, written in PR-11) answers with
plain dicts. What a page or an endpoint shows is the contract's members alone:
an internal member the session may add — a storage key, a prompt or cost
field — never reaches an API answer or a template context. Both entry points
(:mod:`travelbook.web.interview`, :mod:`travelbook.api.interview`) read the
session through :func:`only`.

A thumbnail is shown only where the owner is known from the session cookie:
a path of this site, by the same test on both entry points
(:func:`site_path`). The docstring of :func:`interaction` in the contract
lists the members; this module holds the same list as code, so that an
addition to the contract is made here once, in both entry points at once.
"""

from __future__ import annotations

# What ``interaction`` answers with (the contract's docstring), plus
# ``context_only`` — a stage whose photo choice is a context choice and not
# the leading photo of a theme (an addition of the contract, PR-11).
INTERACTION = frozenset(
    {
        "interaction_id",
        "question_version",
        "stage",
        "stage_label",
        "kind",
        "question",
        "options",
        "photos",
        "multiple",
        "skip",
        "free_text",
        "progress",
        "stopped",
        "story_open",
        "context_only",
        "revision",
    }
)

# What ``state`` answers with.
STATE = frozenset({"stopped", "finished", "resume_allowed", "progress", "revision"})

# One photo of an interaction.
PHOTO = frozenset({"ref", "thumb_url", "alt"})


def only(shown: dict, members: frozenset[str]) -> dict:
    """The members the contract has, and nothing the session added."""
    return {name: value for name, value in shown.items() if name in members}


def site_path(url) -> bool:
    """Whether ``url`` is a path of this site, where the owner is known from
    the session cookie: it begins with exactly one slash and holds printable
    ASCII alone. Anything else — another site by name or by ``//``, a scheme,
    a backslash or a whitespace that a browser strips on the way — is not put
    on a page or an answer as a photo."""
    return (
        isinstance(url, str)
        and url.startswith("/")
        and not url.startswith("//")
        and all(33 <= ord(char) <= 126 and char != "\\" for char in url)
    )

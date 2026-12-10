"""The script of the interview, read as text — no database (no ``django_db``).

Each check is one regular expression that matches a WHOLE statement of the
script or of a template, so the check fails when the statement is removed,
inverted or loses its ``preventDefault()``: a substring check would keep
passing on half a statement. What the checks hold, behind every ruling of
PR-12 PART S:

* S1 — a story typed together with an answer is not lost: the story's words
  are kept without a question and come back on any screen, into the open story;
* S2 — the guard of a freshly loaded screen: in the first 500 ms a submission
  sends nothing, and a click on a chip or a photo tile takes no choice either;
* S3 — the dropped note: the action of the form that was not sent is kept with
  it, the note is said only on a screen that carries that form, and it comes
  without the guard's buttons, which have no errand on that screen.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "travelbook" / "web" / "static" / "web" / "interview.js"
PAGE = ROOT / "travelbook" / "web" / "templates" / "web" / "interview" / "page.html"
STORY = ROOT / "travelbook" / "web" / "templates" / "web" / "interview" / "_story.html"


def script():
    return SCRIPT.read_text(encoding="utf-8")


def page():
    return PAGE.read_text(encoding="utf-8")


def story():
    return STORY.read_text(encoding="utf-8")


def _whole(pattern, text):
    """Assert one whole statement of ``text`` matched by ``pattern`` exactly."""
    match = re.search(pattern, text)
    assert match is not None, pattern


def test_the_pageshow_handler_returns_alone_for_a_first_load():
    """The whole body of the ``if (!event.persisted)`` block is a lone
    ``return;``: the first load of a screen must not release its forms."""
    _whole(
        r'addEventListener\("pageshow", \(event\) => \{\s*'
        r"if \(!event\.persisted\) \{\s*return;\s*\}",
        script(),
    )


def test_the_guard_of_a_fresh_screen_covers_the_submit_and_the_choice():
    """S2 — in the first half second of a freshly loaded screen a submission
    sends nothing (``preventDefault`` and ``return`` inside the submit
    listener), and a click on a chip or a photo tile takes no choice either:
    a listener on the root, in the capture phase (the third argument
    ``true``), calling ``preventDefault`` in the same window."""
    text = script()
    _whole(
        r'form\.addEventListener\("submit", \(event\) => \{\s*'
        r"[\s\S]*?if \(!restored && performance\.now\(\) < 500\) \{\s*"
        r"[\s\S]*?event\.preventDefault\(\);\s*return;\s*}",
        text,
    )
    _whole(
        r'root\.addEventListener\(\s*"click",\s*\(event\) => \{\s*'
        r"if \(\s*!restored\s*&&\s*performance\.now\(\)\s*<\s*500\s*&&\s*"
        r'event\.target\.closest\("\.iv-input"\)\s*\)\s*\{\s*'
        r"event\.preventDefault\(\);\s*return;\s*}\s*}\s*,\s*true\s*\)",
        text,
    )


def test_keep_leaves_the_words_of_the_story_to_the_trip():
    """S1 — a kept text's ``interaction`` is ``""`` when its form carries
    ``data-iv-story`` (the story belongs to the trip, not to the question),
    and the id of the interaction for every other form."""
    _whole(
        r"area\.form\.hasAttribute\(\"data-iv-story\"\)\s*\?\s*\"\"\s*:\s*"
        r'root\.dataset\.ivInteraction\s*\|\|\s*""',
        script(),
    )


def test_take_back_takes_the_words_of_any_screen_and_opens_the_story():
    """S1 — ``takeBack`` places words when ``words.interaction === ""`` (the
    story's), or when the words carry this very interaction; the words placed
    into the story's form open the ``<details>`` that holds it, so the person
    sees them."""
    text = script()
    _whole(
        r"\(\s*words\.interaction === \"\"\s*\|\|\s*"
        r"\(words\.interaction === interaction && interaction !== \"\"\)\s*\)",
        text,
    )
    _whole(
        r"if \(form\.hasAttribute\(\"data-iv-story\"\)\) \{\s*"
        r"[\s\S]*?const story = form\.closest\(\"details\"\);\s*"
        r"if \(story\) \{\s*story\.open = true;\s*}\s*}",
        text,
    )


def test_the_dropped_note_keeps_the_action_and_says_it_where_its_form_stands():
    """S3 — ``drop`` stores with the note the ``action`` of the form that was
    not sent, and ``sayDropped`` shows the note only on a screen that has a
    form with that action (never on another trip's interview)."""
    text = script()
    _whole(r"action:\s*form\.action", text)
    _whole(
        r"!\s*forms\.some\(\s*\(form\) => form\.action === held\.action\s*\)",
        text,
    )


def test_the_dropped_note_shows_no_buttons_that_do_nothing():
    """The Lead's browser pass of 2026-12-10: the note of a button that was
    not sent is shown on a FRESH screen, where the guard's two buttons have
    no errand — their handlers are set by ``ask`` in the screen that asked,
    and this screen never did. ``sayDropped`` hides the buttons with the
    note; ``ask`` shows them with its question."""
    text = script()
    _whole(
        r"function sayDropped\(\) \{[\s\S]*?guardActions\.hidden = true;\s*"
        r"guard\.hidden = false;\s*droppedNote = true;",
        text,
    )
    _whole(
        r"function ask\(form, area, submitter\) \{[\s\S]*?guardActions\.hidden = false;\s*"
        r"guard\.hidden = false;\s*guardText\.focus\(\);",
        text,
    )


def test_the_page_loads_the_script_after_the_markup():
    """The interview page holds the deferred script tag."""
    _whole(
        r'<script src="\{\% static \'web/interview\.js\' \%\}" defer></script>',
        page(),
    )


def test_the_story_form_is_marked_never_to_ask_about_its_words_twice():
    """S1 — the story form of ``_story.html`` carries ``data-iv-once`` (one
    submission) and ``data-iv-story`` (its words belong to the trip)."""
    _whole(
        r'<form method="post" action="\{\% url \'interview_story\' trip_id=trip\.id '
        r'\%\}" class="iv-form" data-iv-once data-iv-story>',
        story(),
    )


def test_the_script_writes_no_html_made_of_strings():
    """The script writes with the DOM's own nodes and text, never with HTML
    made of strings."""
    text = script()
    for way in ("innerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert re.search(re.escape(way), text) is None, way

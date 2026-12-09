"""The documented command that prints the slot coverage report.

Run from the root of the working copy; the evaluation itself is the
production module ``travelbook.publishing.slot_coverage`` -- this command
only prints its lines, so the committed evidence file and the report the
production code serves cannot drift (a test compares them):

    python -m tests.tools.slot_coverage

The output goes to stdout; the committed copy under
``docs/evidence/pr-25/coverage-report.txt`` is made by redirecting it
there. One line per component type: the pages and slots that take it, the
gates, and the note where the truth needs words.
"""

import os
import sys


def main() -> int:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "travelbook.settings.test")
    import django
    from django.apps import apps

    if not apps.ready:
        django.setup()
    from travelbook.publishing import slot_coverage

    for text in slot_coverage.lines():
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

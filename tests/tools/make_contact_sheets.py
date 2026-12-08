"""The documented command that draws the development-only contact sheets.

Run from the root of the working copy; everything the harness needs is set
up here, before the library (and so the Django models behind it) is
imported:

    python -m tests.tools.make_contact_sheets <out-dir> [pixels-per-mm]

The reduced copies committed under ``docs/evidence/pr-24/`` were made with
an output directory of ``docs/evidence/pr-24`` and a scale of 2; a working
look at the pages is the same command at the harness's scale of 3 into any
scratch directory. This is not the production renderer: boxes and labels
only, never content (see ``tests/tools/contact_sheet.py``).
"""

import os
import sys


def main() -> int:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "travelbook.settings.test")
    import django

    django.setup()
    from pathlib import Path

    from tests.tools.contact_sheet import draw_sheets

    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("var/samples/templates")
    pixels_per_mm = int(sys.argv[2]) if len(sys.argv) > 2 else 2
    for family, path in draw_sheets(target, pixels_per_mm).items():
        print(f"{family}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

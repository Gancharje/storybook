"""The documented command that draws the development-only reference render
previews.

Run from the root of the working copy; everything the harness needs is set
up here, before the library (and so the Django models behind it) is
imported:

    python -m tests.tools.make_reference_renders <out-dir> [pixels-per-mm] [script]

The committed copies under ``docs/evidence/pr-25/`` were made with an
output directory of ``docs/evidence/pr-25`` and a scale of 2, for both
scripts the product serves; a working look is the same command at the
harness's scale of 3 into any scratch directory. This is not the
production renderer: sample words and empty frames only, never content
(see ``tests/tools/reference_render.py``); PR-28 repeats every proof
through the production renderer.
"""

import os
import sys


def main() -> int:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "travelbook.settings.test")
    import django

    django.setup()
    from pathlib import Path

    from tests.tools.reference_render import draw_sheets

    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("var/samples/templates")
    pixels_per_mm = int(sys.argv[2]) if len(sys.argv) > 2 else 2
    script = sys.argv[3] if len(sys.argv) > 3 else "both"
    scripts = ("cyrillic", "latin") if script == "both" else (script,)
    for name in scripts:
        for family, path in draw_sheets(target, name, pixels_per_mm).items():
            print(f"{family}/{name}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

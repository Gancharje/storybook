"""The measured margins of the pinned style table, for the record.

Prints, for every token of the packaged style table and both scripts, the
lines that the suite's slot holds and the characters that the planning
estimate gives it -- the average advance of the script's calibration
sentence measured with the token's own face at its own size, times the
fill factor. The table is the baseline PR-26 plans its bands from; a
changed font, a changed Pillow or a changed scale moves it. The command
and the recorded output live in ``docs/evidence/pr-23/README.md``.

Usage (the project environment, the pinned fonts at TRAVELBOOK_FONT_ROOT):

    python tests/tools/capacity_table.py
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
WIDTH_MM = 60.0
HEIGHT_MM = 40.0

spec_of_module = importlib.util.spec_from_file_location(
    "capacity", REPO / "travelbook" / "publishing" / "capacity.py"
)
capacity = importlib.util.module_from_spec(spec_of_module)
sys.modules["capacity"] = capacity
spec_of_module.loader.exec_module(capacity)


def main() -> int:
    styles = json.loads(
        (REPO / "travelbook" / "publishing" / "templates" / "styles.json").read_bytes()
    )["styles"]
    print(f"{'token':<12} {'script':<9} {'face':<28} {'size':>6} {'leading':>8} {'lines':>6}")
    print(f"{'':12} {'':9} {'':28} {'':>6} {'':>8} {'characters':>11}")
    for token, entry in sorted(styles.items()):
        for script in ("latin", "cyrillic"):
            spec = capacity.TextSpec(
                width_mm=WIDTH_MM,
                height_mm=HEIGHT_MM,
                font_file=entry["file"],
                size_pt=float(entry["pt"]),
                leading_pt=float(entry["leading"]),
            )
            found = capacity.capacity(spec, script=script)
            print(
                f"{token:<12} {script:<9} {entry['file']:<28} "
                f"{entry['pt']:>6} {entry['leading']:>8} {found.lines:>6} {found.characters:>11}"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())

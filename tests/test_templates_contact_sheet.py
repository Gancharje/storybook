"""The development-only contact sheets of the authored geometry (PR-24).

The harness under ``tests/tools/contact_sheet.py`` draws every usable choice
of every template as a labelled panel -- boxes and labels only, never
content -- into one low-resolution PNG per family, into the directory the
caller names. The test writes into its own temporary directory and nowhere
else; the reduced copies committed under ``docs/evidence/pr-24/`` are made
with the command the harness docstring and the evidence README document. A
person reads the sheets and judges each page as a whole (AC17/AC18
preparation); PR-28 repeats every proof through the production renderer.
The test only asserts the sheets are produced and cover the whole library:
it does not judge the design, and it pins no count.
"""

from PIL import Image

from tests.tools import contact_sheet
from travelbook.publishing import library


def test_a_contact_sheet_is_drawn_per_family_and_covers_the_library(tmp_path):
    made = contact_sheet.draw_sheets(tmp_path)
    assert made, "no sheet was written"
    families = {template.family for template in library.templates().values()}
    assert set(made) == families
    for family, path in made.items():
        assert path.is_file() and path.stat().st_size > 0, family
        with Image.open(path) as image:
            assert image.format == "PNG"
            assert image.size[0] > 0 and image.size[1] > 0
    # every usable choice of the library appears on its family's sheet; the
    # count of the layouts is pinned once, in tests/test_templates_topics.py
    panels = [(template.id, variant_id) for template, variant_id in contact_sheet.choices()]
    assert {library.template(template_id).family for template_id, _ in panels} == set(made)
    # the sheets stay in the test's temporary directory: nothing in the
    # source tree is written
    assert all(path.is_relative_to(tmp_path) for path in made.values())

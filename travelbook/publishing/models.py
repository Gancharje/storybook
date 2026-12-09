"""The planned book and the rendered book: what the layout decided, kept as
the renderer reads it, and what the renderer made, kept as the reader
downloads it.

``BookPlan`` is one planning of one revision: the manifest the planner made
(pages, layouts, slots, candidates, omissions, blocks, hashes) and the facts
a caller needs without reading the manifest back -- the page count,
whether the plan is blocked, the hash of what it was made from. A later
plan of the same revision (a bounded L5 replan) makes the next row; nothing
of the planning is changed once it is written, and the rows leave with the
trip. ``finalized_at`` is the one column a later job writes: the moment the
``finalize_plan`` operation found the plan whole and its components in --
set once (a second ask is answered from the row), never moved.

``BookRender`` is one rendering of one finalized plan: the PDF in the
private storage with its hash, the thumbnail of every page, and the
render's manifest (the plan manifest it was rendered from, extended with
the pages, their sizes, the files and the hashes). A re-render of the same
revision makes the next row -- a past draft stays what it was (spec/01:
"download past drafts clearly marked").
"""

import uuid

from django.db import models

from travelbook.core import db
from travelbook.core.storage import key_syntax

HASH_LENGTH = 64
KEY_MAX_LENGTH = 160


class BookPlan(models.Model):
    """One planning of one revision of a trip, by the plan that was in force.

    ``manifest`` is ``planner.BookPlan.as_manifest()`` -- page indices,
    template and variant of every page, the exact slots with the candidate
    ids and their fill metrics, the produce orders, the omissions and
    blocks, the warnings, and the two hashes. ``blocked`` plans schedule no
    production: the row records what a bounded replan has to repair.
    ``input_hash`` is the planner's own hash of its inputs, and
    ``manifest_hash`` the hash of the manifest -- the same inputs plan the
    same book (AC18).

    ``job_id`` names the prepare-layout job that made the row: one job
    makes one planning, and a job delivered twice is answered from the
    database without planning again.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE, related_name="book_plans")
    revision = models.ForeignKey(
        "trips.Revision", on_delete=models.CASCADE, related_name="book_plans"
    )
    plan = models.ForeignKey(
        "editorial.EditorialPlan", on_delete=models.CASCADE, related_name="book_plans"
    )
    job_id = models.UUIDField(null=True, unique=True)
    page_count = models.PositiveSmallIntegerField()
    blocked = models.BooleanField()
    input_hash = models.CharField(max_length=HASH_LENGTH)
    manifest_hash = models.CharField(max_length=HASH_LENGTH)
    manifest = models.JSONField()
    # The one write after creation: finalize_plan's own, set once, never moved.
    finalized_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(page_count__gte=1), name="publishing_book_plan_pages"
            ),
            models.CheckConstraint(
                condition=db.json_is("manifest", "object"), name="publishing_book_plan_manifest"
            ),
            models.CheckConstraint(
                condition=models.Q(input_hash__regex=r"^[0-9a-f]{64}$")
                & models.Q(manifest_hash__regex=r"^[0-9a-f]{64}$"),
                name="publishing_book_plan_hashes",
            ),
            # One planning per plan: a replan is a new editorial plan, and
            # its layout is the next row.
            models.UniqueConstraint(fields=["plan"], name="publishing_book_plan_plan"),
        ]

    def __str__(self) -> str:
        return f"Book plan of revision {self.revision.number}: {self.page_count} pages"


class BookRender(models.Model):
    """One rendering of one finalized plan of one revision.

    ``pdf_key`` names the PDF in the private storage (the ``pdf``
    category), ``pdf_sha256`` its bytes. ``thumbnails`` holds the key of
    every page's PNG, page index first. ``manifest`` is the render's
    manifest: the plan manifest it was rendered from (PR-27's own, never
    duplicated here) and the render's own record -- language, fonts, pages
    with their geometry and placements, the files, the hashes and the
    preflight's warnings. A re-render makes the next row; ``job_id`` names
    the render job that made this one, and a job delivered twice is
    answered from the database without rendering again.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE, related_name="book_renders")
    revision = models.ForeignKey(
        "trips.Revision", on_delete=models.CASCADE, related_name="book_renders"
    )
    book_plan = models.ForeignKey(
        "publishing.BookPlan", on_delete=models.CASCADE, related_name="renders"
    )
    job_id = models.UUIDField(null=True, unique=True)
    language = models.CharField(max_length=2)
    page_count = models.PositiveSmallIntegerField()
    pdf_key = models.CharField(max_length=KEY_MAX_LENGTH)
    pdf_sha256 = models.CharField(max_length=HASH_LENGTH)
    thumbnails = models.JSONField(default=list)
    manifest = models.JSONField()
    manifest_hash = models.CharField(max_length=HASH_LENGTH)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(page_count__gte=1), name="publishing_book_render_pages"
            ),
            models.CheckConstraint(
                condition=models.Q(pdf_key__regex=key_syntax("pdf", "pdf")),
                name="publishing_book_render_pdf_key",
            ),
            models.CheckConstraint(
                condition=models.Q(pdf_sha256__regex=r"^[0-9a-f]{64}$")
                & models.Q(manifest_hash__regex=r"^[0-9a-f]{64}$"),
                name="publishing_book_render_hashes",
            ),
            models.CheckConstraint(
                condition=db.json_is("manifest", "object"),
                name="publishing_book_render_manifest",
            ),
            models.CheckConstraint(
                condition=db.json_array_of_strings("thumbnails"),
                name="publishing_book_render_thumbnails",
            ),
            models.CheckConstraint(
                condition=models.Q(language__in=["ru", "en"]),
                name="publishing_book_render_language",
            ),
        ]

    def __str__(self) -> str:
        return f"Book render of revision {self.revision.number}: {self.page_count} pages"

"""The planned book: what the layout decided, kept as the renderer reads it.

``BookPlan`` is one planning of one revision: the manifest the planner made
(pages, layouts, slots, candidates, omissions, blocks, hashes) and the
facts a caller needs without reading the manifest back -- the page count,
whether the plan is blocked, the hash of what it was made from. A later
plan of the same revision (a bounded L5 replan) makes the next row; nothing
here is changed once it is written, and the rows leave with the trip.
"""

import uuid

from django.db import models

from travelbook.core import db

HASH_LENGTH = 64


class BookPlan(models.Model):
    """One planning of one revision of a trip, of the plan and the
    manuscripts that were in force when it was made.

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

    The row belongs to the manuscript it was built from: ``manuscript_ids``
    are the manuscripts in force, in the order of the plan. While the
    manuscript in force is the same, the row answers; when a repair makes
    another manuscript in force, the layout is planned again into a NEW
    row -- ``supersedes`` names the row it replaces, the one that was in
    force so far (a row another row supersedes is not in force;
    ``superseded_by`` is its successor). One row is the head of the chain
    of its plan: the row no successor supersedes answers while its
    manuscript is in force.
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
    manuscript_ids = models.JSONField(default=list)
    supersedes = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.CASCADE, related_name="superseded_by"
    )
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
            # One head per plan: the row that supersedes nothing (the first
            # layout of the plan) is unique by plan -- a repair of the
            # manuscript is a new row that names the one it replaces, and
            # a row is superseded by at most one next row, so the chain of
            # a plan is a line, not a tree.
            models.UniqueConstraint(
                fields=["plan"],
                condition=models.Q(supersedes__isnull=True),
                name="publishing_book_plan_plan",
            ),
            models.UniqueConstraint(
                fields=["supersedes"],
                condition=models.Q(supersedes__isnull=False),
                name="publishing_book_plan_supersedes",
            ),
        ]

    def __str__(self) -> str:
        return f"Book plan of revision {self.revision.number}: {self.page_count} pages"

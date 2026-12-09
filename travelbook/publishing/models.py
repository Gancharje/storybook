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

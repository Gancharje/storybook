"""Owner and revision scoped resolver for persisted planned funnels."""

from django.core.exceptions import ValidationError
from django.db.models import Q

from travelbook.core import refs
from travelbook.core.refs import Target
from travelbook.interview.models import Answer, Funnel


def funnel(trip_id, ref_id):
    try:
        row = Funnel.objects.select_related("plan__revision", "plan__trip").get(
            pk=ref_id, plan__trip_id=trip_id
        )
    except (ValidationError, ValueError, TypeError, Funnel.DoesNotExist):
        return None
    revision = row.plan.revision.number
    active = row.plan.trip.active and row.plan.trip.current_revision == revision
    return Target(row, revision, active, historical=row.plan.trip.active)


def register_resolvers():
    refs.register("funnel", funnel)
    refs.register("answer", answer)


def answer(trip_id, ref_id):
    try:
        row = Answer.objects.select_related(
            "interaction__session__plan__revision",
            "interaction__session__plan__trip",
            "story_session__plan__revision",
            "story_session__plan__trip",
            "editorial_revision",
        ).get(
            Q(interaction__session__plan__trip_id=trip_id)
            | Q(story_session__plan__trip_id=trip_id),
            pk=ref_id,
        )
    except (ValidationError, ValueError, TypeError, Answer.DoesNotExist):
        return None
    plan = row.story_session.plan if row.story_session_id else row.interaction.session.plan
    revision = row.editorial_revision.number if row.editorial_revision_id else plan.revision.number
    return Target(
        row,
        revision,
        plan.trip.active and plan.trip.current_revision == revision,
        historical=plan.trip.active,
    )

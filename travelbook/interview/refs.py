"""Resolvers for the kinds this module owns, and the canonical references of
its records.

A resolver answers for one trip: the record, the revision it was made in and
whether it is still in force. An answer is evidence and is never retracted:
it is in force from the moment it is stored. Its original is on the record, as
``text`` for a story and as the words typed for a question; a service that
reads the original of a choice among options asks ``Answer.original``.
"""

from django.core.exceptions import ValidationError
from django.db.models import F

from travelbook.core import refs
from travelbook.core.refs import Ref, Target
from travelbook.interview.models import Answer


def answer(trip_id, ref_id: str) -> Target | None:
    try:
        row = Answer.objects.annotate(made_in=F("revision__number")).get(pk=ref_id, trip_id=trip_id)
    except (ValidationError, ValueError, TypeError):
        # Not the id of a record: a local ID the response did not declare.
        return None
    except Answer.DoesNotExist:
        return None
    return Target(row, row.made_in, True)


def answer_ref(answer: Answer) -> Ref:
    """The canonical reference of an answer."""
    return Ref("answer", str(answer.id))


def register_resolvers() -> None:
    """Tell the shared registry who answers for ``answer``. Called once, when
    the application starts."""
    refs.register("answer", answer)


__all__ = ["answer", "answer_ref", "register_resolvers"]

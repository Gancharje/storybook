"""Expressions for check constraints that the record tables share.

A typed reference stored as text is checked by its syntax; a JSON column is
checked to hold a list, an object, at least so many items, or one kind of
value. A service is what refuses bad input with a message; the constraint is
what makes bad input impossible to store even when a service is bypassed.

Every name given here -- a column, a JSON kind -- is a constant of the code,
never anything a caller sent.
"""

from __future__ import annotations

from functools import reduce
from operator import and_

from django.db.models import BooleanField, F, Func, Q

from travelbook.core.refs import ID_MAX_LENGTH, KINDS


def ref_syntax(*fields: str, kinds: tuple[str, ...] = KINDS) -> Q:
    """A constraint: each named field holds ``kind:id`` of one of ``kinds``."""
    pattern = rf"^({'|'.join(kinds)}):[A-Za-z0-9_-]{{1,{ID_MAX_LENGTH}}}$"
    return reduce(and_, (Q(**{f"{field}__regex": pattern}) for field in fields))


def _json(field: str, condition: str) -> Func:
    # The function's own name is not used: the template says everything.
    return Func(
        F(field),
        function="check",
        template=condition % "%(expressions)s",
        output_field=BooleanField(),
    )


def json_is(field: str, *kinds: str) -> Func:
    """A constraint: the JSON column holds one of the JSON kinds named --
    ``object``, ``array``, ``string``, ``number``, ``boolean``, ``null``."""
    wanted = ", ".join(f"'{kind}'" for kind in kinds)
    return _json(field, f"jsonb_typeof(%s) IN ({wanted})")


def json_has_at_least(field: str, items: int) -> Func:
    """A constraint: the JSON column is a list of at least ``items`` items."""
    return _json(field, f"jsonb_array_length(%s) >= {items:d}")


__all__ = ["json_has_at_least", "json_is", "ref_syntax"]

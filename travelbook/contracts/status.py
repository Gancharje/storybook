"""Canonical statuses, and how the words of a model output become one.

A model never sets the status of a record. It writes what it saw on the wire --
the certainty of a claim, the status of an option -- and the host maps that to
the one status the record keeps (data model of spec/02). The tables here are
that mapping, in one place.
"""

from __future__ import annotations

# A claim (spec/02): ``user_confirmed / observed / uncertain / retracted``.
# ``retracted`` has no counterpart on the wire: only the host writes it.
CLAIM_STATUSES = ("user_confirmed", "observed", "uncertain", "retracted")
# The certainty an L4 claim is written with becomes the status of the record.
CERTAINTY_TO_CLAIM_STATUS = {
    "stated": "user_confirmed",
    "observed": "observed",
    "uncertain": "uncertain",
}

# An answer (spec/02, with ``not_tried`` added by ADR-0015 and ``none`` by
# ADR-0040: the option of L3 that states nothing keeps that word as its
# status, it is not an answer that states something).
ANSWER_STATUSES = (
    "answered",
    "skipped",
    "unknown",
    "declined",
    "not_applicable",
    "not_tried",
    "none",
)
# The options of L3 that are answers of their own. ``answered`` keeps its
# drafts and the exclusive ``none`` keeps its own status; what each becomes
# was decided with the answer (ADR-0040).
OPTION_TO_ANSWER_STATUS = {
    "none": "none",
    "unknown": "unknown",
    "declined": "declined",
    "not_tried": "not_tried",
}

# What the host knows about an original when it stores it: ``recorded`` as it
# was received, ``verified`` after the host compared it with its source.
EVIDENCE_STATUSES = ("recorded", "verified")


def claim_status(certainty: str) -> str:
    """The status of the claim record made from a claim of L4."""
    try:
        return CERTAINTY_TO_CLAIM_STATUS[certainty]
    except KeyError:
        raise ValueError(f"no such certainty of a claim: {certainty}") from None


__all__ = [
    "ANSWER_STATUSES",
    "CERTAINTY_TO_CLAIM_STATUS",
    "CLAIM_STATUSES",
    "EVIDENCE_STATUSES",
    "OPTION_TO_ANSWER_STATUS",
    "claim_status",
]

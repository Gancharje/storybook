"""Rules of the interview that both its models and its services apply.

Kept apart from the models, as the rules of a trip are (``trips.rules``): an
entry point or a later module that needs one of these constants reads it here.
Nothing in this module decides what a text means.
"""

from travelbook.trips import rules as trips_rules

# The five ways to leave a question unanswered (spec/01). Each is distinct
# from the others and from an answer, and none of them is a fact.
SKIPS = ("skip", "unknown", "declined", "not_tried", "not_applicable")
# What each becomes on the row of the answer. ``skipped`` is the word of
# spec/02 for a stage that was passed over.
STATUS_OF_SKIP = {
    "skip": "skipped",
    "unknown": "unknown",
    "declined": "declined",
    "not_tried": "not_tried",
    "not_applicable": "not_applicable",
}

# The key that makes a command sent again the same command (``Idempotency-Key``):
# one key of the whole project, and the interview does not keep a second rule
# of its own: what the trips service reads (``trips.rules``), the interview
# reads too -- 1 to 128 visible characters of ASCII, chosen by the client.
KEY_MAX_LENGTH = trips_rules.IDEMPOTENCY_KEY_MAX_LENGTH
KEY_SYNTAX = trips_rules.IDEMPOTENCY_KEY_SYNTAX

# A visual funnel has four stages, 1 to 4 (spec/01). The contract of L3 says
# the same (``interview.l3.STAGES``); a test holds the two together.
STAGES = 4
# The tail of the line of a prompt shown out of the plan's order, where there
# is no "theme N of M" to count: the words that say the stage among the four.
STAGES_OF = {"en": "of 4", "ru": "из 4"}

__all__ = [
    "KEY_MAX_LENGTH",
    "KEY_SYNTAX",
    "SKIPS",
    "STAGES",
    "STAGES_OF",
    "STATUS_OF_SKIP",
]

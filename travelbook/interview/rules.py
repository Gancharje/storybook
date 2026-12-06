"""Rules of the interview that both its models and its services apply.

Kept apart from the models, as the rules of a trip are (``trips.rules``): an
entry point or a later module that needs one of these constants reads it here.
Nothing in this module decides what a text means.
"""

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
# 1 to 200 printable characters of ASCII, without spaces, chosen by the client.
KEY_MAX_LENGTH = 200
KEY_SYNTAX = rf"^[!-~]{{1,{KEY_MAX_LENGTH}}}$"

# A visual funnel has four stages, 1 to 4 (spec/01). The contract of L3 says
# the same (``knowledge.l3.STAGES``); a test holds the two together.
STAGES = 4

__all__ = ["KEY_MAX_LENGTH", "KEY_SYNTAX", "SKIPS", "STAGES", "STATUS_OF_SKIP"]

"""Exact quotes: a programmatic check, mandatory before any reviewer reads.

A quote is exact when it is, character for character, part of an original.
Three things are equal on purpose: the same character written in another
Unicode form, a run of whitespace -- the text of a person may hold a line
break or two spaces where the model shows one -- and a format character that
only shapes the text (a soft hyphen, a zero-width mark), which is dropped
from both sides while what is stored keeps what was typed. Nothing else is
forgiven: not a changed letter, not another punctuation mark, not another
case. A paraphrase is never an exact quote.

The check needs the originals of the answers a block or a claim cites. When
none can be read, the quote is refused: a quote nobody can compare is not
verified.

What a text sets as a quotation is read here as well (``quoted_runs``): the
passages between quotation marks, whether or not the text says of itself that
it is one. What the reviewer is given and what the writer wrote are read with
the same rule.
"""

from __future__ import annotations

import re
import unicodedata

from travelbook.contracts.problems import Problem

# What a text sets as a quotation: guillemets, German and English curly
# quotes, straight double quotes. A straight apostrophe quotes nothing here.
# A passage takes its closing mark with it -- the German closing mark is the
# English opening one, and what a pair closes is not opened again. A second
# straight mark closes a passage however far from the first it stands, across
# a line break as well; one straight mark on its own is no passage. Where a
# pair is never closed, its opening mark takes the rest of the text.
_QUOTED = re.compile(
    r"«([^»]*)»|«([^»]*)"
    r"|„([^“”]*)[“”]|„([^“”]*)"
    r"|“([^”]*)”|“([^”]*)"
    r"|‘([^’]*)’|‘([^’]*)"
    r'|"([^"]*)"'
)


def normalize(text: str) -> str:
    """The text as the comparison reads it: one Unicode form, and one space
    wherever a run of whitespace stands. Every format character is dropped
    from both sides -- a soft hyphen or a zero-width mark inside a word does
    not make the word another; the stored text keeps what was typed."""
    without = "".join(char for char in text if unicodedata.category(char) != "Cf")
    return " ".join(unicodedata.normalize("NFC", without).split())


def is_exact(quote: str, original: str) -> bool:
    """Whether ``quote`` is part of ``original``, character for character."""
    quote = normalize(quote)
    return bool(quote) and quote in normalize(original)


def holding(quote: str, originals: list[str]) -> str | None:
    """The first original that holds ``quote``; None when there is none."""
    for original in originals:
        if is_exact(quote, original):
            return original
    return None


def quoted_runs(text: str) -> list[str]:
    """The passages a text sets in quotation marks, whatever mark it quotes
    with. A run counts when a word of it holds a letter: «Да» is a quotation,
    a run of dashes and digits alone is not. What stands inside a passage
    belongs to it, another mark and all."""
    return [
        run
        for found in _QUOTED.finditer(text)
        for run in [next(group for group in found.groups() if group is not None)]
        if any(unicodedata.category(char).startswith("L") for char in run)
    ]


def quote_problem(text: str, path: str, originals: list[str]) -> Problem | None:
    """For a text block that says of itself that it is an exact quote."""
    if not isinstance(text, str) or holding(text, originals) is None:
        return Problem(
            path,
            "quote",
            "the text is marked as an exact quote, but it is not word for word in a cited answer",
        )
    return None


def excerpt_problem(excerpt: str, path: str, originals: list[str]) -> Problem | None:
    """For the exact excerpt of a claim."""
    if not isinstance(excerpt, str) or holding(excerpt, originals) is None:
        return Problem(path, "excerpt", "the excerpt is not word for word in a cited answer")
    return None


__all__ = [
    "excerpt_problem",
    "holding",
    "is_exact",
    "normalize",
    "quote_problem",
    "quoted_runs",
]

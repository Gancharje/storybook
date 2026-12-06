"""Exact quotes: a programmatic check, mandatory before any reviewer reads.

A quote is exact when it is, character for character, part of an original.
Two things are equal on purpose: the same character written in another Unicode
form, and a run of whitespace -- the text of a person may hold a line break or
two spaces where the model shows one. Nothing else is forgiven: not a changed
letter, not another punctuation mark, not another case. A paraphrase is never
an exact quote.

The check needs the originals of the answers a block or a claim cites. When
none can be read, the quote is refused: a quote nobody can compare is not
verified.
"""

from __future__ import annotations

import unicodedata

from travelbook.contracts.problems import Problem


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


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


__all__ = ["excerpt_problem", "holding", "is_exact", "normalize", "quote_problem"]

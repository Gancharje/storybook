"""What the contract of the writing cannot say: checked here, against the
input the model was given for one unit.

The contract of L5 says the shape. Whether a block fills a text spec of the
unit, whether it cites evidence the unit may cite, whether a quote is exact,
whether the text has the size of its band: that is the work of this module.
Nothing here reads the database and nothing here decides what a text means:
every rule is a fact of references, of types and of counts.

* Every text spec expected of the unit is filled by exactly one block, and no
  block names a spec the unit does not have (``spec_local_id``). A block
  carries no role and scope of its own: they are those of the text spec it
  fills (architecture review, section 14.2).
* A block cites only what exists, is still the trip's, the user did not
  exclude, and the unit may cite: the sources of its text spec and of the
  unit, and what the unit or a text of it is about. Nothing else: a source
  from anywhere else is a new fact, and is refused (N12).
* A block that says of itself that it is an exact quote is word for word in a
  cited answer. A quote (T06) and a speech (T08) are exact quotes: a paraphrase
  is written as another type. And a passage a block puts in quotes is word for
  word in a cited answer too, exact_quote or not: quotation marks say that
  these are somebody's words. A quote nobody can compare is not verified.
* The length is inside the word band of the text, as the snapshot states it.
* A protected source that only this unit cites is cited by a block: the
  material the user protected does not vanish between the plan and the text.
* Nothing is silently cut: a text is refused whole, never clipped. Nothing of
  the layout is written: no field, and no position or size in a text.

What is not checked, because only a reader can: whether a text invents a
feeling, an action or a chronology under valid references (N06), whether it
repeats its neighbour, whether it respects the voice. That is the review of
L5 (PR-18) and the human gate: a valid reference is not proof of a fact.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from travelbook.contracts.checks import (
    envelope_problems,
    members,
    unstorable,
    unstorable_message,
)
from travelbook.contracts.problems import Problem, Problems
from travelbook.contracts.quotes import holding, normalize, quote_problem, quoted_runs
from travelbook.core.refs import Ref
from travelbook.editorial.snapshot import thaw

# The fields of the layout are those of the plan: the same fields are refused
# here, with the words of a write.
from travelbook.editorial.validation import LAYOUT_FIELDS

if TYPE_CHECKING:
    from travelbook.editorial.writing import Expected, WriteInput

SCHEMA = "l5_write"
MESSAGE = "The text does not satisfy the contract."

# The zero-width characters that separate like a space when the words of a
# text are counted (the stored text keeps them as they were typed).
_SEPARATORS = {ord("\u200b"): " ", ord("\u200c"): " ", ord("\u200d"): " "}

# The types whose text is an exact quote by what the catalog says of them.
QUOTE_TYPES = frozenset({"T06", "T08"})

# The word bands are approximate (spec/03): a text within this share of a
# band's width is admitted on either side of it, by at least one word. The
# bands in a snapshot are estimates, not the measured ones; those come with
# the template library (PR-23) and are re-validated against it (ADR-0046).
BAND_TOLERANCE = 0.1


def band_admits(words: tuple[int, int]) -> tuple[int, int]:
    """What a band admits: ``[low, high]`` widened on either side by the
    tolerance of the bands -- a tenth of the band's width, at least one word.
    A text has at least one word: nothing is admitted below that."""
    low, high = words
    slack = max(1, round(BAND_TOLERANCE * (high - low)))
    return (max(1, low - slack), high + slack)


# A position or a size written in words: an axis with a number, two to four
# numbers in brackets, the names of a box. The plan is held to the same rule
# by its own validator; the pattern is stated here for the text of a write.
_COORDINATES = re.compile(
    r"\b[xy]\s*[=:]\s*-?\d"
    r"|\[\s*-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?\s*(?:,\s*-?\d+(?:\.\d+)?\s*){0,2}\]"
    r"|\bbbox\b|\brect_mm\b|\b[xy]_mm\b"
)


@dataclass(frozen=True, slots=True)
class Block:
    """One block as it was read: the text spec it fills and its references are
    canonical. ``quote_range`` is where a verified exact quote lies in the
    original it was compared with, to be stored with the block."""

    spec: Expected
    text: str
    sources: tuple[Ref, ...]
    visuals: tuple[Ref, ...]
    exact_quote: bool
    quote_range: tuple[int, int] | None = None


@dataclass(frozen=True, slots=True)
class ReadWrite:
    """The writing as it was read. Complete only when no problem was found."""

    unit: Ref | None
    # In the order of the text specs of the unit.
    blocks: tuple[Block, ...]


# What comes back when the contract itself was not satisfied.
_EMPTY = ReadWrite(None, ())


def count_words(text: str) -> int:
    """The words of a text: runs of characters without whitespace in which
    there is a letter or a digit. A dash, an ellipsis or a bracket mark that
    stands alone is not a word; ``кто-то`` and ``10:30`` each are one. The
    zero-width characters U+200B–U+200D separate like a space: they do not
    join two words into one."""
    return sum(
        1
        for token in text.translate(_SEPARATORS).split()
        if any(unicodedata.category(char)[0] in "LN" for char in token)
    )


def _layout_fields(plain: dict) -> list[Problem]:
    """The fields of the layout, wherever they are written. The contract
    refuses each one as an unknown field; they are named here so that the
    repair is told why."""
    return [
        Problem(
            where,
            "layout",
            "the writing does not decide the layout; no template, page, font, "
            "size or coordinate is written here",
        )
        for key, _value, where, _container, _draft in members(plain)
        if key in LAYOUT_FIELDS
    ]


def _layout_in_text(plain: dict) -> list[Problem]:
    """A position or a size written inside a text."""
    return [
        Problem(f"$.blocks[{index}].text", "layout", "the text states a position or a size")
        for index, block in enumerate(plain["blocks"])
        if isinstance(block.get("text"), str) and _COORDINATES.search(block["text"])
    ]


def _not_supplied(ref: Ref, source: WriteInput) -> tuple[str, str]:
    """Why ``ref`` is not evidence this write can use."""
    if ref in source.view.excluded:
        return "excluded", f"{ref} was excluded by the user and is not used"
    return "new_ref", f"{ref} is not supplied by the input of this write"


def _cited(values: list, at: str, source: WriteInput, problems: Problems) -> list[Ref]:
    found = []
    for index, value in enumerate(values):
        place = f"{at}[{index}]"
        ref = Ref.parse(value)  # the contract said that it is written correctly
        if ref not in source.view.usable:
            problems.add(place, *_not_supplied(ref, source))
        elif ref not in source.citable:
            problems.add(place, "source", f"{ref} is not evidence this unit may cite")
        else:
            found.append(ref)
    return found


def _linked(values: list, at: str, source: WriteInput, problems: Problems) -> list[Ref]:
    found = []
    for index, value in enumerate(values):
        place = f"{at}[{index}]"
        ref = Ref.parse(value)
        if ref not in source.view.usable:
            problems.add(place, *_not_supplied(ref, source))
        elif ref not in source.visuals:
            problems.add(
                place,
                "visual",
                f"{ref} is not a visual this unit may link: one of its visual requests, "
                "or a photo one of them shows",
            )
        else:
            found.append(ref)
    return found


def _quote(
    block: dict, spec: Expected, sources: list[Ref], at: str, source: WriteInput, problems: Problems
) -> tuple[int, int] | None:
    """A block that says it is an exact quote is word for word in a cited
    answer; a quote and a speech say it. And whatever the block says of
    itself, a passage it puts in quotes is somebody's words: word for word in
    an answer it cites. Returns where the verified exact quote lies in its
    original, to be stored with the block: the first place of the text in the
    original, as both are normalised; None when the block is not an exact
    quote, or the quote was not verified."""
    originals = [source.originals[ref] for ref in sources if ref in source.originals]
    place = None
    if not block["exact_quote"]:
        if spec.type in QUOTE_TYPES:
            problems.add(
                f"{at}.exact_quote",
                "quote",
                f"a {spec.type} text is an exact quote: its words are in a cited answer and "
                "exact_quote is true; a paraphrase is a T05 or T07 text with exact_quote=false",
            )
    elif not originals:
        problems.add(
            f"{at}.text",
            "quote",
            "the text is marked as an exact quote, but none of its sources is an answer "
            "with an original text",
        )
    else:
        found = quote_problem(block["text"], f"{at}.text", originals)
        if found is not None:
            problems.add(found.path, found.code, found.message)
        else:
            # The quote is verified: keep where it lies, so that a later
            # reader can compare it with the original from the stored rows.
            said = normalize(block["text"])
            start = normalize(holding(block["text"], originals)).find(said)
            if start >= 0:
                place = (start, start + len(said))
    for run in quoted_runs(block["text"]):
        if holding(run, originals) is None:
            # The refusal names the passage, and only its start: a long
            # passage does not make a long failure. It says what the prompt
            # says: a title, a name or a sign is written without quotation
            # marks.
            shown = run if len(run) <= 60 else run[:60] + "…"
            problems.add(
                f"{at}.text",
                "quote",
                f"the text quotes «{shown}», and the passage is in no original text of the "
                "answers this block cites; a title, a name or a sign is written without "
                f"quotation marks (text spec {spec.local_id})",
            )
    return place


def _length(text: str, spec: Expected, at: str, problems: Problems) -> None:
    admitted_low, admitted_high = band_admits(spec.words)
    words = count_words(text)
    if not admitted_low <= words <= admitted_high:
        slack = admitted_high - spec.words[1]
        problems.add(
            f"{at}.text",
            "word_band",
            f"the text has {words} words; the {spec.band} band of a {spec.type} {spec.role} "
            f"text is {spec.words[0]} to {spec.words[1]} words, and a text within {slack} "
            f"word{'s' if slack != 1 else ''} of it is accepted",
        )
    # What the records of a trip and the texts of components cannot keep as
    # it was typed: a lone surrogate, a control character, a bidirectional
    # one. Every other format character is kept as it was typed.
    held = unstorable(text)
    if held is not None:
        problems.add(f"{at}.text", "text", unstorable_message("the text", held))


def _repeats_issue(text: str, at: str, source: WriteInput, problems: Problems) -> None:
    """A repair is told what a review found as a fact to observe. The wording
    of an issue is never text of the book: a text that repeats four or more
    words of an explanation or of a suggestion, one after the other, is
    refused."""
    said = normalize(text)
    for issue in source.issues:
        for field in ("explanation", "suggestion"):
            wording = normalize(str(issue.get(field) or ""))
            if count_words(wording) >= 4 and wording in said:
                problems.add(
                    f"{at}.text",
                    "repeats_issue",
                    "the text repeats the wording of a review issue; an issue is "
                    "there to be observed, not quoted",
                )


def read_write(response: Mapping, source: WriteInput) -> tuple[list[Problem], ReadWrite]:
    """The problems of a writing against the input it was made from, and the
    writing as it was read: complete only when there are none."""
    plain = thaw(response)
    problems = Problems()
    layout = _layout_fields(plain)
    if layout:
        # A field of the layout is reported for what it is, not once more as
        # a field the contract does not know.
        named = {problem.path for problem in layout}
        problems.extend(layout)
        problems.extend(
            problem
            for problem in envelope_problems(SCHEMA, plain)
            if not (problem.code == "unknown_field" and problem.path in named)
        )
        return problems.items, _EMPTY  # the shape first
    problems.extend(envelope_problems(SCHEMA, plain))
    if problems:
        return problems.items, _EMPTY  # the shape first
    if plain["unit_ref"] != str(source.ref):
        problems.add(
            "$.unit_ref",
            "unit",
            f"this output was asked for {source.ref}, and it names {plain['unit_ref']}",
        )
        return problems.items, _EMPTY
    problems.extend(_layout_in_text(plain))

    expected = {text.local_id: text for text in source.expected}
    places: dict[str, list[int]] = {}
    for index, block in enumerate(plain["blocks"]):
        spec = expected.get(block["spec_local_id"])
        if spec is None:
            problems.add(
                f"$.blocks[{index}].spec_local_id",
                "unknown_spec",
                f"{block['spec_local_id']!r} is not a text spec of this unit; it is one of: "
                + ", ".join(expected),
            )
        else:
            places.setdefault(spec.local_id, []).append(index)
    for spec_local_id, where in places.items():
        for index in where[1:]:
            problems.add(
                f"$.blocks[{index}].spec_local_id",
                "duplicate_spec",
                f"text spec {spec_local_id!r} is filled twice (first at $.blocks[{where[0]}]); "
                "every text spec takes one block",
            )

    by_spec: dict[str, Block] = {}
    cited: set[Ref] = set()
    for index, block in enumerate(plain["blocks"]):
        spec = expected.get(block["spec_local_id"])
        if spec is None or places[spec.local_id][0] != index:
            continue
        at = f"$.blocks[{index}]"
        sources = _cited(block["source_refs"], f"{at}.source_refs", source, problems)
        visuals = _linked(block["visual_links"], f"{at}.visual_links", source, problems)
        quote_range = _quote(block, spec, sources, at, source, problems)
        _length(block["text"], spec, at, problems)
        if source.issues:
            _repeats_issue(block["text"], at, source, problems)
        cited.update(sources)
        by_spec[spec.local_id] = Block(
            spec, block["text"], tuple(sources), tuple(visuals), block["exact_quote"], quote_range
        )
    for spec in source.expected:
        if spec.local_id not in places:
            problems.add(
                "$.blocks",
                "missing_spec",
                f"no block fills the text spec {spec.local_id!r} ({spec.type} {spec.role}); "
                "every text spec takes one block",
            )
    for ref in source.sole:
        if ref not in cited:
            problems.add(
                "$.blocks",
                "protected",
                f"{ref} is protected by the user and no other unit cites it: "
                "a block has to cite it",
            )
    read = ReadWrite(
        Ref.parse(plain["unit_ref"]),
        tuple(by_spec[spec.local_id] for spec in source.expected if spec.local_id in by_spec),
    )
    return problems.items, read


def write_problems(response: Mapping, source: WriteInput) -> list[Problem]:
    """What is wrong with a writing for this input, in the order of the output."""
    return read_write(response, source)[0]


def write_validator(source: WriteInput):
    """The same, as the ``validate`` the gateway calls (``Validator``)."""
    return lambda response: write_problems(response, source)


__all__ = [
    "BAND_TOLERANCE",
    "MESSAGE",
    "QUOTE_TYPES",
    "SCHEMA",
    "Block",
    "ReadWrite",
    "band_admits",
    "count_words",
    "read_write",
    "write_problems",
    "write_validator",
]

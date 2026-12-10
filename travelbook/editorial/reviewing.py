"""The review of L5: the whole manuscript read against what it cites.

The reviewer is a call of its own, apart from the writer (spec/01, spec/03).
It is given the plan in force, the complete manuscript in the order of the
plan, and the originals the text cites -- the records of the snapshot, as the
writer saw them and not a summary of them -- and answers with issues. Two
messages, as for the plan and the writing: the system message is trusted (the
common part of the runtime prompts, the part of the review, the output schema
and the version of the prompt); the user message is data only.

What the model says is a finding of the model, and is kept as one. ``proven``
on an issue means that the code checked it against the originals and found it
true; an issue the code could not check, or found not to be true, stays
unproven: the reviewer's remark. Nothing here approves a text ("model reviewer
not proof, human gate").

What the code proves, and refuses, is a fact of references and of characters:

* Every ``unit_ref`` is a unit of the plan in force and every text spec named
  is one of that unit; every source an issue cites exists and was not
  excluded. Anything else is refused (422) before anything is stored.
* ``invented_quote`` is proven when words the text gives as a quote -- a block
  that says it is an exact quote, or a passage it sets in quotation marks --
  are in none of the answers cited for that text. The exact quote check of
  the writer (``write_validation``) is what every stored block passed already;
  this one reads the quote the reviewer says was invented.
* ``invented_quote`` is the code's own as well: every passage a text sets in
  quotation marks is compared with the answers the text cites, and one that
  is in none of them is an issue of the review whether or not the model
  reported one. What the code can prove, the code does not leave to a
  self-declaration of the model.
* ``missing_protected`` is proven when a source the user protected is cited
  by no text. The code looks for that itself: such a source is an issue of
  the review whether or not the model reported it.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import cache
from typing import TYPE_CHECKING, Any

from django.db import IntegrityError, transaction

from travelbook.contracts.checks import envelope_problems, named, unstorable
from travelbook.contracts.loader import digest, prompt, prompt_next, schema
from travelbook.contracts.problems import Problem, Problems, refusal
from travelbook.contracts.quotes import holding, quoted_runs
from travelbook.core.errors import conflict, unprocessable
from travelbook.core.refs import Ref
from travelbook.editorial.manuscript import (
    PLANNED,
    PROTECTED_MESSAGE,
    manuscripts_in_force,
)
from travelbook.editorial.models import EditorialPlan, Review
from travelbook.editorial.refs import unit_ref
from travelbook.editorial.services import current_plan, ordered_units
from travelbook.editorial.snapshot import Snapshot, thaw
from travelbook.editorial.writing import (
    CITED_KINDS,
    EVIDENCE_NAMES,
    NEXT_SEPARATOR,
    observation_record,
)
from travelbook.gateway.interface import Completer, Prompt
from travelbook.trips import services as trips

if TYPE_CHECKING:
    from travelbook.editorial.models import Manuscript

OPERATION = "l5_review"
COMMON = "common"
SCHEMA = "l5_review"
# The one request of the review is about the whole manuscript.
SELECTOR = "global"
# Characters of the user message a review is sent within, at most (as for the
# plan and the writing: the gateway holds the true bound in tokens, PR-07).
INPUT_CHAR_BUDGET = 300_000
MESSAGE = "The review does not satisfy the contract."
# What an input that does not fit one call is told: it says what does not
# fit, and never blames the contract for an input of this size. Nothing is
# cut and nothing is batched: a manuscript too big for one review is refused
# whole (ADR-0047).
TOO_LARGE_MESSAGE = "The manuscript does not fit one review call: nothing is cut."
CHANGED = "The text changed since the review was made."

# The issue codes of the contract. One of them is cured only by a new plan
# where no unit can cite the source (``flow``); every other is cured by
# writing the unit again.
CODES = (
    "unsupported_fact",
    "invented_quote",
    "scope_error",
    "repetition",
    "voice",
    "contradiction",
    "visual_duplication",
    "generic_filler",
    "missing_protected",
)
REWRITE_CODES = frozenset(CODES) - {"missing_protected"}
SEVERITIES = ("critical", "major", "minor")
CRITICAL = "critical"
MISSING_PROTECTED = "missing_protected"

PROOF_EXACT = (
    "the text says it is an exact quote and is not word for word in the "
    "original of any answer cited for it"
)
PROOF_QUOTED = "words the text sets in quotation marks are in no answer cited for this text"
PROOF_PROTECTED = "a source the user protected is cited by no text of the manuscript"
CITE_SUGGESTION = "Cite the protected source in a text of a unit that carries it."
QUOTE_SUGGESTION = (
    "Write the words of an answer this text cites, or do not give them as a quotation."
)
QUOTE_FOUND = "The passage «{run}» of this text is in no answer cited for it."

# Who found an issue: the model, or the code on its own.
MODEL = "model"
CODE = "code"

# What a visual link of a block may name, as in the writing.
_LINK_KINDS = ("request", "component", "asset")


@cache
def prompt_version() -> str:
    """The versions of the two prompt files of the review, joined: the SHA-256
    of ``common.md``, then that of the review's role text -- the copied
    version and, when one is written, its next version hashed together with
    the separator that sets it apart, as the writer's version is. The hash of
    the copied version itself never changes; the versions baseline
    (``loader.next_versions``) pins the next version's file."""
    copied = prompt(OPERATION)
    following = prompt_next(OPERATION)
    if following is None:
        role = copied[1]
    else:
        role = hashlib.sha256(
            (copied[0] + NEXT_SEPARATOR + following[0]).encode("utf-8")
        ).hexdigest()
    return f"{prompt(COMMON)[1]}+{role}"


@cache
def _supplied() -> str:
    """What the contract asks to supply with the prompt: the output schema,
    with the issue codes and the severities, and the version of the prompt."""
    contract = schema(SCHEMA)
    output = json.dumps(contract, ensure_ascii=False, separators=(",", ":"), default=dict)
    return f"Output schema ({contract['$id']}):\n{output}\n\nPrompt version: {prompt_version()}"


@cache
def system_text() -> str:
    """The trusted message: the common part, then the review and its next
    version behind the neutral separator, then what is supplied with them."""
    parts = [prompt(COMMON)[0], prompt(OPERATION)[0]]
    following = prompt_next(OPERATION)
    if following is not None:
        parts.append(NEXT_SEPARATOR + following[0])
    parts.append(_supplied())
    return "\n\n".join(parts)


def _dumps(value: Any) -> str:
    """One JSON object, as compact as it goes, with its keys in order: the
    same manuscript and evidence are always the same text, and the same hash."""
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True
    )


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- The issue --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Issue:
    """One issue of a review, as read. ``proven`` says that the code checked
    it against the originals and found it so; ``proof`` says what it checked.
    ``origin`` says who found it."""

    code: str
    severity: str
    unit: Ref | None  # None for an issue of the whole manuscript
    spec: str | None
    sources: tuple[Ref, ...]
    explanation: str
    suggestion: str
    proven: bool = False
    proof: str | None = None
    origin: str = MODEL

    def as_json(self) -> dict[str, Any]:
        return {
            "origin": self.origin,
            "code": self.code,
            "severity": self.severity,
            "unit_ref": str(self.unit) if self.unit is not None else None,
            "text_spec_local_id": self.spec,
            "source_refs": [str(ref) for ref in self.sources],
            "explanation": self.explanation,
            "suggestion": self.suggestion,
            "proven": self.proven,
            "proof": self.proof,
        }


@dataclass(frozen=True, slots=True)
class ReadReview:
    """The review as it was read. Complete only when no problem was found."""

    issues: tuple[Issue, ...]
    summary: str


_EMPTY = ReadReview((), "")


@dataclass(frozen=True, slots=True)
class ReviewedText:
    """One block of the text in force, as the review needs it."""

    spec_local_id: str
    text: str
    exact_quote: bool
    sources: tuple[Ref, ...]


# --- The input of the review -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ReviewInput:
    """What one call of the review is given, and what the code checks an
    answer against."""

    system: str
    user: str
    plan: EditorialPlan
    # The writes in force of the plan, in the order of the plan.
    manuscripts: tuple[Manuscript, ...]
    # ``unit_ref`` -> the local IDs of the text specs of the unit.
    specs: Mapping[str, tuple[str, ...]]
    # ``(unit_ref, spec local id)`` -> the text in force.
    texts: Mapping[tuple[str, str], ReviewedText]
    # The original text of each answer the review was given and that has one.
    originals: Mapping[Ref, str]
    usable: frozenset[Ref]
    excluded: frozenset[Ref]
    # What the user protected and no text cites.
    uncited: tuple[Ref, ...]
    prompt_version: str
    schema_digest: str
    # SHA-256 of the user message: of what was sent as data.
    input_hash: str
    # SHA-256 of the text in force that is reviewed.
    manuscript_hash: str

    def prompt(self) -> Prompt:
        return Prompt(
            operation=OPERATION,
            prompt_version=self.prompt_version,
            system=self.system,
            user=self.user,
            selector=SELECTOR,
        )

    def problems(self, response: Mapping) -> list[Problem]:
        """The validator the gateway calls: the review against this input."""
        return read_review(response, self)[0]


def text_hash(plan: EditorialPlan, in_force: Mapping) -> str:
    """The hash of the text in force of a plan: which unit, which text spec,
    the content hash of each component and what each block cites -- its
    references sorted, for their order is no part of what the text says --
    the whole in the order of the plan. It changes when the words or the
    citations change: a repair that only adds what it had to cite is
    reviewed on its own, for the approval binds this hash to the text it
    names."""
    rows = [
        [
            str(unit_ref(unit)),
            [
                [
                    block.spec.local_id,
                    block.component.content_hash,
                    sorted(block.component.request.source_refs),
                ]
                for block in in_force[unit.pk].blocks.all()
            ],
        ]
        for unit in ordered_units(plan)
        if unit.pk in in_force
    ]
    return _sha256(_dumps(rows))


def build_review_input(
    plan: EditorialPlan,
    snapshot: Snapshot | Mapping,
    *,
    in_force: Mapping | None = None,
    budget: int = INPUT_CHAR_BUDGET,
) -> ReviewInput:
    """The input of the review for the manuscript in force of a plan.

    Raises 422 ``invalid_input`` before anything is paid for: the plan or a
    text names a record the snapshot does not supply, or the input does not
    fit ``budget`` characters. Nothing is cut.
    """
    if not isinstance(budget, int) or budget <= 0:
        raise ValueError("the input bound is a positive number of characters")
    view = snapshot if isinstance(snapshot, Snapshot) else Snapshot(snapshot)
    units = ordered_units(plan)
    found = manuscripts_in_force(plan) if in_force is None else in_force

    specs: dict[str, tuple[str, ...]] = {}
    texts: dict[tuple[str, str], ReviewedText] = {}
    wanted: set[Ref] = set()
    manuscript = []
    for unit in units:
        ref = str(unit_ref(unit))
        local = tuple(spec.local_id for spec in unit.texts.all())
        specs[ref] = local
        written = found.get(unit.pk)
        blocks = []
        for block in written.blocks.all() if written is not None else ():
            sources = tuple(Ref.parse(value) for value in block.component.request.source_refs)
            local_id = block.spec.local_id
            texts[(ref, local_id)] = ReviewedText(
                local_id, block.component.text, block.exact_quote, sources
            )
            wanted |= set(sources)
            wanted |= {
                Ref.parse(value)
                for value in block.visual_links
                if Ref.parse(value).kind in _LINK_KINDS
            }
            blocks.append(
                {
                    "spec_local_id": local_id,
                    "type": block.component.type,
                    "role": block.component.role,
                    "text": block.component.text,
                    "source_refs": [str(source) for source in sources],
                    "exact_quote": block.exact_quote,
                    "visual_links": list(block.visual_links),
                }
            )
        manuscript.append(
            {"unit_ref": ref, "order": unit.order, "kind": unit.kind, "texts": blocks}
        )
        # What the plan says the unit is about, may cite and may show.
        wanted |= {Ref.parse(value) for value in unit.source_refs}
        wanted |= {Ref.parse(value) for value in unit.visual_request_refs}
        for spec in unit.texts.all():
            wanted |= {Ref.parse(value) for value in spec.source_refs}
            wanted |= {Ref.parse(spec.subject_ref), Ref.parse(spec.scope_ref)}
    wanted |= set(view.protected)
    gone = sorted(str(ref) for ref in wanted if ref not in view.usable)
    if gone:
        raise unprocessable(
            "invalid_input", MESSAGE, {"plan_id": str(plan.id), "not_supplied": gone}
        )

    evidence: dict[str, list] = {name: [] for name in (*EVIDENCE_NAMES.values(), "visual_requests")}
    originals: dict[Ref, str] = {}
    for ref in sorted(wanted, key=str):
        record = (
            observation_record(view, ref) if ref.kind == "observation" else view.records.get(ref)
        )
        if not isinstance(record, dict):
            continue
        if ref.kind in EVIDENCE_NAMES:
            evidence[EVIDENCE_NAMES[ref.kind]].append(record)
        if ref.kind == "request":
            evidence["visual_requests"].append(record)
        if ref.kind == "answer" and isinstance(record.get("text"), str) and record["text"]:
            originals[ref] = record["text"]

    cited: set[Ref] = set()
    for text in texts.values():
        cited |= set(text.sources)
    uncited = tuple(ref for ref in view.protected if ref.kind in CITED_KINDS and ref not in cited)

    data = {
        "language": view.language,
        "plan": {
            "title": plan.title,
            "motif": plan.motif or None,
            "voice": plan.voice,
            "concept": plan.concept,
            "exclusions": plan.exclusions,
            "units": [
                {
                    "unit_ref": str(unit_ref(unit)),
                    "order": unit.order,
                    "kind": unit.kind,
                    "scope_ref": unit.scope_ref,
                    "source_refs": list(unit.source_refs),
                    "protected_refs": list(unit.protected_refs),
                    "representation_preference": unit.representation_preference,
                    "intent": unit.intent,
                    "text_specs": [
                        {
                            "spec_local_id": spec.local_id,
                            "type": spec.type,
                            "role": spec.role,
                            "subject_ref": spec.subject_ref,
                            "scope_ref": spec.scope_ref,
                            "source_refs": list(spec.source_refs),
                            "word_band": spec.word_band,
                            "purpose": spec.purpose,
                        }
                        for spec in unit.texts.all()
                    ],
                }
                for unit in units
            ],
        },
        "manuscript": manuscript,
        "evidence": evidence,
        "protected_refs": [str(ref) for ref in view.protected],
        "excluded_refs": sorted(str(ref) for ref in view.excluded),
    }
    user = _dumps(data)
    if len(user) > budget:
        raise unprocessable(
            "invalid_input", TOO_LARGE_MESSAGE, {"characters": len(user), "bound": budget}
        )
    return ReviewInput(
        system=system_text(),
        user=user,
        plan=plan,
        manuscripts=tuple(found[unit.pk] for unit in units if unit.pk in found),
        specs=specs,
        texts=texts,
        originals=originals,
        usable=frozenset(view.usable),
        excluded=frozenset(view.excluded),
        uncited=uncited,
        prompt_version=prompt_version(),
        schema_digest=digest(SCHEMA),
        input_hash=_sha256(user),
        manuscript_hash=text_hash(plan, found),
    )


# --- Reading the review --------------------------------------------------------------------


def _not_supplied(ref: Ref, source: ReviewInput) -> tuple[str, str]:
    """Why ``ref`` is not evidence a review may cite."""
    if ref in source.excluded:
        return "excluded", f"{ref} was excluded by the user and is not evidence"
    return "source", f"{ref} is not supplied to this review"


def _words_problems(path: str, value: str, problems: Problems) -> None:
    """The words of a review are stored as they came and shown to a person:
    one character the records cannot keep as it was typed refuses the review
    whole -- the shared rule of the contracts, said here with its name."""
    character = unstorable(value)
    if character is not None:
        problems.add(
            path,
            "text",
            f"the text holds {named(character)}, which the records of a trip "
            "cannot keep as it was typed",
        )


def read_review(response: Mapping, source: ReviewInput) -> tuple[list[Problem], ReadReview]:
    """The problems of a review against the input it was made from, and the
    review as it was read: complete only when there are none."""
    plain = thaw(response)
    problems = Problems()
    problems.extend(envelope_problems(SCHEMA, plain))
    if problems:
        return problems.items, _EMPTY  # the shape first
    issues: list[Issue] = []
    seen: set[tuple[str, str | None, str]] = set()
    for index, issue in enumerate(plain["issues"]):
        at = f"$.issues[{index}]"
        unit = issue["unit_ref"]
        if unit not in source.specs:
            problems.add(
                f"{at}.unit_ref",
                "unit",
                f"{unit} is not a unit of the plan in force; it is one of: "
                + ", ".join(source.specs),
            )
            continue
        spec = issue["text_spec_local_id"]
        if spec is not None and spec not in source.specs[unit]:
            problems.add(
                f"{at}.text_spec_local_id",
                "spec",
                f"{spec!r} is not a text spec of {unit}; it is one of: "
                + ", ".join(source.specs[unit]),
            )
            continue
        refs = []
        for position, value in enumerate(issue["source_refs"]):
            ref = Ref.parse(value)  # the contract said that it is written correctly
            if ref not in source.usable:
                problems.add(f"{at}.source_refs[{position}]", *_not_supplied(ref, source))
            else:
                refs.append(ref)
        _words_problems(f"{at}.explanation", issue["explanation"], problems)
        _words_problems(f"{at}.suggestion", issue["suggestion"], problems)
        if (unit, spec, issue["code"]) in seen:
            problems.add(at, "duplicate", "this issue is reported twice")
            continue
        seen.add((unit, spec, issue["code"]))
        issues.append(
            Issue(
                issue["code"],
                issue["severity"],
                Ref.parse(unit),
                spec,
                tuple(refs),
                issue["explanation"],
                issue["suggestion"],
            )
        )
    _words_problems("$.summary", plain["summary"], problems)
    return problems.items, ReadReview(tuple(issues), plain["summary"])


def _quote_proof(issue: Issue, source: ReviewInput) -> str | None:
    """What makes ``invented_quote`` true as a fact of characters, or None
    when the code cannot say so: the words of the text the issue names, or of
    every text of its unit, that are given as a quote and are in none of the
    answers the manuscript cites -- the words of an answer another unit cites
    are no invention either."""
    unit = str(issue.unit)
    specs = (issue.spec,) if issue.spec is not None else source.specs[unit]
    texts = [source.texts[(unit, spec)] for spec in specs if (unit, spec) in source.texts]
    originals = list(dict.fromkeys(source.originals.values()))
    if not originals:
        return None  # nothing to compare the quote with
    for text in texts:
        if text.exact_quote:
            if holding(text.text, originals) is None:
                return PROOF_EXACT
            continue
        for run in quoted_runs(text.text):
            if holding(run, originals) is None:
                return PROOF_QUOTED
    return None


def _protected_proof(issue: Issue, source: ReviewInput) -> str | None:
    """What makes ``missing_protected`` true: a source the issue names that
    is protected and cited by no text; or, when it names none, any such
    source."""
    uncited = set(source.uncited)
    if any(ref in uncited for ref in issue.sources) or (not issue.sources and uncited):
        return PROOF_PROTECTED
    return None


def prove(issue: Issue, source: ReviewInput) -> Issue:
    """The same issue, marked proven when the code found it so. An issue of a
    kind the code does not check is the model's alone."""
    proof = None
    if issue.code == "invented_quote":
        proof = _quote_proof(issue, source)
    elif issue.code == MISSING_PROTECTED:
        proof = _protected_proof(issue, source)
    return issue if proof is None else replace(issue, proven=True, proof=proof)


def code_issues(source: ReviewInput) -> list[Issue]:
    """What the code found without the model: every protected source no text
    cites, and every passage a text gives as a quotation that is in none of
    the answers the manuscript cites -- whether or not the text says of
    itself that it is an exact quote, and whether or not the reviewer said a
    word about it. Proven, and needing no reviewer to say so."""
    issues = [
        Issue(
            MISSING_PROTECTED,
            CRITICAL,
            None,
            None,
            (ref,),
            PROTECTED_MESSAGE,
            CITE_SUGGESTION,
            proven=True,
            proof=PROOF_PROTECTED,
            origin=CODE,
        )
        for ref in source.uncited
    ]
    originals = list(dict.fromkeys(source.originals.values()))
    if not originals:
        return issues  # nothing the quotation could be compared with
    for (unit, spec), text in source.texts.items():
        # The issue names the answers the text cites (its unit's, when it
        # names none); the comparison is with every original the manuscript
        # cites -- the words of an answer another unit cites are no invention
        # either.
        answers = [ref for ref in text.sources if ref in source.originals]
        if not answers:
            answers = sorted(
                {
                    ref
                    for (other, _spec), other_text in source.texts.items()
                    if other == unit
                    for ref in other_text.sources
                    if ref in source.originals
                },
                key=str,
            )
        for run in quoted_runs(text.text):
            if holding(run, originals) is None:
                issues.append(
                    Issue(
                        "invented_quote",
                        CRITICAL,
                        Ref.parse(unit),
                        spec,
                        tuple(answers),
                        QUOTE_FOUND.format(run=run),
                        QUOTE_SUGGESTION,
                        proven=True,
                        proof=PROOF_QUOTED,
                        origin=CODE,
                    )
                )
    return issues


def _again(earlier: Review, trip, source: ReviewInput) -> Review:
    """The review this model call already made, or that was already made of
    this very text: the same answer delivered twice is one review."""
    if earlier.plan_id != source.plan.id or earlier.plan.trip_id != trip.pk:
        raise ValueError("this review was made for another trip or plan")
    return earlier


# --- Storing the review ------------------------------------------------------------------------


def apply_review(
    trip,
    response: Mapping,
    *,
    source: ReviewInput,
    model_call_id,
    expected_revision: int | None = None,
) -> Review:
    """Store the review ``response`` of the text in force, in the revision in
    force.

    The review is checked again here, against the input it was made from:
    nothing is stored that the validators refuse (422 ``invalid_contract``).
    A review made for another revision, for a plan that was replaced, or for
    a text that was rewritten since gets 409 and nothing is stored. One text
    of a plan is reviewed once: called again for the same text, this returns
    that review.
    """
    try:
        with transaction.atomic():
            earlier = (
                Review.objects.select_related("plan").filter(model_call_id=model_call_id).first()
            )
            if earlier is not None:
                return _again(earlier, trip, source)
            revision = trips.revision_in_force(trip, expected_revision=expected_revision)
            plan = source.plan
            if plan.revision_id != revision.pk:
                raise conflict(
                    "The review was made for an earlier revision of this trip.",
                    {"revision": revision.number},
                )
            in_force = current_plan(trip, revision=revision.number)
            if in_force is None or in_force.pk != plan.pk:
                raise conflict(PLANNED, {"plan_id": str(plan.id)})
            # The text reviewed is still the text in force: keyed on the words
            # and the citations (R2), never on the rows that hold them -- the
            # same words written again are one text, whatever row keeps them.
            now = manuscripts_in_force(plan)
            if text_hash(plan, now) != source.manuscript_hash:
                raise conflict(CHANGED, {"plan_id": str(plan.id)})
            problems, read = read_review(response, source)
            if problems:
                raise refusal(problems, message=MESSAGE)
            reviewed = Review.objects.filter(
                plan=plan, manuscript_hash=source.manuscript_hash
            ).first()
            if reviewed is not None:
                return reviewed
            issues = [prove(issue, source).as_json() for issue in read.issues]
            issues += [issue.as_json() for issue in code_issues(source)]
            # The reviews of a plan form a line; the last one is locked while
            # the next is appended to it.
            latest = (
                Review.objects.select_for_update().filter(plan=plan).order_by("-number").first()
            )
            return Review.objects.create(
                plan=plan,
                number=1 if latest is None else latest.number + 1,
                model_call_id=model_call_id,
                input_hash=source.input_hash,
                prompt_version=source.prompt_version,
                schema_digest=source.schema_digest,
                manuscript_hash=source.manuscript_hash,
                summary=read.summary,
                issues=issues,
                missing=[str(ref) for ref in source.uncited],
            )
    except IntegrityError:
        # Two deliveries raced: one of them stored the review of this call or
        # of this very text.
        earlier = Review.objects.filter(model_call_id=model_call_id).first()
        if earlier is None:
            earlier = Review.objects.filter(
                plan=source.plan, manuscript_hash=source.manuscript_hash
            ).first()
        if earlier is None:
            raise  # not two deliveries: something else broke a rule
        return _again(earlier, trip, source)


def _jobs():
    """The services of the job runner (PR-05), read where they are used and
    not when this module is imported: a test puts the stand-in in their
    place (``flow.jobs`` says why)."""
    from travelbook.jobs import services

    return services


def review_manuscript(
    trip,
    source: ReviewInput,
    complete: Completer,
    *,
    job,
    expected_revision: int | None = None,
) -> Review:
    """Ask the model for the review of the text in force and store what came
    back. The completer is the gateway's: it returns only an answer that
    satisfied the schema and the validator of the review, after at most one
    repair, and raises otherwise.

    The job is the runner's (PR-05), and the fence of a paid call holds here
    as it holds in the writing (PR-17): the lease is ours before the call
    and before the store, and the gateway runs it again before every
    attempt of the call, the repair included (``still_held``). What the call
    gave is kept with the job before anything is stored: a worker that dies
    between the call and the store never pays twice -- a redelivery reads
    the checkpoint and asks once."""
    kept = _kept_review(job, source)
    if kept is not None:
        # A call this job already paid for: applied, never asked again.
        _jobs().lease_is_ours(job)
        return apply_review(
            trip,
            kept["data"],
            source=source,
            model_call_id=uuid.UUID(kept["model_call_id"]),
            expected_revision=expected_revision,
        )
    _jobs().lease_is_ours(job)
    answer = complete(
        source.prompt(),
        trip=trip,
        job=job,
        schema=SCHEMA,
        validate=source.problems,
        still_held=_jobs().lease_is_ours,
    )
    # What the call gave is kept with the job before it is stored: a worker
    # that stops here is answered from the checkpoint, and a redelivery asks
    # once.
    _jobs().checkpoint(
        job,
        {
            REVIEW_KEPT: {
                "data": answer.data,
                "model_call_id": str(answer.model_call_id),
                "input_hash": source.input_hash,
            }
        },
    )
    # The lease once more before the store: the checkpoint would already
    # have refused a lost one, and a worker that loses the job between the
    # two stops here instead of storing over the next worker.
    _jobs().lease_is_ours(job)
    return apply_review(
        trip,
        answer.data,
        source=source,
        model_call_id=answer.model_call_id,
        expected_revision=expected_revision,
    )


REVIEW_KEPT = "review_answer"


def _kept_review(job, source: ReviewInput) -> Mapping[str, Any] | None:
    """What an earlier attempt of this job kept of the paid call, when it
    was made for this input. A kept answer of another input is not applied:
    the job is refused, for a checkpoint that cannot be trusted is a bug."""
    kept = (job.result or {}).get(REVIEW_KEPT)
    if kept is None:
        return None
    if not isinstance(kept, Mapping) or kept.get("input_hash") != source.input_hash:
        raise unprocessable(
            "invalid_input",
            "The call this job kept was made for another input; nothing is applied.",
            {"plan": str(source.plan.id)},
        )
    return kept


def latest_review(plan: EditorialPlan | None) -> Review | None:
    """The last review of a plan, or None when the plan was not reviewed."""
    if plan is None:
        return None
    return plan.reviews.order_by("-number").first()


def review_of_words(plan: EditorialPlan | None, in_force: Mapping) -> Review | None:
    """The review of the words in force: the newest review that read the very
    words the manuscript holds now, whatever later rounds read after it -- a
    text that returns to earlier words is the text that review read. When no
    review read them, the last review of the plan: what it found is what the
    words stand under until their own review ends."""
    if plan is None:
        return None
    words = text_hash(plan, in_force)
    found = plan.reviews.filter(manuscript_hash=words).order_by("-number").first()
    return found or latest_review(plan)


def review_result(review: Review) -> dict[str, Any]:
    """What a job of the review keeps as its result."""
    return {
        "review_id": str(review.id),
        "plan_id": str(review.plan_id),
        "number": review.number,
        "revision": review.plan.revision.number,
        "issues": review.issues,
        "missing": review.missing,
        "summary": review.summary,
    }


__all__ = [
    "CHANGED",
    "CODE",
    "CODES",
    "CRITICAL",
    "INPUT_CHAR_BUDGET",
    "MESSAGE",
    "MISSING_PROTECTED",
    "MODEL",
    "OPERATION",
    "PROOF_EXACT",
    "PROOF_PROTECTED",
    "PROOF_QUOTED",
    "REWRITE_CODES",
    "SCHEMA",
    "SEVERITIES",
    "TOO_LARGE_MESSAGE",
    "Issue",
    "ReadReview",
    "ReviewInput",
    "ReviewedText",
    "apply_review",
    "build_review_input",
    "code_issues",
    "latest_review",
    "prompt_version",
    "prove",
    "quoted_runs",
    "read_review",
    "review_manuscript",
    "review_of_words",
    "review_result",
    "system_text",
    "text_hash",
]

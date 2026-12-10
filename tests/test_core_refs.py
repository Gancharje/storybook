"""The shared kernel on its own: typed references, who answers for them, the
local IDs of one response, and what a provenance may hold. Nothing here opens
the database; the verdicts are produced by resolvers the test registers."""

import uuid

import pytest

from travelbook.core import provenance, refs
from travelbook.core.refs import (
    KINDS,
    RESERVED,
    TRIP_CONTEXT,
    DuplicateLocalId,
    LocalIds,
    Ref,
    Target,
    Verdict,
)

THEIRS = uuid.uuid4()


class Table:
    """A resolver that knows a table of ``(trip, id) -> Target``."""

    def __init__(self, mapping=None):
        self.mapping = mapping or {}
        self.asked = []

    def __call__(self, trip_id, ref_id):
        self.asked.append((trip_id, ref_id))
        return self.mapping.get((trip_id, ref_id))


@pytest.fixture
def registry():
    """Resolvers registered here are gone when the test ends.

    Lane A — PR-04: the application answers for ``asset`` at start-up; what it
    registered is set aside for the test, which answers for the kinds itself.
    """
    before = dict(refs._resolvers)
    refs._resolvers.clear()
    yield refs
    refs._resolvers.clear()
    refs._resolvers.update(before)


# Lane A — PR-04; PR-09 gave ``topic`` its model, PR-11 gave ``answer`` its
# owner, both at start-up (the full suite of this lane had not run since).
def kinds_resolved_by_this_pull_request():
    return (
        "asset",
        "observation",
        "object",
        "topic",
        "answer",
        "claim",
        "memory",
        "request",
        "component",
        "unit",
    )


def test_the_convention_has_eleven_kinds_in_the_order_of_the_specification():
    assert KINDS == (
        "asset",
        "observation",
        "object",
        "topic",
        "funnel",
        "answer",
        "claim",
        "memory",
        "request",
        "component",
        "unit",
    )


def test_the_owners_of_the_kinds_are_registered_when_the_application_starts():
    # Grows with every pull request that gives a kind its model.
    assert refs.registered() == kinds_resolved_by_this_pull_request()


def test_the_kinds_the_snapshot_reads_are_answered_per_kind():
    """The read of the plan's input asks the owners once per kind: the photos
    (PR-04), the answers (PR-11) and the topics (PR-09) have their owner at
    start-up, and the builder reads every kind once for the kind (PR-15, the
    count test of the two hundred photos holds the read to fourteen). The
    funnel of the trip context is the reserved scope: it is asked of no
    resolver, and a displayed funnel is named inside its plan, so no resolver
    answers for ``funnel`` -- the kind is left as it is."""
    for kind in ("asset", "answer", "topic"):
        assert kind in refs.registered(), kind
    assert "funnel" not in refs.registered()
    assert refs.resolve(uuid.uuid4(), TRIP_CONTEXT, revision=1).verdict is Verdict.RESERVED


def test_a_reference_is_a_kind_and_an_id():
    ref = Ref.parse("object:cup")
    assert (ref.kind, ref.id, str(ref)) == ("object", "cup", "object:cup")
    assert Ref.parse("funnel:trip_context") == TRIP_CONTEXT
    assert Ref.parse("claim:option0").placeholder_index == 0
    assert Ref.parse("claim:option17").placeholder_index == 17
    assert TRIP_CONTEXT in RESERVED


def test_a_canonical_id_is_not_a_placeholder():
    assert Ref("claim", str(uuid.uuid4())).placeholder_index is None
    assert Ref("claim", "options").placeholder_index is None
    assert Ref("memory", "option0").placeholder_index is None


@pytest.mark.parametrize(
    "text",
    [
        "",
        "asset",
        "asset:",
        ":p01",
        "asset:p01:extra",
        "Asset:p01",
        "asset:p01\n",
        " asset:p01",
        "asset:p01 ",
        "asset:p 01",
        "asset:" + "x" * 101,
        None,
        5,
        b"asset:p01",
    ],
)
def test_what_is_not_a_reference(text):
    with pytest.raises(ValueError):
        Ref.parse(text)


def test_the_reasons_are_readable():
    with pytest.raises(ValueError, match="written kind:id"):
        Ref.parse("asset")
    with pytest.raises(ValueError, match="unknown kind"):
        Ref.parse("photo:p01")
    with pytest.raises(ValueError, match="1 to 100 letters"):
        Ref.parse("asset:p01\n")


def test_valid_id_is_the_syntax_of_an_id_and_of_a_local_id():
    assert refs.valid_id("cup") and refs.valid_id("a-b_2")
    assert not refs.valid_id("") and not refs.valid_id("a b") and not refs.valid_id(None)


def test_one_kind_has_one_owner(registry):
    table = Table()
    registry.register("asset", table)
    registry.register("asset", table)  # the same one again changes nothing
    with pytest.raises(ValueError, match="already answers"):
        registry.register("asset", lambda trip_id, ref_id: None)
    with pytest.raises(ValueError, match="no such kind"):
        registry.register("photo", table)


def test_a_registration_is_taken_back_only_by_its_own_resolver(registry):
    table = Table()
    registry.register("asset", table)
    registry.unregister("asset", lambda trip_id, ref_id: None)
    assert "asset" in registry.registered()
    registry.unregister("asset", table)
    assert "asset" not in registry.registered()


def test_the_reserved_scope_is_not_asked_from_a_resolver(registry):
    def nobody(trip_id, ref_id):
        raise AssertionError("the reserved scope is not a record")

    registry.register("funnel", nobody)
    outcome = refs.resolve(uuid.uuid4(), TRIP_CONTEXT, revision=1)
    assert outcome.ok and outcome.verdict is Verdict.RESERVED


def test_every_verdict_comes_from_what_the_owner_answers(registry):
    mine, ref = uuid.uuid4(), Ref("asset", str(uuid.uuid4()))
    record = object()
    cases = {
        None: Verdict.DANGLING,
        Target(record, 2, True): Verdict.STALE,
        Target(record, 1, False): Verdict.INACTIVE,
        Target(record, 1, True): Verdict.RESOLVED,
        Target(record, 0, True): Verdict.RESOLVED,
    }
    for answer, expected in cases.items():
        table = Table({(mine, ref.id): answer})
        registry.register("asset", table)
        outcome = refs.resolve(mine, ref, revision=1)
        registry.unregister("asset", table)
        assert outcome.verdict is expected, (answer, expected)
        assert outcome.ok is (expected in (Verdict.RESOLVED, Verdict.RESERVED))
        assert outcome.record is (record if expected is Verdict.RESOLVED else None)
        assert table.asked == [(mine, ref.id)]


def test_a_record_of_another_trip_is_as_absent_as_no_record(registry):
    record = str(uuid.uuid4())
    registry.register("asset", Table({(THEIRS, record): Target(object(), 1, True)}))
    outcome = refs.resolve(uuid.uuid4(), Ref("asset", record), revision=1)
    assert outcome.verdict is Verdict.DANGLING


def test_a_kind_without_an_owner_confirms_nothing(registry):
    outcome = refs.resolve(uuid.uuid4(), Ref("asset", "p01"), revision=1)
    assert outcome.verdict is Verdict.UNOWNED and not outcome.ok


@pytest.mark.parametrize(
    ("verdict", "expected"),
    [
        (Verdict.DANGLING, "object:x is not a record of this trip"),
        (Verdict.INACTIVE, "object:x is no longer in force"),
        (Verdict.STALE, "was made in a later revision"),
        (Verdict.UNOWNED, "a reference of kind object cannot be verified here"),
    ],
)
def test_why_a_reference_is_refused(verdict, expected):
    assert expected in refs.reason(refs.Resolution(Ref("object", "x"), verdict))


def test_local_ids_become_canonical_inside_one_response():
    local = LocalIds()
    canonical = Ref("object", str(uuid.uuid4()))
    assert local.declare("object", "cup", canonical) is canonical
    assert local.canonical(Ref("object", "cup")) == canonical
    assert local.canonical(Ref("object", str(uuid.uuid4()))) is None
    assert local.canonical(Ref("observation", "cup")) is None
    assert local.mapping() == {"object:cup": str(canonical)}


def test_a_local_id_is_declared_once_whatever_its_kind():
    local = LocalIds()
    local.declare("object", "cup", Ref("object", str(uuid.uuid4())))
    with pytest.raises(DuplicateLocalId):
        local.declare("observation", "cup", Ref("observation", str(uuid.uuid4())))
    with pytest.raises(DuplicateLocalId):
        local.declare("object", "cup", Ref("object", str(uuid.uuid4())))


def test_a_local_id_is_mapped_to_its_own_kind_and_must_be_a_token():
    local = LocalIds()
    with pytest.raises(ValueError):
        local.declare("object", "cup", Ref("observation", str(uuid.uuid4())))
    with pytest.raises(ValueError):
        local.declare("object", "a cup", Ref("object", str(uuid.uuid4())))
    with pytest.raises(ValueError):
        local.declare("photo", "cup", Ref("photo", "x"))


def test_a_provenance_holds_identifiers_and_hashes_only():
    good = {
        "producer": "L1",
        "model_call": str(uuid.uuid4()),
        "input_hash": "a" * 64,
        "prompt_version": "l1@3",
        "model_id": "google:gemma@4-31b",
        "attempt": None,
    }
    assert provenance.problems(good) == []
    assert provenance.problems(good | {"prompt": "You are …"}) == [
        "'prompt' is not part of a provenance"
    ]
    assert provenance.problems(good | {"input_hash": "abc"}) == [
        "input_hash is a SHA-256 in hexadecimal"
    ]
    assert provenance.problems(good | {"model_id": "x" * 201}) == [
        "model_id is a short text on one line"
    ]
    assert provenance.problems(good | {"model_id": "line\nline"}) == [
        "model_id is a short text on one line"
    ]
    assert provenance.problems(None) == ["provenance is an object"]
    assert provenance.problems([good]) == ["provenance is an object"]


def test_a_uuid_written_in_another_spelling_is_the_same_reference():
    """One record, one reference: the database would read the other
    spellings as the same id."""
    ident = uuid.uuid4()
    canonical = Ref("asset", str(ident))
    assert Ref.parse(f"asset:{str(ident).upper()}") == canonical
    assert Ref.parse(f"asset:{ident.hex}") == canonical
    assert Ref.parse("asset:p01") == Ref("asset", "p01")
    assert Ref.parse("asset:0123456789abcdef0123456789abcdef") == Ref(
        "asset", "01234567-89ab-cdef-0123-456789abcdef"
    )


# Lane B — PR-09
# The grouping of L2 gives ``topic`` its model: its resolver is registered
# when the application starts, after ``object`` as the convention lists the
# kinds.


_kinds_before_the_grouping = kinds_resolved_by_this_pull_request


def kinds_resolved_by_this_pull_request():
    return tuple(kind for kind in KINDS if kind in {"topic", *_kinds_before_the_grouping()})

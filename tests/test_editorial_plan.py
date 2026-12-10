"""The L5 plan against a snapshot: what the contract cannot say.

The snapshots under ``fixtures/handoff/editorial`` are synthetic, written for
these tests, and say so; nobody's memories. ``sparse_snapshot.json`` is the
context of the handoff's own example read as the input of L5, so the plan of
the handoff (``examples/l5_plan.json``) must be accepted against it.
``rich_plan.json`` is a plan written for ``rich_snapshot.json`` (PE-13: two
themes, a protected hero, a protected story without a photo). Neither plan is
the output of a live model.

Nothing here opens the database: the plan is checked against the snapshot
alone, and a test makes sure the registry of the records is never asked.
"""

import copy
import json
import uuid
from types import MappingProxyType

import pytest

from tests import handoff
from travelbook.contracts import loader, reading
from travelbook.core.errors import ApiError
from travelbook.core.refs import KINDS, LocalIds, Ref
from travelbook.editorial import validation
from travelbook.editorial.models import (
    PROTECTED_KINDS,
    TEXT_SCOPE_KINDS,
    UNIT_SCOPE_KINDS,
    Representation,
    UnitKind,
    Voice,
    WordBand,
)
from travelbook.editorial.snapshot import (
    BANDS,
    COLLECTIONS,
    KEYS,
    Snapshot,
    identity_of,
    ref_of,
    reference_key,
)
from travelbook.editorial.validation import plan_problems, read_plan

FIXTURES = handoff.FIXTURES / "editorial"


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_bytes())


def sparse() -> dict:
    return fixture("sparse_snapshot")


def rich() -> dict:
    return fixture("rich_snapshot")


def sparse_plan() -> dict:
    """The plan of the handoff's example, as it was copied."""
    return handoff.example("l5_plan")


def rich_plan() -> dict:
    return fixture("rich_plan")


def mutated(original, change):
    """A copy of a plan or a snapshot with ``change`` applied to it."""
    changed = copy.deepcopy(original)
    change(changed)
    return changed


def frozen(value):
    """A read-only copy: mappings and tuples, as a frozen contract comes."""
    if isinstance(value, dict):
        return MappingProxyType({key: frozen(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(frozen(item) for item in value)
    return value


def codes(problems) -> list[tuple[str, str]]:
    return [(problem.path, problem.code) for problem in problems]


def without(plan, ref: str):
    """The plan with ``ref`` removed from every list of every unit."""
    changed = copy.deepcopy(plan)

    def drop(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if isinstance(value, list):
                    node[key] = [item for item in value if item != ref]
                drop(node[key])
        elif isinstance(node, list):
            for item in node:
                drop(item)

    drop(changed["units"])
    return changed


def refused_snapshot(snapshot) -> list[dict]:
    with pytest.raises(ApiError) as caught:
        Snapshot(snapshot)
    error = caught.value
    assert (error.code, error.status) == ("invalid_input", 422), error.payload()
    return error.details["problems"]


def unit(plan, local_id: str) -> dict:
    return next(item for item in plan["units"] if item["local_id"] == local_id)


def kinds_in(pattern: str) -> tuple[str, ...]:
    return tuple(kind for kind in KINDS if kind in pattern)


# --- What the snapshot supplies ---------------------------------------------


def test_the_snapshots_say_of_themselves_that_they_are_synthetic():
    for name in ("sparse_snapshot", "rich_snapshot"):
        assert fixture(name)["label"] == "SYNTHETIC TEST ONLY"


def test_the_input_has_the_twelve_keys_of_the_specification():
    assert KEYS == (
        "language",
        "trip_context",
        "photo_descriptions",
        "topics",
        "raw_answers",
        "memories",
        "claims",
        "available_component_requests",
        "protected_refs",
        "excluded_refs",
        "text_capacity_bands",
        "editorial_preferences",
    )
    assert tuple(COLLECTIONS.values()) == ("asset", "topic", "answer", "memory", "claim", "request")


def test_the_sparse_snapshot_is_the_context_of_the_handoff():
    context = handoff.example("context_fixture")
    view = Snapshot(sparse())
    assert view.language == "ru"
    assert {photo["id"] for photo in context["assets"]} <= {str(ref) for ref in view.usable}
    assert {answer["id"] for answer in context["answers"]} <= {str(ref) for ref in view.usable}
    assert list(map(str, view.protected)) == context["protected_refs"]
    # The three requests of the example are available; the one the user
    # excluded is not usable.
    assert sorted(map(str, view.requests)) == [
        "request:header",
        "request:hero",
        "request:scene",
    ]
    assert view.excluded == {Ref("request", "detail")}
    assert Ref("request", "detail") not in view.usable
    # What a visual request puts on the page: itself and its subject. The
    # records the request merely names in its sources are not shown by it.
    assert view.shows[Ref("request", "hero")] == {
        Ref("request", "hero"),
        Ref("asset", "p01"),
    }
    assert view.shows[Ref("request", "header")] == {
        Ref("request", "header"),
        Ref("topic", "food"),
    }
    assert view.protected_records == {Ref("asset", "p01"), Ref("memory", "m01")}


def test_a_request_without_a_subject_shows_everything_it_names():
    """A request record that offers no ``subject_ref`` keeps the wider rule:
    every record it names is shown by it. The hero photo is unprotected
    here: with its subject gone, no request would carry it any more."""
    nameless = mutated(
        sparse(),
        lambda s: (
            s["available_component_requests"][0].pop("subject_ref"),
            s.update(protected_refs=["memory:m01"]),
        ),
    )
    view = Snapshot(nameless)
    assert view.shows[Ref("request", "hero")] == {
        Ref("request", "hero"),
        Ref("topic", "food"),
        Ref("answer", "a03"),
    }


def test_a_record_is_known_by_the_typed_reference_of_its_own_kind():
    photo = {"asset_ref": "asset:p02", "object_refs": ["object:vendor"]}
    assert identity_of(photo, "photo_descriptions") == Ref("asset", "p02")
    assert identity_of({"id": "object:cup"}, "photo_descriptions") is None
    assert identity_of({"id": "a05", "text": "…"}, "raw_answers") == Ref("answer", "a05")
    assert identity_of("not a record", "topics") is None


@pytest.mark.parametrize(
    ("value", "key", "list_key", "expected"),
    [
        ("asset:p01", "asset_id", "", Ref("asset", "p01")),
        ("asset:p01", "description", "", Ref("asset", "p01")),  # typed, wherever it is
        ("p01", "asset_id", "", Ref("asset", "p01")),
        ("p01", "asset_ids", "", Ref("asset", "p01")),
        ("p01", "id", "photo_descriptions", Ref("asset", "p01")),
        ("p01", "id", "", None),  # in no list of a known kind
        ("m01", "ref", "", None),
        ("p 01", "asset_id", "", None),
        (7, "asset_id", "", None),
        ("q1", "question_id", "", None),
    ],
)
def test_how_a_value_is_read_as_a_reference(value, key, list_key, expected):
    assert ref_of(value, key, list_key) == expected


def test_which_keys_name_a_reference():
    assert reference_key("asset_ref") and reference_key("source_refs") and reference_key("asset_id")
    assert reference_key("photo_ids") and reference_key("id")
    assert not reference_key("question_id") and not reference_key("local_id")
    assert not reference_key("text") and not reference_key("label")


@pytest.mark.parametrize(
    ("change", "path"),
    [
        (lambda s: s.pop("protected_refs"), "$"),
        (lambda s: s.pop("text_capacity_bands"), "$"),
        (lambda s: s.update(language=""), "$.language"),
        (lambda s: s.update(memories={"m01": {}}), "$.memories"),
        (lambda s: s["protected_refs"].append("memory:m99"), "$.protected_refs"),
        (lambda s: s["protected_refs"].append("m99"), "$.protected_refs[2]"),
        (
            lambda s: s.update(text_capacity_bands={"title": {"tiny": [1, 3]}}),
            "$.text_capacity_bands",
        ),
        (lambda s: s.update(text_capacity_bands={}), "$.text_capacity_bands"),
    ],
)
def test_a_snapshot_no_plan_can_be_made_from_is_refused(change, path):
    problems = refused_snapshot(mutated(sparse(), change))
    assert problems[0]["path"] == path, problems
    assert all(len(problem["message"]) < 200 for problem in problems)


def test_a_snapshot_that_is_not_an_object_is_refused():
    assert refused_snapshot([]) == [
        {"path": "$", "code": "type", "message": "the snapshot is not an object"}
    ]


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("storage_url", "https://example.test/photo.jpg"),
        ("storage_key", "ftp://host.example/file"),
        ("note", "письмо на someone@example.test уже есть"),
        ("description", "смотрите www.example.test/photo"),
    ],
)
def test_an_address_is_refused_under_any_key_but_the_persons_words(key, value):
    """PR-15's builder empties an address wherever it was placed and keeps
    only the person's own words; the reader keeps her rule, not a guessed
    list of key names: an address under any key but the person's words
    cannot be real output, and is refused with its path."""
    problems = refused_snapshot(
        mutated(sparse(), lambda s: s["photo_descriptions"][0].update({key: value}))
    )
    assert problems == [
        {
            "path": f"$.photo_descriptions[0].{key}",
            "code": "value",
            "message": f"{key} carries an address: the snapshot carries data, not addresses",
        }
    ]


@pytest.mark.parametrize(
    "value",
    [
        "/home/user/photo.jpg",
        "C:\\Users\\anyone\\p.jpg",
        "\\\\server\\share\\p.jpg",
    ],
)
def test_the_name_of_a_file_of_the_trip_is_no_address(value):
    """PR-15's rule, which the reader keeps: an address is a scheme with its
    target, a host the web names itself, or a mailbox -- the name of a file
    of the trip is no address, and is left as it stands."""
    view = Snapshot(
        mutated(sparse(), lambda s: s["photo_descriptions"][0].update(media_path=value))
    )
    assert view.records[Ref("asset", "p01")]["media_path"] == value


@pytest.mark.parametrize(
    ("collection", "field"),
    [
        ("photo_descriptions", "description"),
        ("topics", "summary"),
        ("memories", "summary"),
    ],
)
def test_an_address_under_any_field_the_builder_scans_is_refused(collection, field):
    """PR-15's builder scans every text it places and empties one that
    carries a shape nothing that leaves for a model may carry; its only
    exception is the person's own words -- the text of an answer row, and
    the text of a correction. The reader keeps the builder's rule, not a
    guessed list of key names: an address under any other field cannot be
    real output, and is refused with its path."""
    problems = refused_snapshot(
        mutated(
            sparse(),
            lambda s: s[collection][0].update({field: "смотрите https://example.test/дорога"}),
        )
    )
    assert problems == [
        {
            "path": f"$.{collection}[0].{field}",
            "code": "value",
            "message": f"{field} carries an address: the snapshot carries data, not addresses",
        }
    ]


def test_the_text_of_a_correction_holding_an_address_is_left_alone():
    """The words of a correction are the person's, kept as they were typed:
    a correction of a claim that mentions a page is read as it was written,
    as the text of an answer is."""
    talking = mutated(
        sparse(),
        lambda s: s["claims"][0].update(
            correction={
                "id": "cor:9",
                "action": "correct",
                "text": "вернее https://example.test/правда",
            }
        ),
    )
    view = Snapshot(talking)
    assert view.records[Ref("claim", "c01")]["correction"]["text"] == (
        "вернее https://example.test/правда"
    )


def test_a_value_shaped_like_a_key_of_the_private_storage_is_refused():
    """Whatever the key says, a value with the grammar of a storage key is an
    address of a file: refused before anything is paid for."""
    shaped = f"{uuid.uuid4()}/photos/{uuid.uuid4()}.jpg"
    problems = refused_snapshot(
        mutated(sparse(), lambda s: s["photo_descriptions"][0].update(note=shaped))
    )
    assert problems == [
        {
            "path": "$.photo_descriptions[0].note",
            "code": "value",
            "message": "note is shaped like a key of the private storage: the snapshot "
            "carries data, not addresses of files",
        }
    ]


def test_a_list_of_key_shaped_strings_is_refused_at_the_item():
    """The direct items of a list are checked where they stand: keys of the
    private storage are refused under any key, and an address under any key
    but the person's words, each with its index in the path."""
    shaped = f"{uuid.uuid4()}/proxy/{uuid.uuid4()}.jpg"
    problems = refused_snapshot(
        mutated(sparse(), lambda s: s["photo_descriptions"][0].update(notes=[shaped]))
    )
    assert [(problem["path"], problem["code"]) for problem in problems] == [
        ("$.photo_descriptions[0].notes[0]", "value")
    ]
    assert "is shaped like a key of the private storage" in problems[0]["message"]

    addresses = mutated(
        sparse(),
        lambda s: s["photo_descriptions"][0].update(
            paths=["https://example.test/x.jpg", "улица вечером"]
        ),
    )
    problems = refused_snapshot(addresses)
    assert [(problem["path"], problem["code"]) for problem in problems] == [
        ("$.photo_descriptions[0].paths[0]", "value")
    ]
    assert "carries an address" in problems[0]["message"]


def test_the_text_of_an_answer_holding_an_address_is_left_alone():
    """The free text of the person is not refused for its shape: an answer
    that mentions a page is read as it was written."""
    talking = mutated(
        sparse(),
        lambda s: s["raw_answers"][0].update(text="Смотрите: https://example.test/дорога"),
    )
    view = Snapshot(talking)
    assert Ref("answer", "a01") in view.usable
    assert "https://example.test/дорога" in json.dumps(view.data, ensure_ascii=False)


def test_what_is_not_an_address_is_left_alone():
    def notes(s):
        s["photo_descriptions"][0]["note"] = "и/или в 10:30, ответ а03"
        s["editorial_preferences"] = ["Тон сдержанный", "a=b"]

    assert Snapshot(mutated(sparse(), notes)).language == "ru"


def test_a_protected_hero_no_request_is_the_subject_of_is_refused():
    """A hero the snapshot supplies but that no available request carries is
    refused here, before the model is paid: every plan of it would fail."""
    problems = refused_snapshot(mutated(sparse(), lambda s: s.update(protected_refs=["asset:p02"])))
    assert problems == [
        {
            "path": "$.protected_refs",
            "code": "ref",
            "message": "asset:p02 is protected, and no available request shows it: "
            "a hero is carried by a request whose subject it is",
        }
    ]


def test_a_protected_component_is_refused():
    """A component is never carried: visuals are requests only, so every plan
    of this snapshot would fail."""
    supplied = mutated(
        sparse(),
        lambda s: s["available_component_requests"][0].update(component_refs=["component:cup"]),
    )
    problems = refused_snapshot(
        mutated(supplied, lambda s: s["protected_refs"].append("component:cup"))
    )
    assert problems == [
        {
            "path": "$.protected_refs",
            "code": "ref",
            "message": "component:cup is protected, but a component is never carried by a "
            "plan: a plan names visual requests, not components",
        }
    ]


def test_a_protected_unit_is_refused_and_not_skipped_in_silence():
    """A unit of a plan can never be protected: the plan makes its units."""
    supplied = mutated(rich(), lambda s: s.update(units=[{"id": "unit:u01"}]))
    problems = refused_snapshot(mutated(supplied, lambda s: s["protected_refs"].append("unit:u01")))
    assert problems == [
        {
            "path": "$.protected_refs",
            "code": "ref",
            "message": "unit:u01 is protected, but a unit is made by the plan itself: "
            "no plan can carry it",
        }
    ]


def test_a_missing_key_is_named_with_the_others():
    problems = refused_snapshot(mutated(sparse(), lambda s: (s.pop("claims"), s.pop("language"))))
    assert problems == [
        {"path": "$", "code": "missing", "message": "missing: language, claims"},
        {"path": "$.language", "code": "value", "message": "the language of the trip is missing"},
    ]


# --- The fixtures are accepted ------------------------------------------------


def test_pe14_the_sparse_plan_of_the_handoff_is_accepted():
    """Sparse answers, an excluded visual candidate, capacity bands: the plan
    is accepted, and its motif is null (no motif is forced)."""
    problems, read = read_plan(sparse_plan(), sparse())
    assert problems == []
    assert (read.motif, read.voice, read.title) == (
        None,
        "first_person",
        "Вкусы и маленькие встречи",
    )
    assert [item.local_id for item in read.units] == ["u01", "u02"]
    assert [str(item.scope) for item in read.units] == ["topic:food", "memory:m01"]
    assert [str(ref) for ref in read.units[0].visuals] == ["request:hero", "request:header"]
    assert [(text.type, text.role, text.word_band) for text in read.units[1].texts] == [
        ("T10", "title", "micro"),
        ("T07", "story", "short"),
    ]


def test_pe13_the_rich_plan_is_accepted():
    """Two themes, a protected hero and a protected story without a photo: all
    protected references are covered, and the plan decides no layout."""
    problems, read = read_plan(rich_plan(), rich())
    assert problems == []
    assert read.motif == "дорога, которая идёт не по плану"
    assert [item.kind for item in read.units] == [
        "opening",
        "topic",
        "episode",
        "topic",
        "episode",
        "closing",
    ]
    # Every candidate the plan left out is named, with its reason.
    assert [str(item.ref) for item in read.exclusions] == ["request:detail_cup", "asset:p02"]
    assert all(item.reason for item in read.exclusions)


def test_a_motif_is_never_forced():
    assert plan_problems(mutated(rich_plan(), lambda p: p.update(motif=None)), rich()) == []


def test_a_plan_and_a_snapshot_may_come_read_only():
    assert plan_problems(frozen(rich_plan()), frozen(rich())) == []


def test_a_shape_that_fails_the_contract_is_repaired_before_the_references():
    def broken(plan):
        del plan["title"]
        plan["units"][0]["visual_request_refs"].append("request:rocket")

    problems, read = read_plan(mutated(rich_plan(), broken), rich())
    assert codes(problems) == [("$", "missing_field")]
    assert "title" in problems[0].message
    assert read.units == ()  # nothing was read of a plan of the wrong shape

    def silent(plan):
        del plan["units"][0]["texts"][0]["purpose"]

    assert codes(plan_problems(mutated(rich_plan(), silent), rich())) == [
        ("$.units[0].texts[0]", "missing_field")
    ]


def test_the_messages_say_what_is_wrong_and_nothing_of_the_inside():
    def invented(plan):
        unit(plan, "streets")["visual_request_refs"].append("request:rocket")

    for plan in (without(rich_plan(), "asset:p03"), mutated(rich_plan(), invented)):
        problems = plan_problems(plan, rich())
        assert problems  # the loop below is not vacuous
        for problem in problems:
            assert len(problem.message) < 240 and "travelbook" not in problem.message


def test_the_negative_cases_of_the_handoff_assigned_to_this_pull_request_are_run():
    """N07 is assigned to PR-16 by ``tests/test_contracts.py``; N08 belongs
    to PR-03 and is run there, and once more here against the snapshot of
    the example. The mutations are prose; each is carried out here by
    hand."""
    cases = {case["id"]: case for case in handoff.example("negative_cases")}
    assert (cases["N07"]["base"], cases["N08"]["base"]) == ("l5_plan", "l5_plan")
    assert cases["N07"]["mutation"] == "remove protected asset:p01 from all units"
    assert cases["N08"]["mutation"] == "add template_id=A01"
    # N07: "global protected coverage reject".
    dropped = plan_problems(without(sparse_plan(), "asset:p01"), sparse())
    assert [problem.code for problem in dropped] == ["missing_protected"]
    assert "asset:p01" in dropped[0].message
    # N08: "schema reject".
    assert [
        problem.code for problem in plan_problems(sparse_plan() | {"template_id": "A01"}, sparse())
    ] == ["layout"]


def test_the_references_are_read_by_the_reader_with_the_local_ids_of_the_plan():
    """``Supplied`` is a ``LocalIds``: the units the plan declares are mapped
    on top of what the snapshot supplies, and one ``Reader`` reads both."""
    supplied = validation.Supplied(frozenset({Ref("asset", "p01")}))
    assert isinstance(supplied, LocalIds)
    assert supplied.canonical(Ref("asset", "p01")) == Ref("asset", "p01")
    assert supplied.canonical(Ref("asset", "p02")) is None
    supplied.declare("unit", "u01", Ref("unit", "abc"))
    assert supplied.canonical(Ref("unit", "u01")) == Ref("unit", "abc")


# --- Protected coverage (N07) -------------------------------------------------


def test_n07_a_plan_that_leaves_out_the_protected_hero_is_refused():
    problems = plan_problems(without(sparse_plan(), "asset:p01"), sparse())
    assert codes(problems) == [("$.units", "missing_protected")]
    assert problems[0].message.startswith("asset:p01 is protected by the user")


def test_n07_a_plan_that_leaves_out_the_protected_story_is_refused():
    def dropped(plan):
        unit(plan, "turn")["protected_refs"].clear()

    problems = plan_problems(mutated(rich_plan(), dropped), rich())
    assert codes(problems) == [("$.units", "missing_protected")]
    assert problems[0].message.startswith("memory:m02 is protected by the user")


def test_a_protected_hero_that_is_marked_but_not_shown_is_refused():
    def not_shown(plan):
        unit(plan, "streets")["visual_request_refs"] = []

    problems = plan_problems(mutated(rich_plan(), not_shown), rich())
    assert codes(problems) == [("$.units[3].protected_refs[0]", "protected")]
    assert problems[0].message.startswith("asset:p03 is marked must-use here")


def test_a_protected_story_marked_by_a_unit_that_does_not_carry_it_is_refused():
    def elsewhere(plan):
        turn = unit(plan, "turn")
        turn["scope_ref"] = "topic:food"
        turn["texts"][0]["subject_ref"] = "topic:food"
        turn["texts"][0]["scope_ref"] = "topic:food"

    assert codes(plan_problems(mutated(rich_plan(), elsewhere), rich())) == [
        ("$.units[2].protected_refs[0]", "protected")
    ]

    def mute(plan):
        unit(plan, "turn")["texts"] = []

    assert codes(plan_problems(mutated(rich_plan(), mute), rich())) == [
        ("$.units[2].protected_refs[0]", "protected")
    ]


def test_a_protected_story_is_carried_by_a_text_that_is_about_it():
    """A text whose subject or scope is the protected story carries it, even
    when the unit itself is scoped elsewhere and no text cites the story."""

    def about_it(plan):
        turn = unit(plan, "turn")
        turn["scope_ref"] = "topic:food"

    assert plan_problems(mutated(rich_plan(), about_it), rich()) == []


def test_a_local_id_declared_twice_in_two_spellings_is_a_problem_at_the_second():
    """One id in two spellings is one unit declared twice: a problem at the
    second declaration, refused with the plan -- never an error of the host
    after the call was paid."""
    hex_id = "5301E5C3ABCD4E2F8901A2B3C4D5E6F7"

    def twice(plan):
        food = unit(plan, "food")
        food["local_id"] = f"unit:{uuid.UUID(hex_id)}".partition(":")[2]
        food["texts"][1]["scope_ref"] = f"unit:{uuid.UUID(hex_id)}"
        unit(plan, "vendor")["local_id"] = hex_id

    problems = plan_problems(mutated(rich_plan(), twice), rich())
    assert codes(problems) == [("$.units[4].local_id", "duplicate_local_id")]


def test_a_protected_hero_the_user_excluded_is_no_longer_required():
    excluded = mutated(sparse(), lambda s: s["excluded_refs"].append("asset:p01"))
    assert Snapshot(excluded).protected == (Ref("memory", "m01"),)
    assert plan_problems(without(sparse_plan(), "asset:p01"), excluded) == []
    # The plan that still cites it, marks it or both is refused, where it does.
    assert codes(plan_problems(sparse_plan(), excluded)) == [
        ("$.units[0].source_refs[0]", "excluded"),
        ("$.units[0].protected_refs[0]", "excluded"),
        ("$.units[0].texts[0].source_refs[0]", "excluded"),
    ]


def test_nothing_the_user_excluded_is_used():
    def excluded_candidate(plan):
        unit(plan, "u01")["visual_request_refs"].append("request:detail")

    problems = plan_problems(mutated(sparse_plan(), excluded_candidate), sparse())
    assert codes(problems) == [("$.units[0].visual_request_refs[2]", "excluded")]
    assert problems[0].message == "request:detail was excluded by the user and is not used"

    excluded = mutated(rich(), lambda s: s["excluded_refs"].extend(["answer:a04"]))
    assert codes(plan_problems(rich_plan(), excluded)) == [
        ("$.units[4].source_refs[1]", "excluded")
    ]


def test_a_candidate_the_user_excluded_may_be_left_out_with_a_reason():
    excluded = mutated(rich(), lambda s: s["excluded_refs"].append("request:detail_cup"))
    assert plan_problems(rich_plan(), excluded) == []


def test_only_what_the_user_protected_is_marked_must_use():
    def claimed(plan):
        unit(plan, "food")["protected_refs"].append("claim:c01")

    assert codes(plan_problems(mutated(rich_plan(), claimed), rich())) == [
        ("$.units[1].protected_refs[0]", "protected")
    ]


def test_a_protected_reference_is_never_excluded():
    def excluded_anyway(plan):
        plan["exclusions"].append({"ref": "asset:p03", "reason": "No room."})

    assert codes(plan_problems(mutated(rich_plan(), excluded_anyway), rich())) == [
        ("$.exclusions[2].ref", "protected")
    ]


def test_a_protected_answer_is_carried_by_being_cited_in_a_text():
    """An answer cannot be marked must-use; a unit that cites it in a text
    carries it, and one that does not is refused."""
    protected = mutated(rich(), lambda s: s["protected_refs"].append("answer:a04"))
    assert plan_problems(rich_plan(), protected) == []
    problems = plan_problems(without(rich_plan(), "answer:a04"), protected)
    assert codes(problems) == [("$.units", "missing_protected")]
    assert problems[0].message.startswith("answer:a04 is protected by the user")


def test_a_protected_topic_is_carried_by_the_scope_of_a_unit():
    protected = mutated(rich(), lambda s: s["protected_refs"].append("topic:streets"))
    assert plan_problems(rich_plan(), protected) == []


def test_a_protected_topic_no_unit_is_scoped_to_is_refused():
    """The negative of the scope rule: protecting a topic without a unit
    scoped to it is a plan that drops it."""
    protected = mutated(rich(), lambda s: s["protected_refs"].append("topic:streets"))

    def unscoped(plan):
        unit(plan, "streets")["scope_ref"] = "topic:food"

    assert codes(plan_problems(mutated(rich_plan(), unscoped), protected)) == [
        ("$.units", "missing_protected")
    ]


def test_a_protected_hero_is_not_carried_by_the_sources_of_a_request():
    """The header collage names the protected photo among its sources, but its
    subject is the topic: the hero is not shown by it (M1)."""

    def by_the_header(plan):
        unit(plan, "u01")["visual_request_refs"] = ["request:header"]

    problems = plan_problems(mutated(sparse_plan(), by_the_header), sparse())
    assert codes(problems) == [("$.units[0].protected_refs[0]", "protected")]
    assert problems[0].message.startswith("asset:p01 is marked must-use here")


def test_a_protected_story_is_not_carried_by_the_sources_of_its_unit():
    """A unit that names the protected story among its own sources and marks
    it must-use does not carry it: no text of the unit is about it (M1)."""

    def loose(plan):
        food = unit(plan, "food")
        food["source_refs"].append("memory:m02")
        food["protected_refs"] = ["memory:m02"]

    problems = plan_problems(mutated(rich_plan(), loose), rich())
    assert codes(problems) == [("$.units[1].protected_refs[0]", "protected")]

    def unmarked(plan):
        turn = unit(plan, "turn")
        turn["protected_refs"].clear()
        turn["scope_ref"] = "topic:food"
        turn["source_refs"].append("memory:m02")

    problems = plan_problems(mutated(rich_plan(), unmarked), rich())
    assert codes(problems) == [("$.units", "missing_protected")]
    assert problems[0].message.startswith("memory:m02 is protected by the user")


# --- No new fact, no new request ---------------------------------------------


def test_a_new_fact_is_refused():
    def added(plan):
        unit(plan, "food")["source_refs"].append("answer:a99")
        unit(plan, "food")["texts"][0]["source_refs"].append("claim:c99")
        unit(plan, "vendor")["scope_ref"] = "memory:m99"

    assert codes(plan_problems(mutated(rich_plan(), added), rich())) == [
        ("$.units[1].source_refs[4]", "new_ref"),
        ("$.units[1].texts[0].source_refs[2]", "new_ref"),
        ("$.units[4].scope_ref", "new_ref"),
    ]


def test_a_new_request_is_refused():
    def added(plan):
        unit(plan, "food")["visual_request_refs"].append("request:rocket")

    problems = plan_problems(mutated(rich_plan(), added), rich())
    assert codes(problems) == [("$.units[1].visual_request_refs[1]", "new_ref")]
    assert (
        problems[0].message
        == "request:rocket is neither supplied by the input nor declared by the plan"
    )


def test_a_request_that_is_not_available_is_refused():
    """A request the snapshot mentions, but not as available."""
    mentioned = mutated(rich(), lambda s: s["memories"][0].update(request_refs=["request:old"]))
    assert Ref("request", "old") in Snapshot(mentioned).usable

    def old(plan):
        unit(plan, "vendor")["visual_request_refs"].append("request:old")

    problems = plan_problems(mutated(rich_plan(), old), mentioned)
    assert codes(problems) == [("$.units[4].visual_request_refs[1]", "request")]
    assert problems[0].message == "request:old is not an available component request"


def test_a_text_spec_of_the_plan_is_not_a_visual_request():
    def as_visual(plan):
        unit(plan, "u01")["visual_request_refs"].append("request:note")

    assert codes(plan_problems(mutated(sparse_plan(), as_visual), sparse())) == [
        ("$.units[0].visual_request_refs[2]", "new_ref")
    ]


def test_a_reference_is_checked_against_the_snapshot_and_never_against_the_registry(
    monkeypatch,
):
    def asked(*_args, **_kwargs):
        raise AssertionError("the registry of the records was asked")

    monkeypatch.setattr(reading, "resolve", asked)
    assert plan_problems(sparse_plan(), sparse()) == []

    def stranger(plan):
        unit(plan, "u01")["source_refs"].append("asset:p03")

    assert codes(plan_problems(mutated(sparse_plan(), stranger), sparse())) == [
        ("$.units[0].source_refs[4]", "new_ref")
    ]


def test_a_unit_may_be_scoped_to_an_earlier_unit_and_a_text_to_its_own():
    def more(plan):
        plan["units"].insert(
            -1,
            {
                "local_id": "vendor_more",
                "kind": "episode",
                "scope_ref": "unit:food",
                "source_refs": ["answer:a04"],
                "visual_request_refs": [],
                "protected_refs": [],
                "representation_preference": "literary",
                "intent": "Ещё одна зарисовка о еде",
                "texts": [
                    {
                        "local_id": "vendor_more_story",
                        "type": "T07",
                        "role": "story",
                        "subject_ref": "unit:food",
                        "scope_ref": "unit:vendor_more",
                        "source_refs": ["answer:a04"],
                        "word_band": "short",
                        "purpose": "Зарисовка",
                    }
                ],
            },
        )

    problems, read = read_plan(mutated(rich_plan(), more), rich())
    assert problems == []
    # The new unit stands before the closing, which stays the last one.
    assert str(read.units[5].scope) == "unit:food"
    assert str(read.units[5].texts[0].scope) == "unit:vendor_more"
    assert read.units[6].kind == "closing"


def test_a_unit_is_not_scoped_to_a_later_unit_nor_to_itself():
    def to_a_later(plan):
        unit(plan, "food")["scope_ref"] = "unit:streets"

    def to_itself(plan):
        unit(plan, "food")["scope_ref"] = "unit:food"

    for change in (to_a_later, to_itself):
        assert codes(plan_problems(mutated(rich_plan(), change), rich())) == [
            ("$.units[1].scope_ref", "ref")
        ]


def test_a_local_id_that_is_the_id_of_a_supplied_record_is_refused():
    supplied_unit = mutated(rich(), lambda s: s.update(units=[{"id": "unit:food"}]))
    assert codes(plan_problems(rich_plan(), supplied_unit)) == [("$.units[1].local_id", "local_id")]


def test_a_local_id_spelled_as_a_uuid_is_one_unit_in_every_spelling():
    """An id written as a UUID is read in its canonical spelling wherever it
    stands: a unit that declares itself in one spelling and is named in
    another is one unit, not a new fact."""
    hex_id = "5301E5C3ABCD4E2F8901A2B3C4D5E6F7"

    def spelled(plan):
        food = unit(plan, "food")
        food["local_id"] = hex_id
        food["texts"][1]["scope_ref"] = f"unit:{uuid.UUID(hex_id)}"
        unit(plan, "closing")["scope_ref"] = f"unit:{uuid.UUID(hex_id)}"

    problems, read = read_plan(mutated(rich_plan(), spelled), rich())
    assert problems == []
    assert str(read.units[5].scope) == f"unit:{uuid.UUID(hex_id)}"


# --- No layout --------------------------------------------------------------------


def test_a_template_id_is_refused_by_name():
    problems = plan_problems(mutated(rich_plan(), lambda p: p.update(template_id="A01")), rich())
    assert codes(problems) == [("$.template_id", "layout")]
    assert "no template, page, font, size or coordinate" in problems[0].message


def test_coordinates_in_a_unit_are_refused_by_name():
    def placed(plan):
        unit(plan, "streets")["bbox_xyxy"] = [0.1, 0.2, 0.8, 0.9]

    assert codes(plan_problems(mutated(rich_plan(), placed), rich())) == [
        ("$.units[3].bbox_xyxy", "layout")
    ]


def test_another_unknown_field_beside_a_layout_field_is_still_reported():
    def extra(plan):
        unit(plan, "streets")["bbox_xyxy"] = [0.1, 0.2, 0.8, 0.9]
        unit(plan, "streets")["mood"] = "calm"

    problems = plan_problems(mutated(rich_plan(), extra), rich())
    assert codes(problems) == [
        ("$.units[3].bbox_xyxy", "layout"),
        ("$.units[3]", "unknown_field"),
    ]
    assert problems[1].message == "bbox_xyxy, mood: not a field of this object"


@pytest.mark.parametrize(
    "text",
    [
        "hero at x=10, y=20",
        "Крупный план: [0.2, 0.4, 0.8, 0.9]",
        "Поставить в bbox слева",
        "Ширина 180 mm, высота x_mm=40",
    ],
)
def test_a_position_or_a_size_written_in_a_text_is_refused(text):
    def written(plan):
        unit(plan, "streets")["intent"] = text

    assert codes(plan_problems(mutated(rich_plan(), written), rich())) == [
        ("$.units[3].intent", "layout")
    ]


@pytest.mark.parametrize(
    "text",
    [
        "Терминал T03, в 10:30 мы уже шли к выходу.",
        "Координаты места в книге не нужны: 55.7558° N, 37.6173° E.",
        "Сравнить [утро и вечер] без дат.",
        "Фонарь на первом плане; подпись короткая.",
    ],
)
def test_what_is_not_a_position_or_a_size_is_left_alone(text):
    def written(plan):
        unit(plan, "streets")["intent"] = text

    assert plan_problems(mutated(rich_plan(), written), rich()) == []


# --- One opening, one closing ------------------------------------------------------


def test_two_openings_are_refused():
    def again(plan):
        unit(plan, "food")["kind"] = "opening"

    assert codes(plan_problems(mutated(rich_plan(), again), rich())) == [
        ("$.units[1].kind", "opening")
    ]


def test_an_opening_that_is_not_first_is_refused():
    def swapped(plan):
        plan["units"][0], plan["units"][1] = plan["units"][1], plan["units"][0]

    assert codes(plan_problems(mutated(rich_plan(), swapped), rich())) == [
        ("$.units[1].kind", "opening")
    ]


def test_two_closings_are_refused():
    def again(plan):
        unit(plan, "streets")["kind"] = "closing"

    assert codes(plan_problems(mutated(rich_plan(), again), rich())) == [
        ("$.units[3].kind", "closing")
    ]


def test_a_closing_that_is_not_last_is_refused():
    def swapped(plan):
        plan["units"][4], plan["units"][5] = plan["units"][5], plan["units"][4]

    assert codes(plan_problems(mutated(rich_plan(), swapped), rich())) == [
        ("$.units[4].kind", "closing")
    ]


def test_a_plan_without_an_opening_or_a_closing_is_accepted():
    assert plan_problems(sparse_plan(), sparse()) == []


# --- The text specs ---------------------------------------------------------------


def test_a_role_that_does_not_go_with_the_type_is_refused():
    def wrong(plan):
        unit(plan, "streets")["texts"][0].update(type="T07", role="title")

    problems = plan_problems(mutated(rich_plan(), wrong), rich())
    assert codes(problems) == [("$.units[3].texts[0].role", "role")]
    assert problems[0].message == "'title' is not a role of T07; it is one of: story, story_2"


def test_a_text_type_the_registry_does_not_know_is_refused_with_its_path(monkeypatch):
    """The registry and the contract can drift apart: a type the contract
    allows but no entry of the registry answers for is refused as a problem
    of the plan, with its path -- not with an error of the host."""
    monkeypatch.setattr(validation.registry, "get", lambda _type: None)
    problems = plan_problems(rich_plan(), rich())
    assert [(problem.path, problem.code) for problem in problems][:2] == [
        ("$.units[0].texts[0].type", "type"),
        ("$.units[1].texts[0].type", "type"),
    ]
    assert all("is not a text type" in problem.message for problem in problems)


def test_a_control_character_in_prose_is_refused_with_its_path():
    """A NUL, or any other control character, would fail at the insert after
    the call was paid; validation refuses it here, where it was written."""

    def nul_title(plan):
        plan["title"] = f"{plan['title']}\x00"

    assert codes(plan_problems(mutated(rich_plan(), nul_title), rich())) == [("$.title", "text")]

    def nul_intent(plan):
        unit(plan, "food")["intent"] = "Верно\u0007сказано"

    assert codes(plan_problems(mutated(rich_plan(), nul_intent), rich())) == [
        ("$.units[1].intent", "text")
    ]

    def nul_reason(plan):
        plan["exclusions"][0]["reason"] = "Не нужен.\x1f"

    assert codes(plan_problems(mutated(rich_plan(), nul_reason), rich())) == [
        ("$.exclusions[0].reason", "text")
    ]


def test_what_the_records_keep_is_prose():
    """The shared rule of the contracts decides what is refused: the line
    breaks a record keeps are prose, and so is the zero-width joiner of a
    family emoji; a lone surrogate and a bidirectional control, which can
    make text read other than it is, are refused with the path and the code
    point."""

    def multiline(plan):
        plan["concept"] = "Первая строка.\nВторая строка."

    assert plan_problems(mutated(rich_plan(), multiline), rich()) == []

    def family(plan):
        unit(plan, "food")["intent"] = "Семья 👨‍👩‍👧 на рынке"

    assert plan_problems(mutated(rich_plan(), family), rich()) == []

    def surrogate(plan):
        plan["title"] = "Кофе\ud800вечер"

    problems = plan_problems(mutated(rich_plan(), surrogate), rich())
    assert codes(problems) == [("$.title", "text")]
    assert "U+D800" in problems[0].message

    def bidi(plan):
        plan["motif"] = "дорога \u202eанансированная"

    problems = plan_problems(mutated(rich_plan(), bidi), rich())
    assert codes(problems) == [("$.motif", "text")]
    assert "U+202E" in problems[0].message


def test_a_word_band_that_is_not_offered_is_refused():
    def long(plan):
        unit(plan, "streets")["texts"][0]["word_band"] = "long"

    problems = plan_problems(mutated(rich_plan(), long), rich())
    assert codes(problems) == [("$.units[3].texts[0].word_band", "word_band")]
    assert problems[0].message == (
        "'long' is not a capacity band offered here for a T01 title text; offered: micro"
    )


def test_a_text_nobody_offers_a_band_for_is_refused():
    def meta(plan):
        unit(plan, "streets")["texts"][0].update(type="T09", role="meta")

    # Only the meta band is taken away; every other text keeps its band.
    bands = mutated(rich(), lambda s: s["text_capacity_bands"].pop("meta"))
    assert Snapshot(bands).bands_for("T09", "meta") == set()
    problems = plan_problems(mutated(rich_plan(), meta), bands)
    assert codes(problems) == [("$.units[3].texts[0].word_band", "word_band")]
    assert problems[0].message == (
        "'micro' is not a capacity band offered here for a T09 meta text; no band is offered for it"
    )


def test_an_offered_word_band_is_accepted():
    def medium(plan):
        unit(plan, "streets")["texts"][1]["word_band"] = "medium"

    bands = mutated(rich(), lambda s: s["text_capacity_bands"]["caption"].update(medium={}))
    assert plan_problems(mutated(rich_plan(), medium), bands) == []


@pytest.mark.parametrize(
    ("bands", "filed_by_type"),
    [
        # by role, with what each band holds
        ({"title": {"micro": {"words": [1, 6]}}, "story": {"short": {}, "long": {}}}, False),
        # by type, then by role
        (
            {"T01": {"title": {"micro": {}}}, "T07": {"story": {"short": {}, "long": {}}}},
            True,
        ),
        # a list of rows
        (
            [
                {"type": "T01", "role": "title", "band": "micro", "words": [1, 6]},
                {"type": "T07", "role": "story", "band": "short"},
                {"type": "T07", "role": "story", "band": "long"},
            ],
            True,
        ),
        # by role, then by type
        (
            {"title": {"T01": {"micro": {"words": [1, 6]}}}, "story": {"T07": ["short", "long"]}},
            True,
        ),
    ],
)
def test_whatever_shape_the_capacity_bands_have_they_are_read(bands, filed_by_type):
    view = Snapshot(mutated(rich(), lambda s: s.update(text_capacity_bands=bands)))
    assert view.bands_for("T01", "title") == {"micro"}
    assert view.bands_for("T07", "story") == {"short", "long"}
    # A band offered to another role is never offered to this one.
    assert view.bands_for("T01", "pull") == set()
    # Where the bands are filed by type as well, a text of another type has
    # none; where they are filed by role alone, it has the bands of its role.
    assert view.bands_for("T01", "story") == (set() if filed_by_type else {"short", "long"})
    assert view.bands_for("T05", "title") == (set() if filed_by_type else {"micro"})


def test_capacity_bands_filed_under_no_text_are_offered_to_every_text():
    bands = ["micro", "short", {"medium": [41, 90]}]
    view = Snapshot(mutated(rich(), lambda s: s.update(text_capacity_bands=bands)))
    assert view.bands_for("T09", "meta") == {"micro", "short", "medium"}
    assert view.bands_for("T05", "impression") == {"micro", "short", "medium"}


def test_the_kinds_a_position_accepts_equal_the_contract():
    contract = loader.schema("l5_plan")["properties"]
    unit_properties = contract["units"]["items"]["properties"]
    spec = unit_properties["texts"]["items"]["properties"]
    assert set(kinds_in(unit_properties["scope_ref"]["pattern"])) == set(UNIT_SCOPE_KINDS)
    assert set(kinds_in(unit_properties["protected_refs"]["items"]["pattern"])) == set(
        PROTECTED_KINDS
    )
    assert set(kinds_in(spec["scope_ref"]["pattern"])) == set(TEXT_SCOPE_KINDS)
    assert set(kinds_in(spec["source_refs"]["items"]["pattern"])) == set(validation.EVIDENCE_KINDS)
    assert set(kinds_in(unit_properties["source_refs"]["items"]["pattern"])) == set(
        validation.EVIDENCE_KINDS
    )
    assert tuple(contract["voice"]["enum"]) == tuple(Voice.values)
    assert tuple(unit_properties["kind"]["enum"]) == tuple(UnitKind.values)
    assert tuple(unit_properties["representation_preference"]["enum"]) == tuple(
        Representation.values
    )
    assert tuple(spec["word_band"]["enum"]) == tuple(WordBand.values) == BANDS


# --- The order, and a story that moves --------------------------------------------


def test_the_units_are_read_in_the_order_the_model_fixed():
    reversed_plan = mutated(sparse_plan(), lambda p: p["units"].reverse())
    problems, read = read_plan(reversed_plan, sparse())
    assert problems == []
    assert [item.local_id for item in read.units] == ["u02", "u01"]
    assert read.units[0].scope == Ref("memory", "m01")


def test_a_story_can_stand_outside_its_topic_before_it_and_without_a_photo():
    """The protected story of the rich plan has no visual request at all and
    stands before the topic it belongs to. Nothing asks for a photo."""
    story = unit(rich_plan(), "turn")
    assert story["visual_request_refs"] == []
    assert story["local_id"] == "turn"
    assert plan_problems(rich_plan(), rich()) == []


def test_exclusions_name_candidates_of_the_input_once():
    def twice(plan):
        plan["exclusions"].append({"ref": "asset:p02", "reason": "Second thought."})

    assert codes(plan_problems(mutated(rich_plan(), twice), rich())) == [
        ("$.exclusions[2].ref", "duplicate")
    ]

    def own(plan):
        plan["exclusions"].append({"ref": "unit:food", "reason": "Not used after all."})

    problems = plan_problems(mutated(rich_plan(), own), rich())
    assert codes(problems) == [("$.exclusions[2].ref", "ref")]
    assert problems[0].message == "unit:food is a unit of the plan, not a candidate of the input"


def test_an_exclusion_that_names_a_new_candidate_is_refused():
    def invented(plan):
        plan["exclusions"].append({"ref": "asset:p99", "reason": "…"})

    assert codes(plan_problems(mutated(rich_plan(), invented), rich())) == [
        ("$.exclusions[2].ref", "new_ref")
    ]

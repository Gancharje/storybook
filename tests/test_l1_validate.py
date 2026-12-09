"""What the host accepts of an output of L1, from the output alone
(``knowledge.l1.output_problems``): the rules of the contract and of the role,
the negative cases of the handoff that are L1's (N01), and the cases of
``evals/prompt_cases.json`` that are L1's, as offline fixtures (PE-01 … PE-03).

Nothing here needs the database. Whether a photo and its records exist in the
trip is tested where they are written (``tests/test_l1_pipeline.py``).
"""

import copy

import pytest

from tests import handoff
from tests.l1 import FIXTURES, P01, P02, case, cases, codes, for_photo
from tests.test_l1_prompt import DEPLOYED_PROMPT_VERSION
from travelbook.catalog import registry
from travelbook.contracts.checks import envelope_problems
from travelbook.contracts.parsing import NotAnObject, parse_output
from travelbook.contracts.problems import Problem
from travelbook.knowledge import l1


def mutated(change, base="l1") -> dict:
    response = handoff.example(base)
    change(response)
    return response


def problems_of(response, asset_ref=P01) -> list[Problem]:
    return l1.output_problems(response, asset_ref=asset_ref)


def fixture_files() -> set[str]:
    return {path.name for path in FIXTURES.iterdir() if path.is_file()}


# --- The analyses of the example ----------------------------------------------


@pytest.mark.parametrize("name", ["l1", "l1_second"])
def test_the_analyses_of_the_example_pass_for_their_own_photo(name):
    response = handoff.example(name)
    assert problems_of(response, response["asset_id"]) == []
    assert list(l1.validator(response["asset_id"])(response)) == []


def test_the_photo_analysed_is_the_photo_asked():
    """AC05: a wrong asset ID fails safely."""
    problems = problems_of(handoff.example("l1"), asset_ref=P02)
    assert [problem.path for problem in problems] == [
        "$.asset_id",
        "$.requests[0].scope_ref",
        "$.requests[0].scope_ref",
        "$.requests[0].source_refs[0]",
        "$.requests[0].payload.reference_asset_ids",
    ]
    assert problems[0].code == "asset" and {problem.code for problem in problems} == {
        "asset",
        "scope",
        "ref",
    }
    # The same output, for the photo it names, passes under another name.
    assert problems_of(for_photo(handoff.example("l1"), "asset:other"), "asset:other") == []


@pytest.mark.parametrize("output", [["not", "an", "object"], None, "text", 7])
def test_an_output_that_is_not_one_object_is_refused_before_anything_else(output):
    assert l1.output_problems(output, asset_ref=P01) == [
        Problem("$", "not_json", "The output is not one JSON object.")
    ]


@pytest.mark.parametrize(
    "data",
    [
        b'{"asset_id": "asset:p01", "description": "trunc',
        b'[{"asset_id": "asset:p01"}]',
        b'{"asset_id": "asset:p01"} {"asset_id": "asset:p02"}',
        b'{"asset_id": "asset:p01", "objects": [{"bbox_xyxy": [NaN, 0.2, 0.7, 0.8]}]}',
        b'{"asset_id": "asset:p01", "objects": [{"bbox_xyxy": [Infinity, 0.2, 0.7, 0.8]}]}',
        b'{"asset_id": "asset:p01", "asset_id": "asset:p02"}',
    ],
)
def test_invalid_json_is_refused_by_the_strict_reading(data):
    """AC05: invalid JSON and a NaN never reach a validator."""
    with pytest.raises(NotAnObject):
        parse_output(data)


# --- N01: the bounding box -------------------------------------------------------


def test_n01_a_box_with_its_corners_inverted_is_refused():
    """``negative_cases.json`` N01: ``objects[0].bbox_xyxy=[0.8,0.2,0.1,0.7]``."""
    response = mutated(lambda r: r["objects"][0].__setitem__("bbox_xyxy", [0.8, 0.2, 0.1, 0.7]))
    problems = problems_of(response)
    assert codes(problems) == [("$.objects[0].bbox_xyxy", "bbox")]
    assert "xmin must be smaller than xmax" in problems[0].message


@pytest.mark.parametrize(
    ("box", "expected"),
    [
        ([0.2, 0.7, 0.7, 0.2], "ymin must be smaller than ymax"),
        ([0.2, 0.25, 0.7, 1.5], "numbers from 0 to 1"),
        ([-0.2, 0.25, 0.7, 0.8], "numbers from 0 to 1"),
        ([0, 0, 1, 1], None),
        ([True, 0.25, 0.7, 0.8], "finite numbers"),
        ([float("nan"), 0.25, 0.7, 0.8], "finite numbers"),
        ([float("inf"), 0.25, 0.7, 0.8], "finite numbers"),
        ([0.2, 0.25, 0.7], "four numbers"),
        (["0.2", 0.25, 0.7, 0.8], "finite numbers"),
        (None, None),
    ],
)
def test_what_a_box_may_be(box, expected):
    problems = problems_of(mutated(lambda r: r["objects"][0].__setitem__("bbox_xyxy", box)))
    if expected is None:
        assert problems == []
    else:
        # The contract refuses the shape; the role adds what no schema can say.
        assert {problem.path for problem in problems} == {"$.objects[0].bbox_xyxy"}
        assert any(expected in problem.message for problem in problems), [
            problem.message for problem in problems
        ]


def test_a_box_is_checked_in_every_object():
    def second_inverted(response):
        response["objects"].append(
            response["objects"][0] | {"local_id": "table", "bbox_xyxy": [0.9, 0.1, 0.1, 0.9]}
        )

    assert [problem.path for problem in problems_of(mutated(second_inverted))] == [
        "$.objects[1].bbox_xyxy"
    ]


# --- Requests: what a photo may ask, and of what ----------------------------------

CROP = {"asset_id": P01, "object_ref": "object:cup"}
SUBJECT = {"subject_ref": "object:cup", "reference_asset_ids": [P01], "description": "The cup"}
PHOTO = {"asset_id": P01}
PAYLOADS = {
    "V02": CROP,
    "V03": SUBJECT,
    "V04": SUBJECT,
    "V05": SUBJECT | {"identity_known": False},
    "V07": PHOTO,
    "V10": CROP,
    "V12": CROP,
}


def request(component_type: str, role: str, payload: dict | None = None, **changes) -> dict:
    """A request item on the wire for the photo ``p01``, complete; anything may
    be changed."""
    item = {
        "local_id": "r1",
        "type": component_type,
        "role": role,
        "subject_ref": "object:cup",
        "scope_ref": P01,
        "source_refs": [P01],
        "description": "A picture of the cup",
        "visual_constraints": [],
        "priority": "normal",
        "payload": copy.deepcopy(PAYLOADS.get(component_type, {})) if payload is None else payload,
    }
    return item | changes


def with_request(item: dict) -> dict:
    return mutated(lambda r: r["requests"].__setitem__(0, copy.deepcopy(item)))


TYPE_AND_ROLE = sorted(
    (component_type, role)
    for component_type in l1.OFFERED_TYPES
    for role in registry.get(component_type).slot_roles
)


@pytest.mark.parametrize(("component_type", "role"), TYPE_AND_ROLE)
def test_every_type_a_photo_may_ask_for_passes_with_each_of_its_roles(component_type, role):
    assert problems_of(with_request(request(component_type, role))) == [], (component_type, role)


def test_a_role_that_is_not_of_the_type_is_refused():
    problems = problems_of(with_request(request("V07", "detail")))
    assert codes(problems) == [("$.requests[0].role", "role")]
    assert "'detail' is not a role of V07; it is one of: hero, scene" in problems[0].message


@pytest.mark.parametrize(
    ("component_type", "role", "payload"),
    [
        ("V01", "detail", PHOTO),
        ("V01", "hero", PHOTO),
        ("V06", "header_art", {"topic_ref": "topic:food", "asset_ids": [P01], "description": "d"}),
        ("V11", "map", {"nodes": [], "edges": [], "schematic": True}),
        ("I04", "number", {"claim_ref": "claim:c", "value": 4, "unit": "EUR", "label": "Price"}),
        ("T03", "caption", {"text": "Чашка", "source_refs": [P01]}),
        ("X99", "detail", {}),
    ],
)
def test_what_a_photo_may_not_ask_for_is_refused_by_its_type(component_type, role, payload):
    problems = problems_of(with_request(request(component_type, role, payload)))
    assert ("$.requests[0].type", "type") in codes(problems)
    said = next(problem for problem in problems if problem.code == "type")
    assert "it is one of: V02, V03, V04, V05, V07, V10, V12" in said.message


def test_a_request_is_scoped_to_its_photo():
    problems = problems_of(with_request(request("V10", "detail", scope_ref="topic:food")))
    assert codes(problems) == [
        ("$.requests[0].scope_ref", "scope"),
        ("$.requests[0].scope_ref", "ref"),
    ]
    assert (
        problems[1].message
        == "topic:food is neither the photo analysed nor a record this response declares"
    )


@pytest.mark.parametrize(
    ("component_type", "changes", "path", "named"),
    [
        ("V03", {"subject_ref": P02}, "$.requests[0].subject_ref", P02),
        ("V03", {"subject_ref": "asset:ghost"}, "$.requests[0].subject_ref", "asset:ghost"),
        ("V03", {"subject_ref": "object:ghost"}, "$.requests[0].subject_ref", "object:ghost"),
        (
            "V03",
            {"subject_ref": "observation:nope"},
            "$.requests[0].subject_ref",
            "observation:nope",
        ),
        ("V03", {"source_refs": [P02]}, "$.requests[0].source_refs[0]", P02),
        ("V03", {"source_refs": ["answer:a05"]}, "$.requests[0].source_refs[0]", "answer:a05"),
        (
            "V03",
            {"payload": SUBJECT | {"reference_asset_ids": [P02]}},
            "$.requests[0].payload.reference_asset_ids",
            P02,
        ),
        (
            "V03",
            {"payload": SUBJECT | {"subject_ref": "object:ghost"}},
            "$.requests[0].payload.subject_ref",
            "object:ghost",
        ),
        (
            "V10",
            {"payload": CROP | {"object_ref": "object:ghost"}},
            "$.requests[0].payload.object_ref",
            "object:ghost",
        ),
        ("V10", {"payload": CROP | {"asset_id": P02}}, "$.requests[0].payload.asset_id", P02),
    ],
)
def test_a_reference_is_the_photo_or_a_record_the_response_declares(
    component_type, changes, path, named
):
    """AC05: unknown refs fail safely. The model was shown one photo and
    nothing else of the trip, so it can name nothing else."""
    problems = problems_of(with_request(request(component_type, "detail") | changes))
    assert [(problem.path, problem.code) for problem in problems] == [(path, "ref")], problems
    expected = f"{named} is neither the photo analysed nor a record this response declares"
    assert problems[0].message == expected


def test_an_observation_of_the_response_may_be_cited_but_an_object_is_no_evidence():
    """Sources are photos, observations, answers, claims and memories (spec/02):
    an object candidate is not among them."""
    item = request("V03", "detail", source_refs=[P01, "observation:ob1"])
    assert problems_of(with_request(item)) == []
    item = request("V03", "detail", source_refs=[P01, "object:cup"])
    assert codes(problems_of(with_request(item))) == [("$.requests[0].source_refs[1]", "format")]


def test_a_request_with_a_payload_of_another_shape_is_refused():
    problems = problems_of(with_request(request("V10", "detail", PHOTO)))
    assert codes(problems) == [("$.requests[0].payload", "missing_field")]
    assert problems[0].message == "missing: object_ref"


def test_an_artifact_may_name_no_object():
    """V12 is the whole photo when ``object_ref`` is null (the payload contract)."""
    assert problems_of(with_request(request("V12", "artifact", PHOTO | {"object_ref": None}))) == []


def test_a_character_asked_from_a_photo_has_no_known_identity():
    """L1 does not identify a person (spec/03): a V05 from L1 is a figure."""
    problems = problems_of(
        with_request(request("V05", "character", SUBJECT | {"identity_known": True}))
    )
    assert codes(problems) == [("$.requests[0].payload.identity_known", "identity")]
    assert "L1 does not identify a person" in problems[0].message
    missing = problems_of(with_request(request("V05", "character", SUBJECT)))
    assert codes(missing) == [
        ("$.requests[0].payload", "missing_field"),
        ("$.requests[0].payload.identity_known", "identity"),
    ]
    assert missing[0].message == "missing: identity_known"


def test_a_placeholder_of_l3_is_written_nowhere_in_an_output_of_l1():
    item = request("V03", "detail", SUBJECT | {"subject_ref": "claim:option0"})
    problems = problems_of(with_request(item))
    assert ("$.requests[0].payload.subject_ref", "placeholder") in codes(problems)


# --- What the contract of L1 has no room for ---------------------------------------


def test_an_output_of_l1_has_no_relations():
    """The contract of L1 has no member for relations, so one is refused. A
    relation is made by the role whose contract has them (L2)."""
    assert codes(problems_of(mutated(lambda r: r.__setitem__("relations", [])))) == [
        ("$.relations", "unknown_field")
    ]


def test_an_unknown_field_is_named_where_it_is():
    response = mutated(lambda r: r["objects"][0].__setitem__("mask", True))
    assert codes(problems_of(response)) == [("$.objects[0].mask", "unknown_field")]


def test_every_problem_of_the_envelope_is_kept():
    response = mutated(lambda r: r["observations"].__setitem__(0, {"local_id": "ob1"}))
    assert [problem.as_json() for problem in problems_of(response)] == [
        problem.as_json() for problem in envelope_problems("l1", response)
    ]


# --- What the services would refuse when they store it ---------------------------


@pytest.mark.parametrize(
    ("change", "at"),
    [
        (
            lambda r: r["observations"][0].__setitem__("text", "Чашка\x0b на столе"),
            "$.observations[0].text",
        ),
        (lambda r: r["objects"][0].__setitem__("label", "чашка\x1c"), "$.objects[0].label"),
        (
            lambda r: r["objects"][0].__setitem__("attributes", ["белая\x0c"]),
            "$.objects[0].attributes[0]",
        ),
    ],
    ids=["vertical-tab-in-text", "file-separator-in-label", "form-feed-in-attribute"],
)
def test_a_character_the_services_refuse_is_refused_before_the_call(change, at):
    """``knowledge.services._text`` refuses a text that holds a control
    character other than tabulator, line break and carriage return, and a
    surrogate. The validator says it first, so that the one repair mends the
    output instead of the answer being thrown away after it was paid for."""
    assert codes(problems_of(mutated(change))) == [(at, "text")]


def test_the_whitespace_a_stored_text_may_hold_still_passes():
    response = mutated(
        lambda r: r["observations"][0].__setitem__("text", "Чашка\nстоит\r на\tстоле")
    )
    assert problems_of(response) == []


@pytest.mark.parametrize(
    "change",
    [
        lambda r: r.__setitem__("description", "На столе\u200b стоит чашка"),
        lambda r: r["requests"][0].__setitem__("description", "Чашка\u00ad крупно"),
        lambda r: r["requests"][0].__setitem__("visual_constraints", ["без текста\ufeff"]),
        lambda r: r["requests"][0]["payload"].__setitem__("description", "Чашка\u200d"),
    ],
    ids=[
        "zero-width-space-in-description",
        "soft-hyphen-in-request",
        "bom-in-constraint",
        "joiner-in-payload",
    ],
)
def test_a_format_character_that_is_text_is_kept_as_typed(change):
    """U+200B, U+00AD, U+FEFF and U+200D are text like any other (ADR-0037,
    item 4): kept where they were typed, in every free text of the output --
    the description of the analysis, a request's description and visual
    constraints, and the description its payload carries."""
    assert problems_of(mutated(change)) == []


def test_a_bidi_control_is_refused_where_the_write_would_refuse_it():
    """The one character of Cf that cannot be stored -- a bidi control -- is
    refused in the free text it was typed into, at the path of the write, and
    named: the one repair mends it before the call is paid for."""
    problems = problems_of(
        mutated(lambda r: r["requests"][0]["payload"].__setitem__("description", "Чашка\u202e"))
    )
    assert [(problem.path, problem.code) for problem in problems] == [
        ("$.requests[0].payload.description", "text")
    ]
    assert problems[0].message == "description holds U+202E, a character that cannot be stored"


def test_anywhere_else_a_control_character_is_the_contract_s_finding():
    """The one rule of a storable text is said for the free texts of the
    output. Anywhere else -- a field the contract enumerates, such as a
    certainty -- a control character is the contract's finding, with its own
    code, as any other wrong value is."""
    response = mutated(lambda r: r["observations"][0].__setitem__("certainty", "visible\x0b"))
    assert codes(problems_of(response)) == [("$.observations[0].certainty", "value")]


# --- The cases of ``evals/prompt_cases.json`` that are L1's ----------------------


def test_the_cases_are_the_three_of_the_evaluation_kit_with_their_split():
    assert [(found["id"], found["split"]) for found in cases()] == [
        ("PE-01", "dev"),
        ("PE-02", "dev"),
        ("PE-03", "holdout"),
    ]
    # Every file of the folder is named by a case; nothing lies around unlabelled.
    named = {"cases.json", "README.md"}
    for found in cases():
        named.update(found["accepted"])
        named.update(refused["file"] for refused in found["refused"])
        assert found["semantic"].endswith("not_run"), found["id"]
    assert fixture_files() == named


@pytest.mark.parametrize("found", cases(), ids=lambda found: found["id"])
def test_an_output_of_a_case_is_accepted_or_refused_where_the_case_says(found):
    for name in found["accepted"]:
        assert problems_of(case(name), found["asset_id"]) == [], name
    for refused in found["refused"]:
        problems = problems_of(case(refused["file"]), found["asset_id"])
        assert (refused["path"], refused["code"]) in codes(problems), refused


def test_the_prompt_was_not_changed_to_make_a_case_pass():
    """The holdout case (PE-03) is run against the pinned prompt and nothing
    else: the prompt that runs is the one this suite pins -- the v1.3 baseline
    with the one revision the live probe ruled (PR-08: the form of a new local
    id) -- and no case was tuned against it."""
    assert l1.PROMPT_VERSION == DEPLOYED_PROMPT_VERSION

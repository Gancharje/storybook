"""The contracts, the registry and the synthetic example of the handoff.

Nothing here needs the database: the copies and their hashes, that every
output of the example passes its contract, what is refused before anything
reaches a service, how strictly JSON is read, what an exact quote is, and
whether the constants of the code still equal what the contracts say.

The examples are the handoff's own: synthetic, hand-authored, never a
person's experience (``fixtures/handoff/README.md``).
"""

import uuid
from collections.abc import Mapping

import pytest

from tests import handoff
from travelbook.catalog import registry
from travelbook.catalog import services as catalog_services
from travelbook.contracts import checks, loader, parsing, quotes, reading, status
from travelbook.contracts.problems import MAX_REPORTED, Problem, Problems, refusal
from travelbook.core import refs
from travelbook.core.refs import KINDS, LocalIds, Ref, Target, Verdict
from travelbook.knowledge import models as knowledge

OUTPUTS = (
    "l1",
    "l1_second",
    "l2",
    "l3",
    "l4",
    "l5_plan",
    "l5_review",
    "l5_write",
    "l5_write_first",
)
# The contract of each output: the second analysis of L1 and the first writing
# of L5 are outputs of the same roles.
SCHEMA_OF = {"l1_second": "l1", "l5_write_first": "l5_write"}
# How many requests and request drafts each output carries.
REQUESTS_IN = {"l1": 1, "l1_second": 0, "l2": 1, "l3": 1, "l4": 1}

# Which pull request rejects each mutation of ``negative_cases.json``. The
# ones marked PR-03 are executed below; the rest are run by their pull request.
NEGATIVE_CASES = {
    "N01": "PR-03",
    "N02": "PR-09",
    "N03": "PR-03",
    "N04": "PR-10",
    "N05": "PR-13",
    "N06": "PR-18",
    "N07": "PR-16",
    "N08": "PR-03",
    "N09": "PR-03",
    "N10": "PR-14",
    "N11": "PR-11",
    "N12": "PR-03",
}

# Paths into a contract: ``(schema, keys ..., limit name, constant of the code)``.
LIMITS = [
    ("l1", "observations", "text", "maxLength", knowledge.OBSERVATION_TEXT_MAX_LENGTH),
    ("l1", "objects", "label", "maxLength", knowledge.OBJECT_LABEL_MAX_LENGTH),
    ("l1", "objects", "attributes", "maxItems", knowledge.ATTRIBUTES_MAX),
    ("l1", "objects", "attributes", "maxLength", knowledge.ATTRIBUTE_MAX_LENGTH),
    ("l2", "relations", "description", "maxLength", knowledge.RELATION_DESCRIPTION_MAX_LENGTH),
    ("l4", "claims", "predicate", "maxLength", knowledge.CLAIM_PREDICATE_MAX_LENGTH),
    ("l4", "claims", "value", "maxLength", knowledge.CLAIM_VALUE_MAX_LENGTH),
    ("l4", "claims", "value", "maxItems", knowledge.CLAIM_VALUE_LIST_MAX),
    ("l4", "claims", "value", "maxLength", knowledge.CLAIM_VALUE_ITEM_MAX_LENGTH),
    ("l4", "claims", "exact_excerpt", "maxLength", knowledge.CLAIM_EXCERPT_MAX_LENGTH),
    ("l4", "memories", "summary", "maxLength", knowledge.MEMORY_SUMMARY_MAX_LENGTH),
    ("l4", "memories", "visual_constraints", "maxItems", knowledge.CONSTRAINTS_MAX),
    ("l4", "memories", "visual_constraints", "maxLength", knowledge.CONSTRAINT_MAX_LENGTH),
]


def codes(problems) -> list[tuple[str, str]]:
    return [(problem.path, problem.code) for problem in problems]


def mutated(name, change):
    response = handoff.example(name)
    change(response)
    return response


def at(schema: str, *keys):
    """What a contract says at a path of keys."""
    node = loader.schema(schema)
    for key in keys:
        node = node[key]
    return node


def request_item(schema: str, field: str) -> dict:
    """The properties of a request item as a contract defines it."""
    return loader.schema(schema)["properties"][field]["items"]["properties"]


def walk_properties():
    """``(schema, property name, subschema)`` of every named property of
    every contract, the payload contract included, at any depth."""
    stack = [
        (name, loader.schema(name), "") for name in (*loader.SCHEMA_NAMES, loader.PAYLOAD_SCHEMA)
    ]
    while stack:
        owner, node, container = stack.pop()
        if isinstance(node, Mapping):
            for name, child in node.items():
                if container == "properties":
                    yield owner, name, child
                stack.append((owner, child, name))
        elif isinstance(node, tuple):
            for child in node:
                stack.append((owner, child, container))


def holds_a_reference(subschema) -> bool:
    """Whether a property is a reference, a choice with one, or a list of
    them: its pattern, that of a branch of a choice, or that of its items
    names kinds of the convention."""
    nodes = [*branches(subschema)]
    nodes += [
        node["items"]
        for node in list(nodes)
        if isinstance(node, Mapping) and isinstance(node.get("items"), Mapping)
    ]
    for node in nodes:
        if isinstance(node, Mapping):
            pattern = str(node.get("pattern", ""))
            if pattern.startswith("^") and kinds_in(pattern):
                return True
    return False


def branches(node) -> list:
    """A subschema, or the branches of its ``anyOf``."""
    if isinstance(node, Mapping) and "anyOf" in node:
        return list(node["anyOf"])
    return [node]


def kinds_in(pattern: str) -> tuple[str, ...]:
    return tuple(kind for kind in KINDS if kind in pattern)


# --- The copies and their provenance -------------------------------------


def test_the_copies_are_byte_identical_to_the_baseline():
    """Every copy is what the handoff had -- except a prompt a ruled revision
    made into a new version in code (``handoff.PROMPT_REVISIONS``): its copy
    is pinned to the hash of that revision, and the baseline keeps the v1.3
    hashes as the immutable A/B baseline."""
    recorded = handoff.baseline()
    for path, digest in handoff.digest_of_copies().items():
        revised = handoff.PROMPT_REVISIONS.get(path)
        if revised is None:
            assert digest == recorded[path], path
        else:
            assert digest == revised[1], path


def test_the_loaders_read_the_copied_bytes():
    """What a loader reads is the copy: a prompt's version is its bytes' hash
    -- the baseline's, or that of the ruled revision that replaced it."""
    recorded = handoff.baseline()
    for name in (*loader.SCHEMA_NAMES, loader.PAYLOAD_SCHEMA):
        assert loader.digest(name) == recorded[f"contracts/{name}.schema.json"]
    assert registry.digest() == recorded["contracts/components.json"]
    for name in loader.PROMPT_NAMES:
        text, version = loader.prompt(name)
        # A versioned successor of a runtime prompt (``l3_v2`` after ``l3``)
        # is this repository's own artifact: the handoff pins the version it
        # shipped, and the layer's tests pin the successor's bytes.
        revised = handoff.PROMPT_REVISIONS.get(f"prompts/runtime/{name}.md")
        if revised is not None:
            assert version == revised[1], name
        elif f"prompts/runtime/{name}.md" in recorded:
            assert version == recorded[f"prompts/runtime/{name}.md"], name
        assert text.strip()


def test_nothing_else_was_copied():
    copied = set(handoff.COPIES.values())
    found = {
        path.relative_to(handoff.ROOT).as_posix()
        for folder in (
            handoff.ROOT / "travelbook/contracts/schemas",
            handoff.ROOT / "travelbook/contracts/prompts",
            handoff.ROOT / "travelbook/catalog/data",
            handoff.ROOT / "config",
            handoff.EXAMPLES,
        )
        for path in folder.iterdir()
        if path.is_file()
        # A versioned successor of a runtime prompt — ``l3_v2.md`` after the
        # handoff's ``l3.md`` — is this repository's own artifact, not a
        # copy of the handoff.
        if path.name != "l3_v2.md"
    }
    assert found == copied


def test_a_prompt_that_does_not_exist_is_named():
    with pytest.raises(ValueError, match="no such prompt: l6"):
        loader.prompt("l6")


def test_every_file_of_the_fixture_directory_is_a_listed_example():
    listed = {
        handoff.COPIES[path].rsplit("/", 1)[1]
        for path in handoff.COPIES
        if path.startswith("examples/")
    }
    assert {path.name for path in handoff.EXAMPLES.iterdir()} == listed


def test_the_examples_say_of_themselves_that_they_are_synthetic():
    assert handoff.example("context_fixture")["label"] == "SYNTHETIC TEST ONLY"
    readme = (handoff.FIXTURES / "README.md").read_text(encoding="utf-8")
    assert "synthetic test data" in readme.lower() and "SYNTHETIC TEST ONLY" in readme


def test_the_twelve_negative_cases_are_all_assigned():
    listed = [case["id"] for case in handoff.example("negative_cases")]
    assert sorted(listed) == sorted(NEGATIVE_CASES)
    assert [case for case, owner in NEGATIVE_CASES.items() if owner == "PR-03"] == [
        "N01",
        "N03",
        "N08",
        "N09",
        "N12",
    ]


# --- The contracts --------------------------------------------------------


def test_every_contract_is_a_valid_schema_of_draft_2020_12():
    loader.load()  # raises ValueError naming the file when one is not
    for name in loader.SCHEMA_NAMES:
        assert loader.schema(name)["$id"] == f"urn:travelbook:{name}:{loader.VERSION}"
    assert loader.VERSION == "v1"


def test_a_contract_is_read_only_at_every_depth():
    contract = loader.schema("l4")
    with pytest.raises(TypeError):
        contract["properties"] = {}
    # A read-only mapping has no append; a list value is a tuple.
    with pytest.raises(AttributeError):
        contract["properties"]["claims"]["items"]["required"].append("x")


def test_an_unknown_contract_is_refused():
    with pytest.raises(ValueError, match="no such contract"):
        loader.schema("l6")
    with pytest.raises(ValueError, match="no such contract"):
        loader.schema_problems("l6", {})


def test_the_types_and_the_roles():
    types = loader.component_types()
    assert len(types) == 39 and len(set(types)) == 39
    assert set(loader.request_types()) == set(types) - {f"D0{number}" for number in range(1, 9)}
    assert len(loader.roles()) == 32 and "decoration" in loader.roles()


def test_every_contract_names_the_same_types_and_roles_for_a_request():
    drafts = at(
        "l3",
        "properties",
        "funnels",
        "items",
        "properties",
        "steps",
        "items",
        "properties",
        "variants",
        "items",
        "properties",
        "options",
        "items",
        "properties",
        "request_drafts",
        "items",
        "properties",
    )
    for properties in (
        request_item("l1", "requests"),
        request_item("l2", "requests"),
        request_item("l4", "requests"),
        drafts,
    ):
        assert tuple(properties["type"]["enum"]) == loader.request_types()
        assert tuple(properties["role"]["enum"]) == loader.roles()
    # A draft cites no evidence of its own: its sources come with the choice.
    assert "source_refs" not in drafts


def test_a_text_spec_names_a_text_type_and_a_role():
    texts = at(
        "l5_plan", "properties", "units", "items", "properties", "texts", "items", "properties"
    )
    assert tuple(texts["type"]["enum"]) == tuple(f"T{number:02d}" for number in range(1, 11))
    assert set(texts["role"]["enum"]) <= set(loader.roles())


# --- Every output of the example passes -----------------------------------


@pytest.mark.parametrize("name", OUTPUTS)
def test_every_output_of_the_example_passes_its_contract(name):
    response = parsing.parse_output((handoff.EXAMPLES / f"{name}.json").read_bytes())
    assert checks.envelope_problems(SCHEMA_OF.get(name, name), response) == []


@pytest.mark.parametrize("name", ["l1", "l1_second", "l2", "l3", "l4"])
def test_every_payload_of_the_example_passes_its_branch(name):
    items = handoff.request_items(handoff.example(name))
    assert len(items) == REQUESTS_IN[name]
    for path, item in items:
        assert loader.payload_problems(item["type"], item["payload"], path=path + ".payload") == []


def test_the_four_request_payloads_of_the_example():
    found = sorted(
        (item["type"], item["role"])
        for name in ("l1", "l2", "l3", "l4")
        for _path, item in handoff.request_items(handoff.example(name))
    )
    assert found == [("I02", "sensory"), ("V03", "detail"), ("V06", "header_art"), ("V08", "scene")]


def test_one_payload_of_each_family_validates():
    samples = {
        "V01": {"asset_id": "asset:x"},
        "I04": {"claim_ref": "claim:x", "label": "Price", "unit": "EUR", "value": 12.5},
        "T01": {"source_refs": ["answer:a"], "text": "A title"},
        "D01": {"style_key": "warm", "template_id": "A01"},
    }
    for component_type, payload in samples.items():
        assert loader.payload_problems(component_type, payload) == []


def test_a_payload_of_another_type_or_with_an_unknown_field_is_refused():
    wrong = {"claim_ref": "claim:x", "label": "L", "unit": "km", "value": "3", "extra": 1}
    assert codes(loader.payload_problems("I04", wrong)) == [
        ("$.payload.extra", "unknown_field"),
        ("$.payload.value", "type"),
    ]
    assert codes(loader.payload_problems("I04", wrong, path="$.requests[2].payload")) == [
        ("$.requests[2].payload.extra", "unknown_field"),
        ("$.requests[2].payload.value", "type"),
    ]
    assert codes(loader.payload_problems("X99", {})) == [("$.payload", "unknown_type")]


# --- What no schema can say -------------------------------------------------


def test_n01_a_box_with_its_corners_inverted_is_refused():
    problems = checks.envelope_problems(
        "l1",
        mutated("l1", lambda r: r["objects"][0].__setitem__("bbox_xyxy", [0.8, 0.2, 0.1, 0.7])),
    )
    assert codes(problems) == [("$.objects[0].bbox_xyxy", "bbox")]
    assert "xmin must be smaller than xmax" in problems[0].message


@pytest.mark.parametrize(
    ("box", "expected"),
    [
        ([0.2, 0.7, 0.7, 0.2], "ymin must be smaller than ymax"),
        ([0.2, 0.2, 1.2, 0.8], "numbers from 0 to 1"),
        ([-0.1, 0.2, 0.7, 0.8], "numbers from 0 to 1"),
        ([0, 0, 1, 1], None),
        ([0, 0.5, 1, 0.5], "ymin must be smaller than ymax"),
        ([True, 0.2, 0.7, 0.8], "finite numbers"),
        ([float("nan"), 0.2, 0.7, 0.8], "finite numbers"),
        ([float("inf"), 0.2, 0.7, 0.8], "finite numbers"),
        ([0.2, 0.2, 0.7], "four numbers"),
        ([0.2, 0.2, 0.7, 0.8, 0.9], "four numbers"),
        (["0.2", 0.2, 0.7, 0.8], "finite numbers"),
        (None, None),
    ],
)
def test_what_a_bounding_box_may_be(box, expected):
    problems = checks.layer_problems(
        "l1", mutated("l1", lambda r: r["objects"][0].__setitem__("bbox_xyxy", box))
    )
    if expected is None:
        assert problems == []
    else:
        assert len(problems) == 1 and expected in problems[0].message


def test_n03_a_stage_that_points_backwards_is_refused_by_the_contract():
    def backwards(response):
        response["funnels"][0]["steps"][1]["variants"][0]["next_stage"] = 1

    problems = checks.envelope_problems("l3", mutated("l3", backwards))
    # The contract of the stage asks for a number from 2 to 4, or for nothing.
    # That the stage must lie ahead of the current one is PR-10's check.
    assert codes(problems) == [("$.funnels[0].steps[1].variants[0].next_stage", "value")]
    assert "at least 2" in problems[0].message and "null" in problems[0].message


def test_n08_a_template_id_in_a_plan_is_refused_by_the_contract():
    problems = checks.envelope_problems(
        "l5_plan", mutated("l5_plan", lambda r: r.__setitem__("template_id", "A01"))
    )
    assert codes(problems) == [("$.template_id", "unknown_field")]


def test_an_unknown_field_is_named_where_it_is():
    def extra(response):
        response["claims"][0]["extra"] = 1

    assert codes(checks.envelope_problems("l4", mutated("l4", extra))) == [
        ("$.claims[0].extra", "unknown_field")
    ]

    def two_more(response):
        response["claims"][0]["a"] = 1
        response["claims"][0]["b"] = 2

    problems = checks.envelope_problems("l4", mutated("l4", two_more))
    assert codes(problems) == [("$.claims[0]", "unknown_field")]
    assert problems[0].message == "a, b: not a field of this object"


def test_the_messages_say_what_is_wrong_and_where():
    def wrong(response):
        del response["claims"][0]["exact_excerpt"]
        response["memories"][0]["priority"] = "urgent"
        response["claims"][0]["value"] = {"a": 1}

    problems = checks.envelope_problems("l4", mutated("l4", wrong))
    found = {problem.path: problem.message for problem in problems}
    assert found["$.claims[0]"] == "missing: exact_excerpt"
    assert found["$.memories[0].priority"] == "must be one of: low, normal, high"
    assert found["$.claims[0].value"] == "must be a string or a number or true or false or a list"
    for message in found.values():
        assert len(message) < 160 and "travelbook" not in message


def test_a_local_id_is_used_once_in_an_output_whatever_its_kind():
    problems = checks.envelope_problems(
        "l1", mutated("l1", lambda r: r["observations"][0].__setitem__("local_id", "cup"))
    )
    assert codes(problems) == [("$.objects[0].local_id", "duplicate_local_id")]
    assert "first at $.observations[0].local_id" in problems[0].message


def test_a_local_id_is_a_token():
    problems = checks.local_id_problems(
        mutated("l1", lambda r: r["objects"].append(r["objects"][0] | {"local_id": "a cup"}))
    )
    assert codes(problems) == [("$.objects[1].local_id", "local_id")]


def test_a_local_id_is_declared_only_where_an_item_is():
    def stray(response):
        response["funnels"][0]["steps"][0]["variants"][0]["options"][0]["claim_drafts"][0][
            "local_id"
        ] = "c1"

    problems = checks.local_id_problems(mutated("l3", stray))
    assert codes(problems) == [
        ("$.funnels[0].steps[0].variants[0].options[0].claim_drafts[0].local_id", "local_id")
    ]


def test_local_ids_are_found_with_their_kind_and_place():
    found = checks.local_ids(handoff.example("l3"))
    assert (found[0].kind, found[0].token, found[0].path) == (
        "funnel",
        "f01",
        "$.funnels[0].local_id",
    )
    assert (found[1].kind, found[1].token, found[1].path) == (
        "request",
        "spicy_marker",
        "$.funnels[0].steps[1].variants[0].options[0].request_drafts[0].local_id",
    )
    assert sorted({item.kind for item in checks.local_ids(handoff.example("l4"))}) == [
        "claim",
        "memory",
        "request",
    ]
    assert {item.kind for item in checks.local_ids(handoff.example("l5_plan"))} == {
        "request",
        "unit",
    }


def test_a_reference_has_no_surrounding_whitespace():
    problems = checks.envelope_problems(
        "l4", mutated("l4", lambda r: r["claims"][0].__setitem__("subject_ref", "object:vendor\n"))
    )
    assert codes(problems) == [("$.claims[0].subject_ref", "ref")]


def test_the_same_reference_is_not_listed_twice():
    def twice(response):
        response["claims"][0]["source_refs"].append("answer:a05")

    assert codes(checks.envelope_problems("l4", mutated("l4", twice))) == [
        ("$.claims[0].source_refs[1]", "duplicate")
    ]


def test_the_placeholder_of_a_draft_is_written_only_in_a_draft():
    # Inside the draft of an option the example itself carries one and passes.
    assert (
        "claim:option0"
        in handoff.example("l3")["funnels"][0]["steps"][1]["variants"][0]["options"][0][
            "request_drafts"
        ][0]["payload"]["claim_ref"]
    )

    def outside(response):
        response["requests"][0]["type"] = "I02"
        response["requests"][0]["role"] = "sensory"
        response["requests"][0]["payload"] = {
            "claim_ref": "claim:option0",
            "icon_key": "x",
            "label": "y",
        }

    problems = checks.envelope_problems("l4", mutated("l4", outside))
    assert codes(problems) == [("$.requests[0].payload.claim_ref", "placeholder")]


def test_a_claim_marked_stated_cites_an_answer():
    def from_a_photo(response):
        response["claims"][0]["source_refs"] = ["asset:p02"]

    problems = checks.envelope_problems("l4", mutated("l4", from_a_photo))
    assert codes(problems) == [("$.claims[0].source_refs", "source")]


def test_a_photo_is_not_both_an_event_photo_and_a_context_photo():
    problems = checks.envelope_problems(
        "l4", mutated("l4", lambda r: r["memories"][0]["event_asset_ids"].append("asset:p02"))
    )
    assert codes(problems) == [("$.memories[0].event_asset_ids", "overlap")]


@pytest.mark.parametrize(
    ("scope_kind", "scope_ref"),
    [("trip", "topic:food"), ("topic", "funnel:trip_context"), ("memory", "asset:p01")],
)
def test_the_scope_of_a_funnel_matches_its_kind(scope_kind, scope_ref):
    def change(response):
        response["funnels"][0]["scope_kind"] = scope_kind
        response["funnels"][0]["scope_ref"] = scope_ref

    problems = checks.envelope_problems("l3", mutated("l3", change))
    assert ("$.funnels[0].scope_ref", "scope") in codes(problems)


def test_the_trip_scope_is_the_reserved_reference():
    def trip_scope(response):
        response["funnels"][0]["scope_kind"] = "trip"
        response["funnels"][0]["scope_ref"] = "funnel:trip_context"

    assert checks.envelope_problems("l3", mutated("l3", trip_scope)) == []


# --- The code and the contracts agree --------------------------------------


def test_every_reference_member_of_the_contracts_is_read_as_one():
    named = {name for _schema, name, subschema in walk_properties() if holds_a_reference(subschema)}
    assert named == checks.REF_KEYS
    in_payloads = {
        name
        for schema, name, subschema in walk_properties()
        if schema == loader.PAYLOAD_SCHEMA and holds_a_reference(subschema)
    }
    assert in_payloads == set(catalog_services.PAYLOAD_REFS)


def test_the_ids_that_are_no_reference_are_not_read_as_one():
    assert (
        not {
            "id",
            "a",
            "b",
            "local_id",
            "template_id",
            "spec_local_id",
            "text_spec_local_id",
        }
        & checks.REF_KEYS
    )


def test_local_ids_are_collected_from_every_list_that_declares_them():
    def declares_local_id(subschema: object) -> bool:
        if not isinstance(subschema, Mapping) or subschema.get("type") != "array":
            return False
        items = subschema.get("items")
        return isinstance(items, Mapping) and "local_id" in items.get("properties", {})

    declared = {
        name for _schema, name, subschema in walk_properties() if declares_local_id(subschema)
    }
    assert declared == set(checks.LOCAL_KINDS)


def test_the_kinds_a_position_accepts_equal_the_contracts():
    item = request_item("l1", "requests")
    assert set(kinds_in(item["subject_ref"]["pattern"])) == set(KINDS)
    assert set(kinds_in(item["scope_ref"]["pattern"])) == set(checks.SCOPE_KINDS)
    assert set(kinds_in(item["source_refs"]["items"]["pattern"])) == set(checks.EVIDENCE_KINDS)
    assert set(
        kinds_in(at("l4", "properties", "claims", "items", "properties", "scope_ref", "pattern"))
    ) == set(knowledge.CLAIM_SCOPE_KINDS)
    assert (
        tuple(at("l2", "properties", "relations", "items", "properties", "kind", "enum"))
        == knowledge.RELATION_KINDS
    )
    assert tuple(
        at("l1", "properties", "observations", "items", "properties", "certainty", "enum")
    ) == tuple(knowledge.Certainty.values)
    assert tuple(
        at("l1", "properties", "objects", "items", "properties", "certainty", "enum")
    ) == tuple(knowledge.Certainty.values)


def every(node, key) -> list:
    """Every value ``key`` has anywhere below ``node``."""
    if isinstance(node, Mapping):
        own = [node[key]] if key in node else []
        return own + [value for child in node.values() for value in every(child, key)]
    if isinstance(node, tuple):
        return [value for child in node for value in every(child, key)]
    return []


@pytest.mark.parametrize(("schema", "list_name", "field", "limit", "constant"), LIMITS)
def test_a_limit_of_the_code_equals_the_contract(schema, list_name, field, limit, constant):
    node = at(schema, "properties", list_name, "items", "properties", field)
    assert constant in every(node, limit), (schema, list_name, field, limit)


def test_the_kinds_of_an_evidence_source_equal_the_model():
    assert set(knowledge.Evidence.SourceKind.values) == set(checks.EVIDENCE_KINDS)


# --- Strict JSON -----------------------------------------------------------


def test_the_outputs_of_the_example_are_read_strictly():
    for name in OUTPUTS:
        assert parsing.parse_output(
            (handoff.EXAMPLES / f"{name}.json").read_bytes()
        ) == handoff.example(name)


NOT_ONE_JSON_OBJECT = [
    b"",
    b" ",
    b"[1, 2]",
    b'{"a": 1} {"b": 2}',
    b'{"a": 1} trailing',
    b'{"a": 1, "a": 2}',
    b'{"a": {"b": 1, "b": 2}}',
    b'{"a": NaN}',
    b'{"a": Infinity}',
    b'{"a": -Infinity}',
    b'{"a": 1e400}',
    b'{"a": "\\ud800"}',
    b'{"\\udfff": 1}',
    b"\xff\xfe",
    b"\xef\xbb\xbf{}",
    b'{"a": ' + b"[" * 40 + b"]" * 40 + b"}",
    b'{"a": ' + b"9" * 5000 + b"}",
]


@pytest.mark.parametrize("data", NOT_ONE_JSON_OBJECT)
def test_what_is_not_one_json_object(data):
    with pytest.raises(parsing.NotAnObject) as caught:
        parsing.parse_output(data)
    assert caught.value.problems[0].path == "$"


def test_the_reasons_of_the_strict_reading():
    reasons = {}
    for data in NOT_ONE_JSON_OBJECT:
        with pytest.raises(parsing.NotAnObject) as caught:
            parsing.parse_output(data)
        reasons[data] = caught.value.problems[0]
    assert reasons[b'{"a": 1, "a": 2}'].code == "duplicate_key"
    assert "'a' appears twice" in reasons[b'{"a": 1, "a": 2}'].message
    assert reasons[b'{"a": NaN}'].message == "NaN is not a number of JSON."
    assert reasons[b"[1, 2]"].message == "The output is not one JSON object."
    assert (
        reasons[b'{"a": 1} {"b": 2}'].message
        == "The output is not JSON (Extra data at character 9)."
    )
    assert reasons[b"\xef\xbb\xbf{}"].message == "The output starts with a byte-order mark."
    assert reasons[b"\xff\xfe"].message == "The output is not UTF-8 text."
    assert reasons[b'{"a": 1e400}'].code == "not_json"
    assert (
        reasons[b'{"a": ' + b"9" * 5000 + b"}"].message
        == "The output is not JSON: it holds a number with too many digits."
    )
    assert reasons[b'{"a": ' + b"[" * 40 + b"]" * 40 + b"}"].code == "too_deep"
    assert reasons[b'{"a": "\\ud800"}'].code == "not_json"


def test_a_reason_names_no_content_of_the_output():
    with pytest.raises(parsing.NotAnObject) as caught:
        parsing.parse_output(b'{"token": "S3cret-value", "x": NaN}')
    assert "S3cret" not in caught.value.problems[0].message
    with pytest.raises(parsing.NotAnObject) as caught:
        parsing.parse_output(b'{"token": "S3cret-value", ')
    assert "S3cret" not in caught.value.problems[0].message


def test_the_size_of_an_output_is_bounded():
    # An output far above a quarter of a mebibyte is read: the schemas allow
    # more than that for a trip of 200 photos.
    wide = b'{"a": "' + b"x" * 300_000 + b'"}'
    assert parsing.parse_output(wide) == {"a": "x" * 300_000}
    assert parsing.DEFAULT_LIMIT >= 16 * 1024 * 1024
    with pytest.raises(parsing.NotAnObject) as caught:
        parsing.parse_output(wide, limit=200_000)
    assert caught.value.problems[0].code == "too_large"
    small = b'{"a": 1}'
    assert parsing.parse_output(small, limit=len(small)) == {"a": 1}
    with pytest.raises(parsing.NotAnObject) as caught:
        parsing.parse_output(small, limit=len(small) - 1)
    assert caught.value.problems[0].message == (
        f"The output has {len(small)} bytes; the host reads at most {len(small) - 1}."
    )


def test_what_json_accepts_and_stores():
    data = b'{"a": "\xe4\xb8\xad", "b": 1.5, "c": -0, "d": true, "e": null, "f": [1, "1"]}'
    assert parsing.parse_output(data) == {
        "a": "\u4e2d",
        "b": 1.5,
        "c": 0,
        "d": True,
        "e": None,
        "f": [1, "1"],
    }
    assert parsing.parse_output('{"a": 1}') == {"a": 1}
    with pytest.raises(TypeError):
        parsing.parse_output(1)


# --- Exact quotes ------------------------------------------------------------

A05 = "Продавец предложил самому приготовить блинчик."


def test_n09_a_paraphrase_marked_as_an_exact_quote_is_refused():
    block = handoff.example("l5_write")["blocks"][1]
    assert block["exact_quote"] is False
    problem = quotes.quote_problem(block["text"], "$.blocks[1].text", [A05])
    assert (problem.code, problem.path) == ("quote", "$.blocks[1].text")
    assert quotes.quote_problem(A05, "$", [A05]) is None
    # A block that does not say it is a quote is not held to be one.
    assert quotes.holding(block["text"], [A05]) is None


def test_what_an_exact_quote_is():
    original = "Мы  заказали\r\nблины  и чай."
    assert quotes.is_exact("Мы заказали блины", original)
    assert quotes.is_exact("  блины и чай. ", original)
    assert not quotes.is_exact("Мы заказали блины и кофе.", original)
    assert not quotes.is_exact("мы заказали блины", original)
    assert not quotes.is_exact("", original)
    assert not quotes.is_exact("блины", "")
    assert quotes.is_exact("кофе\u0301", "кофе\u0301")
    assert not quotes.is_exact("блины…", "блины.")


def test_an_excerpt_or_a_quote_nobody_can_compare_is_refused():
    assert quotes.excerpt_problem("блины", "$", []) is not None
    assert quotes.quote_problem("блины", "$", []) is not None
    assert quotes.excerpt_problem("блины", "$", ["Мы ели блины дома."]) is None
    assert quotes.excerpt_problem(None, "$", ["Мы ели блины дома."]) is not None
    assert quotes.holding("блины", ["чай", "блины"]) == "блины"
    assert quotes.holding("чай", ["блины"]) is None


# --- Statuses ------------------------------------------------------------------


def test_the_certainty_of_a_claim_becomes_its_status():
    assert status.claim_status("stated") == "user_confirmed"
    assert status.claim_status("observed") == "observed"
    assert status.claim_status("uncertain") == "uncertain"
    with pytest.raises(ValueError):
        status.claim_status("retracted")
    assert tuple(knowledge.Claim.Status.values) == status.CLAIM_STATUSES
    assert set(status.CERTAINTY_TO_CLAIM_STATUS) == set(
        at("l4", "properties", "claims", "items", "properties", "certainty", "enum")
    )


def test_the_options_that_are_answers_of_their_own():
    assert status.OPTION_TO_ANSWER_STATUS == {
        "none": "none",
        "unknown": "unknown",
        "declined": "declined",
        "not_tried": "not_tried",
    }
    assert set(status.OPTION_TO_ANSWER_STATUS) < set(
        at(
            "l3",
            "properties",
            "funnels",
            "items",
            "properties",
            "steps",
            "items",
            "properties",
            "variants",
            "items",
            "properties",
            "options",
            "items",
            "properties",
            "status",
            "enum",
        )
    )
    assert set(status.OPTION_TO_ANSWER_STATUS.values()) <= set(status.ANSWER_STATUSES)
    assert "not_tried" in status.ANSWER_STATUSES
    assert tuple(knowledge.Evidence.Status.values) == status.EVIDENCE_STATUSES


# --- Problems ------------------------------------------------------------------


def test_problems_are_kept_in_order_and_bounded_in_an_answer():
    problems = Problems()
    for number in range(MAX_REPORTED + 5):
        problems.add(f"$.items[{number}]", "code", f"problem {number}")
    error = refusal(problems)
    assert (error.code, error.status) == ("invalid_contract", 422)
    details = error.details
    assert len(details["problems"]) == MAX_REPORTED and details["omitted"] == 5
    assert details["problems"][0] == {"path": "$.items[0]", "code": "code", "message": "problem 0"}
    assert refusal([]).details == {"problems": []}
    assert Problems().as_json() == [] and not Problems()
    assert len(problems) == MAX_REPORTED + 5


def test_a_problem_is_a_frozen_fact():
    problem = Problem("$.a", "code", "message")
    with pytest.raises(AttributeError):
        problem.path = "$.b"
    assert problem.as_json() == {"path": "$.a", "code": "code", "message": "message"}


# --- The registry -------------------------------------------------------------

DECORATIONS = {f"D0{number}" for number in range(1, 9)}


def test_the_registry_matches_the_payload_contract():
    entries = registry.entries()
    assert tuple(entries) == loader.component_types()
    assert all(
        entry.slot_roles and set(entry.slot_roles) <= set(loader.roles())
        for entry in entries.values()
    )
    assert registry.allows("V01", "hero") and registry.allows("V01", "detail")
    assert not registry.allows("I02", "hero") and not registry.allows("V01", "scene")
    assert {entry.slot_roles for entry in entries.values() if entry.id in DECORATIONS} == {
        ("decoration",)
    }
    assert entries["V05"].slot_roles == ("detail", "character")
    assert entries["V01"].name  # the words of the handoff are there to be shown


def test_a_type_outside_the_registry_has_no_entry():
    assert registry.get("X99") is None and registry.get(None) is None
    assert not registry.allows("V01", "heroine")


# --- Reading references for a service ------------------------------------------


def test_a_reader_maps_the_local_ids_of_the_response(registry):
    registry.register(
        "asset", lambda trip_id, ref_id: Target(object(), 1, True) if ref_id == "p01" else None
    )
    local = LocalIds()
    canonical = local.declare("object", "cup", Ref("object", str(uuid.uuid4())))
    problems = Problems()
    reader = reading.Reader(uuid.uuid4(), 1, local, False, problems)
    assert reader.ref("object:cup", KINDS, "$.subject_ref") is canonical
    assert str(reader.ref("asset:p01", ("asset",), "$.asset_id")) == "asset:p01"
    assert reader.listed(["asset:p01", "object:cup"], KINDS, "$.refs") == [
        Ref("asset", "p01"),
        canonical,
    ]
    assert reader.listed(None, KINDS, "$.refs") == [] and not problems
    assert reader.listed("asset:p01", KINDS, "$.refs") == []
    assert codes(problems) == [("$.refs", "type")]


@pytest.mark.parametrize(
    ("value", "kinds", "draft", "expected"),
    [
        ("asset:p01 ", ("asset",), False, "ref"),
        ("object:cup", ("asset",), False, "ref_kind"),
        ("asset:nope", ("asset",), False, "ref"),
        ("claim:option0", ("claim",), False, "placeholder"),
        ("topic:t1", ("topic",), False, "ref"),
        ("claim:option0", ("claim",), True, None),
        (None, ("asset",), False, "ref"),
        (7, ("asset",), False, "ref"),
    ],
)
def test_what_a_reader_refuses(registry, value, kinds, draft, expected):
    registry.register(
        "asset", lambda trip_id, ref_id: Target(object(), 1, True) if ref_id == "p01" else None
    )
    problems = Problems()
    reader = reading.Reader(uuid.uuid4(), 1, None, draft, problems)
    found = reader.ref(value, kinds, "$.x")
    assert [problem.code for problem in problems] == ([] if expected is None else [expected])
    if expected is None and value == "claim:option0":
        assert found == Ref("claim", "option0")


def test_a_reader_follows_the_verdict_of_the_trip(registry):
    mine = uuid.uuid4()
    registry.register(
        "asset", lambda trip_id, ref_id: Target("record", 1, True) if trip_id == mine else None
    )
    problems = Problems()
    assert (
        reading.Reader(mine, 1, None, False, problems).ref("asset:p01", ("asset",), "$") is not None
    )
    assert (
        reading.Reader(uuid.uuid4(), 1, None, False, problems).ref("asset:p01", ("asset",), "$")
        is None
    )
    assert "is not a record of this trip" in problems.items[0].message


def test_cited_texts_reads_the_answers_a_list_cites():
    texts = {Ref("answer", "a05"): A05}
    read = texts.get
    assert checks.cited_texts(["answer:a05", "asset:p01", "answer:none", "bad"], read) == [A05]
    assert checks.cited_texts("answer:a05", read) == []
    assert checks.cited_texts(["answer:a05"], None) == []


def test_a_kind_without_an_owner_is_left_unconfirmed():
    assert refs.resolve(uuid.uuid4(), Ref("photo", "p01"), revision=1).verdict is Verdict.UNOWNED


def test_values_of_a_wrong_type_are_reported_and_never_raise():
    """Found by the independent review: the checks of meaning run after a
    failed contract and must report, not fail the job."""
    from travelbook.contracts import geometry

    too_long = geometry.bbox_problems([10**400, 0, 1, 1], "$.bbox_xyxy")
    assert [problem.code for problem in too_long] == ["bbox"]
    l3 = {"funnels": [{"scope_kind": [], "scope_ref": "topic:food"}]}
    assert [problem.code for problem in checks.layer_problems("l3", l3)] == ["scope"]
    l4 = {"memories": [{"event_asset_ids": [{"id": "asset:p01"}], "context_asset_ids": ["a"]}]}
    assert checks.layer_problems("l4", l4) == []


# Every member of Cc the rule refuses, C0 and C1 alike: the control
# characters except the line breaks a record keeps (tabulator, line feed,
# carriage return). One row each, so the rule is said for the whole class
# (review v4, Q3).
REFUSED_CC = [chr(code) for code in range(0x00, 0x20) if chr(code) not in "\t\n\r"]
REFUSED_CC += [chr(code) for code in range(0x7F, 0xA0)]
_CC_ROWS = [(character, character) for character in REFUSED_CC]
_CC_IDS = [name for name, _text in _CC_ROWS]

_STORABLE_ROWS = [
    ("ordinary text", None),
    ("tab\tline\nbreak\rand another", None),
    ("zero width space \u200b", None),
    ("soft hyphen \u00ad", None),
    ("non-joiner \u200c joiner \u200d", None),
    ("directional marks \u200e and \u200f", None),
    ("a family emoji \U0001f468\u200d\U0001f469", None),
    ("a presentation selector \ufe00", None),
    ("lone surrogate \ud800", "\ud800"),
    ("right-to-left override \u202e", "\u202e"),
    ("left-to-right embedding \u202a", "\u202a"),
    ("right-to-left embedding \u202b", "\u202b"),
    ("embedding end \u202c", "\u202c"),
    ("left-to-right override \u202d", "\u202d"),
    ("left isolate \u2066", "\u2066"),
    ("pop isolate \u2068", "\u2068"),
    ("right isolate \u2069", "\u2069"),
    ("first strong isolate \u2067", "\u2067"),
    ("zero width space, then null \u200b\x00", "\x00"),
    ("", None),
    (None, None),
    (7, None),
]
_STORABLE_IDS = [
    "text",
    "the three whitespace controls",
    "zero-width-space-storable",
    "soft-hyphen-storable",
    "joiners-storable",
    "directional-marks-storable",
    "family-emoji-storable",
    "variation-selector-storable",
    "lone-surrogate-refused",
    "right-to-left-override-refused",
    "left-to-right-embedding-refused",
    "right-to-left-embedding-refused",
    "embedding-end-refused",
    "left-to-right-override-refused",
    "left-isolate-refused",
    "pop-isolate-refused",
    "right-isolate-refused",
    "first-strong-isolate-refused",
    "first-refusal-wins",
    "empty-storable",
    "none-storable",
    "a-number-storable",
]


@pytest.mark.parametrize(
    ("text", "refused"),
    [*_STORABLE_ROWS, *_CC_ROWS],
    ids=[*_STORABLE_IDS, *_CC_IDS],
)
def test_the_one_rule_of_a_storable_text(text, refused):
    """``unstorable`` returns the first character it refuses -- exactly a lone
    surrogate, a control character other than tabulator, line break and
    carriage return (every member of Cc, C0 and C1 alike), and the nine bidi
    controls of Cf (U+202A–U+202E, U+2066–U+2069) -- and None when every
    character is kept as typed. Every other format character of Cf -- the
    zero width joiner and non-joiner, the zero width space, the soft hyphen,
    U+200E and U+200F -- is text like any other: a family emoji is joined by
    U+200D. ``named`` says the code point a refusal shows, ``U+`` and four
    upper-case hex digits."""
    assert checks.unstorable(text) == refused
    if refused is not None:
        assert checks.named(refused) == f"U+{ord(refused):04X}"
        assert len(checks.named(refused)) == 6
        assert checks.named(refused).startswith("U+")


# PR-13: the one rule of a storable text, shared across the lanes (A20 of the
# review). The classes: surrogates, control characters but the line breaks,
# the bidirectional controls; everything else -- the format characters of a
# family emoji first of all -- is kept as typed.
@pytest.mark.parametrize(
    ("text", "character"),
    [
        ("a\ud800b", "\ud800"),
        ("a\x00b", "\x00"),
        ("a\x07b", "\x07"),
        ("a\x1fb", "\x1f"),
        ("a\u202ab", "\u202a"),
        ("a\u202ebb", "\u202e"),
        ("a\u2066b", "\u2066"),
        ("a\u2069b", "\u2069"),
    ],
)
def test_unstorable_l4_refuses_the_classes_it_names(text, character):
    assert checks.unstorable(text) == character
    assert checks.named(character) == f"U+{ord(character):04X}"


@pytest.mark.parametrize(
    "text",
    [
        "Строка\nтаб\tвозврат\r",
        "семья 👨‍👩‍👧 у воды",  # the zero-width joiner, U+200D
        "тишина\u200b",  # zero-width space
        "конец\u00ad",  # soft hyphen
        "слева\u200e направо\u200f",  # the marks, U+200E and U+200F
        "не\u2064",  # another format character
    ],
)
def test_unstorable_l4_keeps_every_other_format_character_as_typed(text):
    assert checks.unstorable(text) is None


def test_unstorable_l4_of_what_is_not_text_is_none():
    assert checks.unstorable(None) is None
    assert checks.unstorable(5) is None

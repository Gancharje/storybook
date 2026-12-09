"""The input of the writing of one unit: the prompt the model is given.

The system message is made of the two prompt files of the handoff, as they
were copied, followed by what the contract asks to supply with them; the user
message is data: the plan, one unit, the exact originals the unit may cite,
its visual requests, the intent of its neighbours and what was written
before. The snapshots and plans are synthetic (see ``test_editorial_plan.py``).
Nothing here opens the database and nothing is sent anywhere.
"""

import copy
import hashlib
import json
from dataclasses import replace
from types import MappingProxyType

import pytest

from tests import handoff
from travelbook.contracts import loader
from travelbook.contracts.checks import EVIDENCE_KINDS
from travelbook.core.errors import ApiError
from travelbook.core.refs import KINDS, Ref
from travelbook.editorial.snapshot import Snapshot, band_range, thaw
from travelbook.editorial.writing import _NEXT_SEPARATOR as SEPARATOR
from travelbook.editorial.writing import (
    INPUT_CHAR_BUDGET,
    LINK_KINDS,
    OPERATION,
    Brief,
    Neighbour,
    TextToWrite,
    WrittenText,
    WrittenUnit,
    build_write_input,
    prompt_version,
    system_text,
)
from travelbook.gateway.interface import Prompt

FIXTURES = handoff.FIXTURES / "editorial"
PROMPTS = handoff.ROOT / "travelbook/contracts/prompts"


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


def story_admits(count: int) -> dict:
    """The sparse snapshot with its short story band made to begin at ``count``
    words. The handoff defines no band numbers: those of the fixture were
    written for the tests of the plan, and the handoff's own example story
    has eight words."""
    return mutated(
        sparse(),
        lambda s: s["text_capacity_bands"]["story"]["short"]["words"].__setitem__(0, count),
    )


def frozen(value):
    """A read-only copy: mappings and tuples, as a frozen contract comes."""
    if isinstance(value, dict):
        return MappingProxyType({key: frozen(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(frozen(item) for item in value)
    return value


def refs(values) -> tuple[Ref, ...]:
    return tuple(Ref.parse(value) for value in values)


def codes(problems) -> list[tuple[str, str]]:
    """``(place, code)`` of each problem."""
    return [(problem.path, problem.code) for problem in problems]


def brief_of_fixture(
    plan: dict, local_id: str, *, units_as: dict | None = None, written_before=()
) -> Brief:
    """What the writing of one unit of a plan needs, read from the plan as a
    test holds it. ``units_as`` maps the local ID of a unit to the reference
    the unit received when the plan was stored."""
    named = units_as or {}
    units = plan["units"]
    index = next(number for number, unit in enumerate(units) if unit["local_id"] == local_id)
    unit = units[index]

    def neighbour(row) -> Neighbour:
        return Neighbour(
            Ref("unit", named.get(row["local_id"], row["local_id"])),
            row["kind"],
            Ref.parse(row["scope_ref"]),
            row["intent"],
        )

    others = {
        Ref.parse(ref)
        for row in units
        if row is not unit
        for ref in (*row["source_refs"], *(s for text in row["texts"] for s in text["source_refs"]))
    }
    return Brief(
        title=plan["title"],
        motif=plan["motif"],
        voice=plan["voice"],
        concept=plan["concept"],
        ref=Ref("unit", named.get(local_id, local_id)),
        kind=unit["kind"],
        scope=Ref.parse(unit["scope_ref"]),
        sources=refs(unit["source_refs"]),
        intent=unit["intent"],
        representation=unit["representation_preference"],
        visuals=refs(unit["visual_request_refs"]),
        texts=tuple(
            TextToWrite(
                local_id=text["local_id"],
                type=text["type"],
                role=text["role"],
                subject=Ref.parse(text["subject_ref"]),
                scope=Ref.parse(text["scope_ref"]),
                sources=refs(text["source_refs"]),
                word_band=text["word_band"],
                purpose=text["purpose"],
            )
            for text in unit["texts"]
        ),
        previous=neighbour(units[index - 1]) if index else None,
        following=neighbour(units[index + 1]) if index + 1 < len(units) else None,
        others_cite=frozenset(others),
        written_before=tuple(written_before),
    )


def a_write(local_id="u02", *, plan=None, snapshot=None, **changes):
    """The input of the writing for one unit of a plan."""
    brief = brief_of_fixture(plan if plan is not None else sparse_plan(), local_id)
    return build_write_input(
        replace(brief, **changes), snapshot if snapshot is not None else sparse()
    )


def refused_input(*args, **kwargs) -> ApiError:
    with pytest.raises(ApiError) as caught:
        build_write_input(*args, **kwargs)
    return caught.value


# --- The system message ----------------------------------------------------------


def test_the_system_message_is_the_prompt_files_their_next_version_and_what_is_supplied():
    common, role = loader.prompt("common")[0], loader.prompt("l5_write")[0]
    following, following_version = loader.prompt_next("l5_write")
    system = system_text()
    assert system.startswith(common + "\n\n" + role + "\n\n")
    # The two files are the copied ones, as their bytes were read.
    assert common == (PROMPTS / "common.md").read_bytes().decode("utf-8")
    assert role == (PROMPTS / "l5_write.md").read_bytes().decode("utf-8")
    # The next version of the writing carries the sentence the refusal says,
    # behind a neutral separator: no wording of the host inside the prompt.
    assert (
        following_version
        == hashlib.sha256((PROMPTS / "next" / "l5_write.v2.md").read_bytes()).hexdigest()
    )
    separator = SEPARATOR
    # The separator sits after the join of the two files, and opens with a
    # blank line of its own: four characters past the two files' lengths.
    at = system.index(separator)
    assert at == len(common) + len(role) + 4
    next_block = system[at + len(separator) : system.index("Output schema (urn:")]
    assert next_block == following + "\n\n"  # the join of the parts adds two
    assert "without quotation marks" in next_block
    supplied = system[system.index("Output schema (urn:") :]
    # What follows is three labelled lines: the output schema, the text types
    # with the roles each may take, and the version of the prompt.
    schema_line, types_line, version_line = supplied.split("\n\n")
    assert schema_line.startswith("Output schema (urn:travelbook:l5_write:v1):\n")
    assert json.loads(schema_line.split("\n", 1)[1]) == thaw(loader.schema("l5_write"))
    assert types_line.startswith("Text types and the roles each may take:\n")
    assert json.loads(types_line.split("\n", 1)[1]) == {
        "T01": ["title"],
        "T02": ["intro"],
        "T03": ["caption"],
        "T04": ["caption"],
        "T05": ["impression", "caption", "sensory"],
        "T06": ["quote"],
        "T07": ["story", "story_2"],
        "T08": ["speech"],
        "T09": ["meta"],
        "T10": ["title", "pull"],
    }
    assert version_line == f"Prompt version: {prompt_version()}"


def test_nothing_is_added_to_the_prompts_and_no_feeling_or_action_is_asked_for():
    """Outside the three labelled lines the system message holds the two
    prompt files, their neutral separator and the next version: the host
    writes no instruction of its own. That no feeling, action or fact is
    invented is the prompt's own rule, written in the copied files and in
    the next version, nowhere else."""
    contract = json.dumps(thaw(loader.schema("l5_write")), ensure_ascii=False)
    roles = {
        "T01": ["title"],
        "T02": ["intro"],
        "T03": ["caption"],
        "T04": ["caption"],
        "T05": ["impression", "caption", "sensory"],
        "T06": ["quote"],
        "T07": ["story", "story_2"],
        "T08": ["speech"],
        "T09": ["meta"],
        "T10": ["title", "pull"],
    }
    # The three things supplied, and the labels that name them: all that the
    # system message holds besides the two files.
    supplied = (
        contract + json.dumps(roles) + "Output schema (urn:travelbook:l5_write:v1): "
        "Text types and the roles each may take: Prompt version:"
    ).lower()
    files = (loader.prompt("common")[0] + loader.prompt("l5_write")[0]).lower()
    system = system_text().lower()
    for word in (
        "feel",
        "emotion",
        "fear",
        "delight",
        "action",
        "invent",
        "chronolog",
        "weather",
        "speech",
        "smell",
        "template",
        "coordinat",
        "layout",
        "markup",
        "motif",
        "survey",
    ):
        assert system.count(word) == files.count(word) + supplied.count(word), word
    assert "SYNTHETIC TEST ONLY" not in system  # nothing of a snapshot is in the rules
    assert (
        "Never invent smells, weather, speech, fear, delight, actions, motives, "
        in loader.prompt("l5_write")[0]
    )
    assert (
        "Never infer feelings, relationships, participation or chronology from "
        in loader.prompt("common")[0]
    )


def test_the_user_message_holds_data_only():
    """Every key of the data is something the prompt names as its input; no
    key carries an instruction, and the trusted rules are in the system
    message alone."""
    data = json.loads(a_write("u02").user)
    assert set(data) == {
        "language",
        "plan",
        "unit",
        "neighbours",
        "evidence",
        "must_cite",
        "written_before",
    }
    assert set(data["unit"]) == {
        "unit_ref",
        "kind",
        "scope_ref",
        "source_refs",
        "intent",
        "representation_preference",
        "text_specs",
        "visual_requests",
        "may_cite",
        "may_link",
    }
    assert set(data["evidence"]) == {"answers", "memories", "claims", "photos", "observations"}
    # What a text was asked to be: the contract's output keys are not repeated.
    assert set(data["unit"]["text_specs"][0]) == {
        "spec_local_id",
        "type",
        "role",
        "subject_ref",
        "scope_ref",
        "source_refs",
        "word_band",
        "words",
        "purpose",
    }


def test_the_prompt_version_is_the_hash_of_the_role_text_and_the_next_version():
    """The first half is the hash of ``common.md``, as the baseline records
    it. The second is the hash of the writing's role text: the copied version
    of the handoff, the neutral separator and its next version hashed
    together -- the identity covers every character of the message that
    depends on the version, the copied file never changes, and the hash the
    baseline holds for it stays."""
    recorded = handoff.baseline()
    copied, following = loader.prompt("l5_write"), loader.prompt_next("l5_write")
    assert following is not None
    role = hashlib.sha256((copied[0] + SEPARATOR + following[0]).encode("utf-8")).hexdigest()
    assert prompt_version() == f"{recorded['prompts/runtime/common.md']}+{role}"
    raw = (
        (PROMPTS / "l5_write.md").read_bytes()
        + SEPARATOR.encode("utf-8")
        + (PROMPTS / "next" / "l5_write.v2.md").read_bytes()
    )
    assert (
        prompt_version()
        == f"{handoff.sha256(PROMPTS / 'common.md')}+{hashlib.sha256(raw).hexdigest()}"
    )
    # The hash of the copied version itself is where it was: the baseline.
    assert recorded["prompts/runtime/l5_write.md"] == handoff.sha256(PROMPTS / "l5_write.md")
    left, right = prompt_version().split("+")
    assert len(left) == len(right) == 64


def test_the_next_version_is_not_a_copy_of_the_handoff():
    """A next version is written by this project, beside the copies: the
    folder of the copies holds exactly the prompt files of the handoff, and
    the next version stands in a folder of its own."""
    copied = {f"travelbook/contracts/prompts/{name}.md" for name in loader.PROMPT_NAMES}
    found = {
        path.relative_to(handoff.ROOT).as_posix()
        for path in (handoff.ROOT / "travelbook/contracts/prompts").iterdir()
        if path.is_file()
    }
    assert found == copied
    assert (PROMPTS / "next" / "l5_write.v2.md").is_file()


def test_the_next_versions_are_pinned_by_the_versions_baseline():
    """One SHA-256 line per version file: a file under ``prompts/next/`` that
    is not listed, a hash that does not match, and a listed line without its
    file are refused. A version is a new file and one baseline line, never an
    edit in place."""
    recorded = loader.next_versions()
    written = {
        path.name: handoff.sha256(path)
        for path in (PROMPTS / "next").iterdir()
        if path.is_file() and path.suffix == ".md"
    }
    assert written, "the round writes its version files"
    assert set(recorded) == set(written), (set(recorded), set(written))
    for name, digest in written.items():
        assert recorded[name] == digest, name
    # ``prompt_next`` hands out exactly the hash the baseline pins.
    assert loader.prompt_next("l5_write")[1] == recorded["l5_write.v2.md"]


def test_an_empty_next_version_is_refused_when_the_contracts_are_loaded(monkeypatch, tmp_path):
    """A next version that says nothing is refused when the contracts are
    loaded: it would change the version a write records while the message
    carries no rule. (An empty file hashed after the copied text hashes
    exactly as the copied version alone.)"""
    (tmp_path / "next").mkdir()
    (tmp_path / "next" / "l5_write.v2.md").write_text("   \n", encoding="utf-8")
    monkeypatch.setattr(loader, "PROMPT_DIR", tmp_path)
    loader.prompt_next.cache_clear()
    try:
        with pytest.raises(ValueError, match="empty"):
            loader.prompt_next("l5_write")
        with pytest.raises(ValueError, match="empty"):
            loader.load()
    finally:
        loader.prompt_next.cache_clear()


def test_the_prompt_the_gateway_is_asked():
    prompt = a_write("u02").prompt()
    assert isinstance(prompt, Prompt)
    assert prompt.operation == OPERATION
    assert prompt.prompt_version == prompt_version()
    assert prompt.images == ()  # the writing is text only
    assert prompt.selector == "unit:u02"  # what the request is about
    assert prompt.system.startswith("You are a functional role of TravelBook")
    assert json.loads(prompt.user)["language"] == "ru"  # the language travels with the data


def test_the_same_input_is_always_the_same_input():
    first = a_write("u02")
    assert a_write("u02").input_hash == first.input_hash
    assert len(first.input_hash) == 64 and first.input_hash != a_write("u01").input_hash
    reordered = {key: sparse()[key] for key in reversed(list(sparse()))}
    later = build_write_input(brief_of_fixture(sparse_plan(), "u02"), reordered)
    assert later.input_hash == first.input_hash
    assert build_write_input(brief_of_fixture(sparse_plan(), "u02"), frozen(sparse())).user == (
        first.user
    )


# --- What goes into the data ------------------------------------------------------


def test_the_data_is_the_plan_the_unit_and_nothing_else_of_the_trip():
    user = a_write("u02").user
    data = json.loads(user)
    assert data["plan"] == {
        "title": "Вкусы и маленькие встречи",
        "motif": None,
        "voice": "first_person",
        "concept": "Тематическая миниатюра без вымышленного сквозного сюжета.",
    }
    assert data["unit"] == {
        "unit_ref": "unit:u02",
        "kind": "episode",
        "scope_ref": "memory:m01",
        "source_refs": ["answer:a05"],
        "intent": "Рассказать только подтверждённое предложение",
        "representation_preference": "auto",
        "text_specs": [
            {
                "spec_local_id": "title2",
                "type": "T10",
                "role": "title",
                "subject_ref": "memory:m01",
                "scope_ref": "memory:m01",
                "source_refs": ["answer:a05"],
                "word_band": "micro",
                "words": [1, 6],
                "purpose": "Название эпизода",
            },
            {
                "spec_local_id": "story",
                "type": "T07",
                "role": "story",
                "subject_ref": "memory:m01",
                "scope_ref": "memory:m01",
                "source_refs": ["answer:a05"],
                "word_band": "short",
                "words": [8, 40],
                "purpose": "Короткое воспоминание",
            },
        ],
        "visual_requests": [sparse()["available_component_requests"][2]],
        "may_cite": ["answer:a05", "memory:m01"],
        "may_link": ["request:scene"],
    }
    assert data["neighbours"] == {
        "previous": {
            "unit_ref": "unit:u01",
            "kind": "topic",
            "scope_ref": "topic:food",
            "intent": "Сопоставить разные впечатления без преувеличения",
        },
        "next": None,
    }
    assert data["evidence"] == {
        "answers": [sparse()["raw_answers"][4]],
        "memories": [sparse()["memories"][0]],
        "claims": [],
        "photos": [],
        "observations": [],
    }
    assert (data["language"], data["must_cite"], data["written_before"]) == ("ru", [], [])
    # Nothing else of the trip: not another answer, a photo, a topic, the
    # visual requests of other units, nor the lists of the snapshot.
    for text in (
        "Смешанные впечатления",
        "Некоторые блюда",
        "Чашка кофе на столе",
        "Еда и напитки",
        "Чашка кофе: фото, выбранное пользователем",
        "editorial_preferences",
        "protected_refs",
        "excluded_refs",
        "trip_context",
    ):
        assert text not in user, text


def test_the_unit_sees_the_exact_originals_it_may_cite():
    data = json.loads(a_write("u01").user)
    assert data["evidence"]["answers"] == sparse()["raw_answers"][:2]  # a01 and a02, as they are
    assert data["evidence"]["photos"] == sparse()["photo_descriptions"]
    assert data["evidence"]["memories"] == data["evidence"]["claims"] == []
    assert data["unit"]["may_cite"] == ["answer:a01", "answer:a02", "asset:p01", "asset:p02"]
    assert [spec["words"] for spec in data["unit"]["text_specs"]] == [[1, 6], [10, 40]]
    # A unit that cites a memory is shown its summary, and may cite it.
    assert json.loads(a_write("u02").user)["unit"]["may_cite"] == ["answer:a05", "memory:m01"]


def test_an_observation_and_a_claim_are_shown_as_their_records():
    brief = brief_of_fixture(sparse_plan(), "u01")
    citing = replace(brief, sources=brief.sources + refs(["observation:ob1", "claim:c01"]))
    data = json.loads(build_write_input(citing, sparse()).user)
    assert data["evidence"]["observations"] == [
        {
            "observation_ref": "observation:ob1",
            "text": "Чашка кофе на столе",
            "certainty": "visible",
        }
    ]
    assert data["evidence"]["claims"] == sparse()["claims"]
    assert data["unit"]["may_cite"] == [
        "answer:a01",
        "answer:a02",
        "asset:p01",
        "asset:p02",
        "claim:c01",
        "observation:ob1",
    ]


def test_an_answer_of_the_trip_context_is_sent_with_its_record():
    """The answers the trip itself was given live in its context, outside the
    collections. A source from there is looked up where it is, as an
    observation is: its record goes into the evidence, its original among the
    texts a quote may be compared with, and nothing is cited unseen."""
    source = a_write("opening", plan=rich_plan(), snapshot=rich())
    data = json.loads(source.user)
    context = rich()["trip_context"][0]
    assert data["evidence"]["answers"] == [context]
    assert source.originals == {Ref("answer", "t01"): context["text"]}
    assert data["unit"]["may_cite"] == ["answer:t01"]


def test_a_citable_source_without_a_record_makes_no_input():
    """A reference the snapshot supplies but holds no record of is refused
    before anything is paid for: the unit is never asked to rest its text on
    a source it was never shown."""
    snapshot = mutated(rich(), lambda s: s["memories"][0]["claim_refs"].append("claim:c09"))
    brief = brief_of_fixture(rich_plan(), "turn")
    stranger = replace(brief, sources=brief.sources + refs(["claim:c09"]))
    error = refused_input(stranger, snapshot)
    assert (error.code, error.status) == ("invalid_input", 422)
    assert error.details == {"unit_ref": "unit:turn", "no_record": ["claim:c09"]}


@pytest.mark.parametrize(("type_", "role"), [("T06", "quote"), ("T08", "speech")])
def test_a_quote_that_can_cite_no_answer_makes_no_input(type_, role):
    """A quote and a speech are exact quotes: without an answer whose original
    text the unit may cite, every attempt would fail. The spec is refused
    before anything is paid for."""
    plan = mutated(
        sparse_plan(),
        lambda p: (
            p["units"][1].update(source_refs=["memory:m01"]),
            p["units"][1]["texts"][0].update(type=type_, role=role, source_refs=["memory:m01"]),
            p["units"][1]["texts"][1].update(source_refs=["memory:m01"]),
        ),
    )
    error = refused_input(brief_of_fixture(plan, "u02"), sparse())
    assert (error.code, error.status) == ("invalid_input", 422)
    assert error.details == {
        "unit_ref": "unit:u02",
        "text_spec": "title2",
        "type": type_,
        "role": role,
    }
    # With the answer among what the unit may cite, the same spec makes an input.
    said = mutated(
        sparse_plan(),
        lambda p: p["units"][1]["texts"][0].update(type=type_, role=role),
    )
    source = build_write_input(brief_of_fixture(said, "u02"), sparse())
    assert [text.type for text in source.expected] == [type_, "T07"]


def test_the_visual_requests_go_with_their_descriptions_and_say_what_may_be_linked():
    data = json.loads(a_write("u01").user)
    requests = sparse()["available_component_requests"]
    assert data["unit"]["visual_requests"] == requests[:2]  # the hero and the header, as they are
    # A request puts on the page itself and its subject: the hero is a photo,
    # the header is a topic.
    assert data["unit"]["may_link"] == [
        "asset:p01",
        "request:header",
        "request:hero",
    ]
    # A generated scene shows a memory and an answer: neither is a visual.
    vendor = json.loads(a_write("vendor", plan=rich_plan(), snapshot=rich()).user)
    assert [item["request_ref"] for item in vendor["unit"]["visual_requests"]] == ["request:scene"]
    assert vendor["unit"]["may_link"] == ["request:scene"]
    streets = json.loads(a_write("streets", plan=rich_plan(), snapshot=rich()).user)
    assert streets["unit"]["may_link"] == [
        "asset:p03",
        "request:header_streets",
        "request:hero_streets",
    ]
    # A unit without a visual request may link none.
    turn = json.loads(a_write("turn", plan=rich_plan(), snapshot=rich()).user)
    assert (turn["unit"]["visual_requests"], turn["unit"]["may_link"]) == ([], [])


def test_the_neighbours_carry_their_intent_and_the_written_units_their_text():
    first = json.loads(a_write("u01").user)
    assert first["neighbours"] == {
        "previous": None,
        "next": {
            "unit_ref": "unit:u02",
            "kind": "episode",
            "scope_ref": "memory:m01",
            "intent": "Рассказать только подтверждённое предложение",
        },
    }
    second = json.loads(a_write("u02").user)
    assert second["neighbours"]["next"] is None
    assert second["neighbours"]["previous"]["intent"] == (
        "Сопоставить разные впечатления без преувеличения"
    )
    # A unit between two others sees both; the first and the last see one.
    food = json.loads(a_write("food", plan=rich_plan(), snapshot=rich()).user)
    assert [food["neighbours"][side]["unit_ref"] for side in ("previous", "next")] == [
        "unit:opening",
        "unit:turn",
    ]

    written = WrittenUnit(
        Ref("unit", "u01"),
        "topic",
        (WrittenText("T01", "title", "Вкусы путешествия"), WrittenText("T05", "impression", "Оно")),
    )
    data = json.loads(a_write("u02", written_before=[written]).user)
    assert data["written_before"] == [
        {
            "unit_ref": "unit:u01",
            "kind": "topic",
            "texts": [
                {"type": "T01", "role": "title", "text": "Вкусы путешествия"},
                {"type": "T05", "role": "impression", "text": "Оно"},
            ],
        }
    ]
    # The text makes the input another one: it is hashed with the rest.
    assert a_write("u02").input_hash != a_write("u02", written_before=[written]).input_hash


def test_a_stored_unit_is_named_by_the_reference_it_received():
    units_as = {"u01": "9d0e-4b6f", "u02": "2f3a-4c5d"}
    source = build_write_input(brief_of_fixture(sparse_plan(), "u02", units_as=units_as), sparse())
    data = json.loads(source.user)
    assert (data["unit"]["unit_ref"], data["neighbours"]["previous"]["unit_ref"]) == (
        "unit:2f3a-4c5d",
        "unit:9d0e-4b6f",
    )
    assert str(source.ref) == "unit:2f3a-4c5d" and source.prompt().selector == "unit:2f3a-4c5d"


def test_must_cite_names_the_protected_sources_only_this_unit_cites():
    protected = mutated(sparse(), lambda s: s["protected_refs"].append("answer:a05"))
    assert json.loads(a_write("u02", snapshot=protected).user)["must_cite"] == ["answer:a05"]
    # Not protected: nothing is demanded.
    assert json.loads(a_write("u02").user)["must_cite"] == []
    # Cited by another unit as well: the demand is not made of this unit alone.
    shared = mutated(sparse_plan(), lambda p: p["units"][0]["source_refs"].append("answer:a05"))
    assert json.loads(a_write("u02", plan=shared, snapshot=protected).user)["must_cite"] == []
    # A protected memory is carried by the scope of a unit, and is not demanded.
    assert "memory:m01" not in json.loads(a_write("u02").user)["must_cite"]


# --- The word range of a capacity band ---------------------------------------------


def test_the_word_range_of_a_text_is_what_the_snapshot_offers_its_band():
    view = Snapshot(sparse())
    for type_, role, band, words in [
        ("T01", "title", "micro", (1, 6)),
        ("T10", "title", "micro", (1, 6)),
        ("T10", "pull", "micro", (1, 12)),
        ("T05", "impression", "short", (10, 40)),
        ("T05", "impression", "medium", (41, 90)),
        ("T07", "story", "short", (8, 40)),
        ("T07", "story", "medium", (81, 200)),
        ("T07", "story", "long", (201, 500)),
        ("T02", "intro", "short", (15, 40)),
        ("T02", "intro", "medium", (41, 90)),
        ("T04", "caption", "short", (13, 40)),
    ]:
        assert band in view.bands_for(type_, role)
        assert band_range(view, type_, role, band) == words, (type_, role, band)
    assert [text.words for text in a_write("u02").expected] == [(1, 6), (8, 40)]
    assert [text.words for text in a_write("u01").expected] == [(1, 6), (10, 40)]


@pytest.mark.parametrize(
    "bands",
    [
        {"title": {"micro": {"words": [1, 6]}}, "story": {"short": {"words": [20, 80]}}},  # by role
        {"T07": {"story": {"short": {"words": [20, 80]}}}},  # by type, then by role
        [{"type": "T07", "role": "story", "band": "short", "words": [20, 80]}],  # a list of rows
        {"story": {"T07": {"short": {"words": [20, 80]}}}},  # by role, then by type
        {"story": {"short": [20, 80]}},  # the range where the band is named
        {"story": {"short": {"words": {"min": 20, "max": 80}}}},  # a least and a most
    ],
)
def test_whatever_shape_the_capacity_bands_have_the_range_is_read(bands):
    view = Snapshot(mutated(sparse(), lambda s: s.update(text_capacity_bands=bands)))
    assert "short" in view.bands_for("T07", "story")
    assert band_range(view, "T07", "story", "short") == (20, 80)


def test_a_band_offered_in_two_places_takes_the_narrower_range():
    bands = {
        "title": {"micro": {"words": [1, 6]}},
        "T01": {"title": {"micro": {"words": [3, 5]}}},
    }
    view = Snapshot(mutated(sparse(), lambda s: s.update(text_capacity_bands=bands)))
    assert band_range(view, "T01", "title", "micro") == (3, 5)


@pytest.mark.parametrize(
    ("bands", "type_", "role", "band"),
    [
        # filed under another type: not offered to this one
        ({"T07": {"title": {"micro": {"words": [1, 6]}}}}, "T01", "title", "micro"),
        # offered, but without a word range
        ({"story": {"short": {}}}, "T07", "story", "short"),
        ({"story": {"short": ["short", "medium"]}}, "T07", "story", "short"),
        # not a range
        ({"story": {"short": [80, 20]}}, "T07", "story", "short"),
        ({"story": {"short": [0, 80]}}, "T07", "story", "short"),
        # offered in two places that do not agree
        ({"story": {"short": [20, 40], "T07": {"short": [50, 80]}}}, "T07", "story", "short"),
    ],
)
def test_what_is_not_a_word_range_of_this_text_is_none(bands, type_, role, band):
    view = Snapshot(mutated(sparse(), lambda s: s.update(text_capacity_bands=bands)))
    assert band_range(view, type_, role, band) is None


def test_a_band_that_names_no_word_range_makes_no_input():
    bands = {"T07": {"story": {"short": {}}}, "title": {"micro": {"words": [1, 6]}}}
    snapshot = mutated(sparse(), lambda s: s.update(text_capacity_bands=bands))
    error = refused_input(brief_of_fixture(sparse_plan(), "u02"), snapshot)
    assert (error.code, error.status) == ("invalid_input", 422)
    assert error.details == {
        "unit_ref": "unit:u02",
        "text_spec": "story",
        "word_band": "short",
        "type": "T07",
        "role": "story",
    }


# --- Nothing is cut, and what makes no input ---------------------------------------


def test_the_input_hash_is_the_hash_of_what_was_sent_as_data():
    source = a_write("u02")
    assert source.input_hash == hashlib.sha256(source.user.encode("utf-8")).hexdigest()
    assert source.schema_digest == loader.digest("l5_write")
    assert source.schema_digest == handoff.baseline()["contracts/l5_write.schema.json"]


def test_an_input_that_does_not_fit_the_bound_is_refused_and_nothing_is_cut():
    source = a_write("u02")
    bound = len(source.user) - 1
    error = refused_input(brief_of_fixture(sparse_plan(), "u02"), sparse(), budget=bound)
    assert (error.code, error.status) == ("invalid_input", 422)
    assert error.details == {
        "unit_ref": "unit:u02",
        "characters": len(source.user),
        "bound": bound,
    }
    # With room for it, the whole of it goes: no text is cut down to fit.
    again = build_write_input(
        brief_of_fixture(sparse_plan(), "u02"), sparse(), budget=len(source.user)
    )
    assert again.user == source.user


def test_a_long_original_goes_whole():
    original = "Длинный ответ, который нельзя обрезать. " * 1500  # more than 60,000 characters
    snapshot = mutated(sparse(), lambda s: s["raw_answers"][4].update(text=original))
    source = a_write("u02", snapshot=snapshot)
    assert json.loads(source.user)["evidence"]["answers"][0]["text"] == original
    assert source.originals == {Ref("answer", "a05"): original}
    assert len(source.user) < INPUT_CHAR_BUDGET


def test_the_bound_must_be_a_positive_number_of_characters():
    for budget in (0, -1, "many", None):
        with pytest.raises(ValueError, match="positive number"):
            build_write_input(brief_of_fixture(sparse_plan(), "u02"), sparse(), budget=budget)


def test_a_unit_without_a_text_spec_makes_no_input():
    with pytest.raises(ValueError, match="no text spec"):
        a_write("u02", texts=())


def test_a_source_the_plan_cites_that_the_snapshot_does_not_supply_makes_no_input():
    brief = brief_of_fixture(sparse_plan(), "u02")
    stranger = replace(brief, sources=brief.sources + refs(["answer:a99"]))
    error = refused_input(stranger, sparse())
    assert (error.code, error.status) == ("invalid_input", 422)
    assert error.details == {"unit_ref": "unit:u02", "not_supplied": ["answer:a99"]}
    # One the user excluded since the plan was made is not supplied any more.
    excluded = mutated(sparse(), lambda s: s["excluded_refs"].append("answer:a05"))
    error = refused_input(brief, excluded)
    assert (error.code, error.status) == ("invalid_input", 422)
    assert error.details == {
        "unit_ref": "unit:u02",
        "not_supplied": ["answer:a05"],
    }


def test_a_visual_request_that_is_not_available_makes_no_input():
    brief = brief_of_fixture(sparse_plan(), "u02")
    asked = replace(brief, visuals=brief.visuals + refs(["request:rocket"]))
    error = refused_input(asked, sparse())
    assert (error.code, error.status) == ("invalid_input", 422)
    assert error.details == {"unit_ref": "unit:u02", "not_available": ["request:rocket"]}


def test_the_kinds_a_block_may_name_equal_the_contract():
    contract = loader.schema("l5_write")["properties"]["blocks"]["items"]["properties"]

    def kinds_in(pattern: str) -> set[str]:
        return {kind for kind in KINDS if kind in pattern}

    assert kinds_in(contract["source_refs"]["items"]["pattern"]) == set(EVIDENCE_KINDS)
    assert kinds_in(contract["visual_links"]["items"]["pattern"]) == set(LINK_KINDS)

"""The place of the plan of the interview in the architecture (the rules
``tests/test_architecture.py`` states for a module of the map): the plan is
the interview's, and it reaches the records of what L1 and L2 made only
through their services; nothing of it writes evidence.

Reads the source of the three modules; needs neither the database nor a model.
"""

import re

from tests.test_architecture import _file_of, imports_of

MODULES = (
    "travelbook.interview.l3",
    "travelbook.interview.planning",
    "travelbook.interview.l3_job",
)

# What writes a claim, a memory, evidence or a request: nothing of a plan is
# evidence, so no module of the plan calls any of these.
WRITERS = re.compile(
    r"\b(services|catalog)\.(record_claim|record_memory|record_observation|record_object|"
    r"record_relation|append_evidence|create_request|create_checked_request|add_claims)\b"
)

# The modules of ``knowledge`` that the plan reads around: none of them may
# reach into the interview (the plan reads their records through their
# services, never the other way round).
KNOWLEDGE_MODULES = (
    "travelbook.knowledge.l1",
    "travelbook.knowledge.l1_job",
    "travelbook.knowledge.l2",
    "travelbook.knowledge.l2_job",
    "travelbook.knowledge.analysis",
    "travelbook.knowledge.grouping",
    "travelbook.knowledge.services",
    "travelbook.knowledge.refs",
    "travelbook.knowledge.models",
)


def source_of(module: str) -> str:
    return _file_of(module).read_text(encoding="utf-8")


def test_the_module_of_l3_reaches_the_model_only_through_the_interfaces():
    """``interview.l3``, ``interview.planning`` and ``interview.l3_job`` import
    no service of the gateway and no service of the runner: the completer is
    an argument, a registry is an argument, and a job is what
    ``jobs.interface`` hands over."""
    for module in MODULES:
        imported = imports_of(source_of(module), module)
        bases = {base for base, _name in imported}
        assert not [
            base
            for base in bases
            if base.startswith("travelbook.gateway") and base != "travelbook.gateway.interface"
        ], module
        assert not bases & {"travelbook.jobs.services", "travelbook.jobs.registry"}, module
        assert not [base for base in bases if "celery" in base.lower()], module


def test_the_modules_of_l4_keep_the_same_seam():
    """``interview.l4`` and ``interview.l4_job`` stand to the runner and the
    gateway as the plan's modules do: no service of the gateway and no
    service of the runner -- the completer is an argument
    (``register_maker`` builds it where the first job needs it), a registry
    is an argument, and a job is what ``jobs.interface`` hands over. The
    generic map permits ``interview`` the runner and the gateway wholesale,
    so the seam is said here."""
    for module in ("travelbook.interview.l4", "travelbook.interview.l4_job"):
        imported = imports_of(source_of(module), module)
        bases = {base for base, _name in imported}
        assert not [
            base
            for base in bases
            if base.startswith("travelbook.gateway") and base != "travelbook.gateway.interface"
        ], module
        assert not bases & {"travelbook.jobs.services", "travelbook.jobs.registry"}, module
        assert not [base for base in bases if "celery" in base.lower()], module


def test_knowledge_never_reaches_the_interview():
    """The plan moved into the interview (the agreed layout): no module of
    ``knowledge`` imports it. What the plan is given of the claims, the
    memories and the analyses is the read side of ``knowledge.services``."""
    for module in KNOWLEDGE_MODULES:
        bases = {base for base, _name in imports_of(source_of(module), module)}
        assert not [base for base in bases if base.startswith("travelbook.interview")], module


def test_the_plan_reaches_the_records_of_knowledge_through_its_services():
    """``interview.planning`` reads no row of ``knowledge.models`` directly:
    the observations, the objects, the claims, the memories and the requests
    it is given are the reads of ``knowledge.services`` (the module map)."""
    module = "travelbook.interview.planning"
    imported = imports_of(source_of(module), module)
    bases = {base for base, _name in imported}
    assert "travelbook.knowledge.models" not in bases
    assert ("travelbook.knowledge", "services") in imported, imported


def test_nothing_of_a_plan_is_written_as_evidence():
    """No module of the plan calls what writes a claim, a memory, evidence or
    a request: the drafts of an option stay inside that option."""
    for module in MODULES:
        found = WRITERS.findall(source_of(module))
        assert found == [], (module, found)


def test_the_seam_for_the_runner_is_one_call_with_the_registry_as_an_argument():
    """PR-05 registers the handler from the app's ``ready``; until then
    nothing of the app imports the registry or the gateway: the app config of
    the interview imports nothing outside its own app, and the one of
    ``knowledge`` carries no handler of the plan any more."""
    source = source_of("travelbook.interview.apps")
    imported = imports_of(source, "travelbook.interview.apps")
    bases = {base for base, _name in imported}
    assert bases <= {"travelbook.interview"}, bases
    knowledge = source_of("travelbook.knowledge.apps")
    assert "l3_job" not in knowledge

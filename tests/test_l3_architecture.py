"""The place of the module of L3 in the architecture (the rules
``tests/test_architecture.py`` states for the module of L2): it reaches the
model only through the interfaces, and nothing of it writes evidence.

Reads the source of the three modules; needs neither the database nor a model.
"""

import re

from tests.test_architecture import _file_of, imports_of

MODULES = (
    "travelbook.knowledge.l3",
    "travelbook.knowledge.planning",
    "travelbook.knowledge.l3_job",
)

# What writes a claim, a memory, evidence or a request: nothing of a plan is
# evidence, so no module of L3 calls any of these.
WRITERS = re.compile(
    r"\b(services|catalog)\.(record_claim|record_memory|record_observation|record_object|"
    r"record_relation|append_evidence|create_request|create_checked_request|add_claims)\b"
)


def source_of(module: str) -> str:
    return _file_of(module).read_text(encoding="utf-8")


def test_the_module_of_l3_reaches_the_model_only_through_the_interfaces():
    """``knowledge.l3``, ``knowledge.planning`` and ``knowledge.l3_job`` import
    no service of the gateway and no service of the runner: the completer is an
    argument, a registry is an argument, and a job is what ``jobs.interface``
    hands over."""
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


def test_the_kinds_a_draft_may_name_do_not_reach_the_interview_module():
    """The interview (PR-11) reads the plan through ``knowledge.planning``; the
    module of the plan never reaches into the interview."""
    for module in MODULES:
        bases = {base for base, _name in imports_of(source_of(module), module)}
        assert not [base for base in bases if base.startswith("travelbook.interview")], module


def test_nothing_of_a_plan_is_written_as_evidence():
    """No module of L3 calls what writes a claim, a memory, evidence or a
    request: the drafts of an option stay inside that option."""
    for module in MODULES:
        found = WRITERS.findall(source_of(module))
        assert found == [], (module, found)


def test_the_seam_for_the_runner_is_one_call_with_the_registry_as_an_argument():
    """The knowledge app registers the one handler this base has from its
    ``ready`` (PR-13): the registry of the runner and the maker of the
    completer are given to ``l4_job.register_maker`` as arguments -- the
    layer itself imports neither, and nothing else is registered here. The
    handlers of L1, L2 and L3 are registered at integration, not by this
    app."""
    source = source_of("travelbook.knowledge.apps")
    imported = imports_of(source, "travelbook.knowledge.apps")
    bases = {base for base, _name in imported}
    assert bases == {
        "travelbook.gateway",
        "travelbook.jobs",
        "travelbook.knowledge",
    }, bases
    registered = re.findall(r"l4_job\.register_maker\([^)]*\)", source)
    assert len(registered) == 1, registered
    assert "registry" in registered[0] and "default_completer" in registered[0]

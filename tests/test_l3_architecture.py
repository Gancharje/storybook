"""The place of the plan of the interview in the architecture (the rules
``tests/test_architecture.py`` states for a module of the map): the plan is
the interview's, and it reaches the records of what L1 and L2 made only
through their services; nothing of it writes evidence.

Reads the source of the three modules; needs neither the database nor a model.
"""

import ast
import re

from tests.test_architecture import CELERY_ROOTS, ImportCollector, _file_of, imports_of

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


# The seam is said on pairs, not on bases: ``imports_of`` returns the base of
# a ``from`` import as written, so ``from travelbook.jobs import services``
# stands in the bases as ``travelbook.jobs`` and a check of bases lets it
# pass -- and the bases drop the world outside the project, where ``celery``
# and ``kombu`` live. The pairs say it exactly: no ``from travelbook import
# jobs``, no ``from travelbook import gateway``, nothing under
# ``travelbook.jobs`` or ``travelbook.gateway`` beyond the two interfaces and
# beyond what ``TAKES_OF_THE_RUNNER`` names for the module, and nothing of
# Celery. The take is the data below, a line per module, with the reason.
THE_INTERFACES = {"travelbook.jobs.interface", "travelbook.gateway.interface"}
THE_BASES_OF_THE_WORLD_OUTSIDE = {("travelbook", "jobs"), ("travelbook", "gateway")}

# What each module takes of the runner and the gateway beyond the two
# interfaces. The handler of a job answers the loop of the runner with a
# pause or a wait, so ``l3_job`` and ``l4_job`` take the two code sets of
# the runner; the boundary of an L4 calls the runner's ``enqueue`` for the
# one job of the operation (``jobs.services.enqueue``), so an extraction is
# asked for where the boundary is left, and the handler of an L4 job asks
# the jobs' own read whether a job of its operation that started earlier
# still runs for the trip (``jobs.services.running_before``) -- nothing else
# passes. ``l4`` reads
# the newest job of its operation through the jobs' service too
# (``jobs.services.newest_of``: the payload of the newest job, and what the
# person can do about it), and nothing else. The job rows are reached
# through the services of the jobs and never through their model, as the
# module map says of every module (``tests/test_architecture``). Everything
# else of the runner or the gateway is forbidden as before; the empty lines
# of ``l3`` and ``planning`` say that these take no service of the runner
# and no row of its store at all.
TAKES_OF_THE_RUNNER = {
    "travelbook.interview.l3": frozenset(),
    "travelbook.interview.planning": frozenset(),
    "travelbook.interview.l3_job": frozenset(
        {
            ("travelbook.jobs.runner", "PAUSE_CODES"),
            ("travelbook.jobs.runner", "WAIT_CODES"),
        }
    ),
    "travelbook.interview.l4": frozenset({("travelbook.jobs.services", "newest_of")}),
    "travelbook.interview.l4_job": frozenset(
        {
            ("travelbook.jobs.runner", "PAUSE_CODES"),
            ("travelbook.jobs.runner", "WAIT_CODES"),
            ("travelbook.jobs.services", "enqueue"),
            ("travelbook.jobs.services", "running_before"),
        }
    ),
}


def pairs_of(module: str) -> list[tuple[str, str | None]]:
    """Every ``(base, imported name)`` pair the source imports, the world
    outside the project included: ``imports_of`` keeps ``travelbook`` only."""
    collector = ImportCollector(module)
    collector.visit(ast.parse(source_of(module)))
    return sorted({(base, name) for _, base, name, _ in collector.found})


def assert_the_seam(module: str) -> None:
    """No service of the runner and no service of the gateway beyond the two
    interfaces and beyond what ``TAKES_OF_THE_RUNNER`` names for the module,
    no import of the runner or the gateway as a whole, nothing of Celery --
    said on the pairs the module imports. Exactly: a name the table allows
    and the module no longer takes fails too."""
    imported = pairs_of(module)
    taken = {
        (base, name)
        for base, name in imported
        if base.startswith(("travelbook.jobs", "travelbook.gateway")) and base not in THE_INTERFACES
    }
    assert taken == TAKES_OF_THE_RUNNER[module], (
        module,
        sorted(taken ^ TAKES_OF_THE_RUNNER[module]),
    )
    forbidden = sorted(
        (base, name)
        for base, name in imported
        if base.split(".")[0] in CELERY_ROOTS or (base, name) in THE_BASES_OF_THE_WORLD_OUTSIDE
    )
    assert forbidden == [], (module, forbidden)


def test_the_module_of_l3_reaches_the_model_only_through_the_interfaces():
    """``interview.l3``, ``interview.planning`` and ``interview.l3_job`` import
    no service of the gateway and no service of the runner: the completer is
    an argument, a registry is an argument, and a job is what
    ``jobs.interface`` hands over. The seam is said on pairs, so
    ``from travelbook.jobs import services`` is read for what it is."""
    for module in MODULES:
        assert_the_seam(module)


def test_the_modules_of_l4_keep_the_same_seam():
    """``interview.l4`` and ``interview.l4_job`` stand to the runner and the
    gateway as the plan's modules do: no service of the gateway and no
    service of the runner -- the completer is an argument
    (``_LazyCompleter``, handed at the start by ``apps.ready``, builds a
    live one where the first job needs it), a registry is an argument, and a
    job is what ``jobs.interface`` hands over. The generic map permits
    ``interview`` the runner and the gateway wholesale, so the seam is said
    here, on pairs like the plan's: ``from travelbook import jobs`` and
    ``from travelbook.jobs import services`` are read for what they are, and
    ``celery`` and ``kombu`` are seen with them. What the modules take of
    the runner beyond the interfaces is exactly ``TAKES_OF_THE_RUNNER``:
    ``l4`` the newest job of its operation, read through the jobs' service,
    for the state its page reads; ``l4_job`` the codes of a pause and a wait
    for the handler of a job, the runner's ``enqueue`` for the one job of a
    boundary, and the jobs' own read of whether a job of the operation that
    started earlier still runs for the trip -- nothing else passes, and no
    job row is imported."""
    for module in ("travelbook.interview.l4", "travelbook.interview.l4_job"):
        assert_the_seam(module)


def test_the_output_of_one_l4_call_is_tied_to_the_bound_the_gateway_names():
    """The seam keeps the bound of one L4 output in the layer:
    ``l4.OUTPUT_RESERVE``, and the bound of the gateway out of ``l4`` -- the
    module reads no module of the gateway beyond ``gateway.interface``
    (``TAKES_OF_THE_RUNNER`` for it), so it cannot read ``gateway.config``.
    The constant is tied to the bound the gateway names for the operation,
    so the two cannot drift: ``output_bound("l4")``, 8000 on the head."""
    from travelbook.gateway import config as gateway_config
    from travelbook.interview import l4 as interview_l4

    assert gateway_config.output_bound(interview_l4.OPERATION) == interview_l4.OUTPUT_RESERVE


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
    """PR-05 registers the handler from the app's ``ready``; the registry of
    the runner and the gateway are imported only inside it, never at the
    module level. The app config of the interview imports ``django.apps``
    alone at the module level -- the unfiltered ``ast.Import`` and
    ``ast.ImportFrom`` nodes of the module's top level, the whole file and
    not only the text above ``def ready``, are exactly that -- and inside
    ``ready`` the four
    modules the one registration for the runner spans -- the gateway, the
    interview, the jobs and the L1 completer it reuses (a new base there is
    a decision, not a drift). The app config of ``knowledge`` carries no
    handler of the plan any more."""
    source = source_of("travelbook.interview.apps")
    _, _, ready = source.partition("\n    def ready")
    level_imports = []
    for node in ast.parse(source).body:
        if isinstance(node, ast.Import):
            level_imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            level_imports.append(node.module)
    assert level_imports == ["django.apps"], level_imports
    imported = imports_of("def ready" + ready, "travelbook.interview.apps")
    bases = {base for base, _name in imported}
    assert bases == {
        "travelbook.gateway",
        "travelbook.interview",
        "travelbook.jobs",
        "travelbook.knowledge.l1_job",
    }, bases
    knowledge = source_of("travelbook.knowledge.apps")
    assert "l3_job" not in knowledge


def test_the_seam_of_the_branch_is_one_call_that_hands_the_maker():
    """The interview app registers the targeted handler of the branch (PR-14)
    from its ``ready`` the way the knowledge app registers the handler of L4:
    the registry and the MAKER of the completer are given -- nothing of the
    gateway is built in a web process, and the completer is built once, at the
    first branch job, in a worker. The handler lives in a module of its own
    since the third round (``interview.l3_targeted``), which may import the
    fence of the runner; ``l3_job`` does not."""
    source = source_of("travelbook.interview.apps")
    registered = re.findall(r"l3_targeted\.register_targeted_maker\([^)]*\)", source)
    assert len(registered) == 1, registered
    assert "registry" in registered[0] and "default_completer" in registered[0]
    # Never a built completer in that one call: ``default_completer()`` is
    # how ``ready`` builds the completer of L3 and L4 when the mode is
    # offline, so the maker is told by the registration itself.
    assert "default_completer()" not in registered[0]


def test_the_module_of_the_branch_takes_the_fence_and_nothing_else():
    """The handler of the branch lives in a module of its own (third round):
    like the extraction's module, it may take the fence of the runner
    (``lease_is_ours`` before the call, ``checkpoint`` before the write) and
    nothing else of the runner, of the gateway, or of the interview's
    services, and it writes no evidence."""
    source = source_of("travelbook.interview.l3_targeted")
    imported = imports_of(source, "travelbook.interview.l3_targeted")
    bases = {base for base, _name in imported}
    assert not [
        base
        for base in bases
        if base.startswith("travelbook.gateway") and base != "travelbook.gateway.interface"
    ], bases
    # The fence is what the module needs the runner for -- ``lease_is_ours``
    # before the call and ``checkpoint`` before the write -- and nothing else
    # of it: no registry, no Celery, no interview services.
    taken = [(base, name) for base, name in imported if base.startswith("travelbook.jobs")]
    assert all(base in ("travelbook.jobs", "travelbook.jobs.interface") for base, _ in taken), taken
    assert ("travelbook.jobs", "services") in taken
    assert not [base for base in bases if "celery" in base.lower()]
    assert not [base for base in bases if base.startswith("travelbook.interview.services")]
    for name in ("lease_is_ours", "checkpoint"):
        assert re.findall(rf"jobs\.{name}\(", source), name
    found = WRITERS.findall(source)
    assert found == [], found

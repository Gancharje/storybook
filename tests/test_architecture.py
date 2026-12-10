"""The import rules of docs/architecture-review.md, section 2, enforced.

Every module under ``travelbook/`` is parsed. Each import is followed to the
module the name really comes from (a re-export through another module does not
hide its origin) and checked against the layered module map:

* a domain module imports only what the table allows, and nothing of the
  project files (settings, Celery, URL and WSGI modules);
* another module's ``models`` are reached only through that module's services,
  for entry points as well;
* entry points (``api``, ``web``) never import the provider adapter and never
  a task module; tasks are called through ``jobs`` services;
* outside ``gateway``, only ``gateway.interface`` and ``gateway.runtime`` are
  imported: every path to a paid transport passes the guard, structurally;
* ``jobs.tasks``, Celery and its broker library are used only inside ``jobs``;
* a domain package ``__init__`` imports no project module: no re-exports;
* domain code makes no dynamic import (``importlib``, ``__import__``, ``exec``,
  ``eval``, the Django module loader) and names no project module in a string
  literal that is written out in full.

What this test cannot see, and a review therefore covers:

* an alias made by assignment (``Trip = models.Trip``);
* a module name put together at run time (an f-string, concatenation);
* a model named by label (``apps.get_model("trips", "Trip")``). Relation
  strings such as ``ForeignKey("trips.Trip")`` are wanted: they are how lower
  layers refer to a model without importing it.
"""

import ast
import re
import sys
from pathlib import Path

import pytest
from django.apps import apps

import travelbook

PROJECT = "travelbook"
PACKAGE_ROOT = Path(travelbook.__file__).resolve().parent
# What only ``jobs`` uses: the task library and its broker.
CELERY_ROOTS = ("celery", "kombu")

# The table of the architecture review: module -> modules it may import.
ALLOWED = {
    "core": set(),
    "contracts": {"core"},
    "accounts": {"core"},
    "trips": {"core", "accounts", "jobs"},
    "jobs": {"core"},
    "gateway": {"core", "contracts", "jobs"},
    "catalog": {"core", "contracts", "trips"},
    "knowledge": {"core", "contracts", "trips", "jobs", "gateway", "catalog"},
    "interview": {"core", "contracts", "trips", "jobs", "gateway", "catalog", "knowledge"},
    "editorial": {
        "core",
        "contracts",
        "trips",
        "jobs",
        "gateway",
        "catalog",
        "knowledge",
        "interview",
    },
    "artwork": {
        "core",
        "contracts",
        "trips",
        "jobs",
        "gateway",
        "catalog",
        "knowledge",
        "editorial",
    },
    "publishing": {"core", "trips", "jobs", "catalog", "editorial", "artwork"},
}
ENTRY_MODULES = {"api", "web"}
DOMAIN_MODULES = set(ALLOWED) | ENTRY_MODULES
# The provider adapter: entry points call services, never an adapter.
ADAPTER_MODULES = {"gateway"}
# The public face of the gateway (ruling D): outside it, only these two files
# are imported -- the types a layer speaks, and the accessor that hands out a
# completer. The transport, the completer, the record and the configuration
# are the gateway's own.
GATEWAY_PUBLIC = ("interface", "runtime")
# Files of the project package itself (settings, Celery, root URL, WSGI) may
# import each other, the entry points and the shared kernel, nothing else.
PROJECT_FILES = {"", "settings", "apps", "celery", "urls", "wsgi"}
PROJECT_FILES_MAY_IMPORT = ENTRY_MODULES | {"core"} | PROJECT_FILES
# The task module is private to ``jobs``; other modules call its services.
TASK_MODULE = ("jobs", "tasks")

_DOTTED_PROJECT_MODULE = re.compile(r"travelbook(\.[A-Za-z_][A-Za-z0-9_]*)+")
_DYNAMIC_IMPORT_MODULES = ("importlib", "django.utils.module_loading")

Entry = tuple[int, str, "str | None", "str | None"]


def split(dotted: str) -> tuple[str, str]:
    """``(top-level module, file)`` of a dotted name inside the project."""
    parts = dotted.split(".")
    if len(parts) == 1:
        return "", "__init__"
    return parts[1], (parts[-1] if len(parts) > 2 else "__init__")


def iter_python_files():
    """``(dotted module name, path, is package)`` for every file of the project."""
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        parts = list(path.relative_to(PACKAGE_ROOT.parent).with_suffix("").parts)
        is_package = parts[-1] == "__init__"
        if is_package:
            parts = parts[:-1]
        yield ".".join(parts), path, is_package


def _is_type_checking_test(node: ast.AST) -> bool:
    if isinstance(node, ast.Name):
        return node.id == "TYPE_CHECKING"
    return isinstance(node, ast.Attribute) and node.attr == "TYPE_CHECKING"


class ImportCollector(ast.NodeVisitor):
    """Every import of a module at run time.

    ``found`` holds ``(line, base module, imported name or None, bound name or
    None)``. A plain ``import a.b`` has no name; ``from a import b as c``
    imports name ``b`` from ``a`` and binds ``c``.
    """

    def __init__(self, module: str, is_package: bool = False):
        self.module = module
        self.is_package = is_package
        self.found: list[Entry] = []

    def visit_If(self, node: ast.If) -> None:
        # Imports under ``if TYPE_CHECKING:`` do not exist at run time; the
        # ``else`` branch does.
        if _is_type_checking_test(node.test):
            self.visit_all(node.orelse)
        else:
            self.visit_all(node.body)
            self.visit_all(node.orelse)

    def visit_all(self, nodes: list[ast.stmt]) -> None:
        for node in nodes:
            self.visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.found.append((node.lineno, alias.name, None, alias.asname))

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.level == 0:
            base = node.module or ""
        else:
            # The package the module lives in; a package is its own anchor.
            parts = self.module.split(".")
            if not self.is_package:
                parts = parts[:-1]
            # Each leading dot beyond the first goes one level up.
            anchor = ".".join(parts[: len(parts) - (node.level - 1)])
            base = f"{anchor}.{node.module}" if node.module else anchor
        for alias in node.names:
            if alias.name == "*":
                self.found.append((node.lineno, base, None, None))
            else:
                self.found.append((node.lineno, base, alias.name, alias.asname or alias.name))


def imports_of(source: str, module: str, is_package: bool = False) -> list[tuple[str, str | None]]:
    """Project ``(base module, imported name or None)`` pairs, for the tests here."""
    collector = ImportCollector(module, is_package)
    collector.visit(ast.parse(source))
    return sorted(
        {(base, name) for _, base, name, _ in collector.found if base.startswith(PROJECT)}
    )


def scan_project() -> dict[str, list[Entry]]:
    """``{module: imports}`` for every file of the project package."""
    scan = {}
    for module, path, is_package in iter_python_files():
        collector = ImportCollector(module, is_package)
        collector.visit(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
        scan[module] = collector.found
    return scan


def bound_names(scan) -> dict[str, dict[str, tuple[str, str | None]]]:
    """``{module: {bound name: (base module, imported name or None)}}`` for every scan.

    A name bound by ``import travelbook.x.y as alias`` is recorded with no
    imported name: the alias stands for the whole module.
    """
    origins: dict[str, dict[str, tuple[str, str | None]]] = {}
    for module, entries in scan.items():
        for _line, base, name, bound in entries:
            if bound is None:
                continue
            if name is None and not base.startswith((PROJECT, *CELERY_ROOTS)):
                continue
            origins.setdefault(module, {})[bound] = (base, name)
    return origins


def resolve(base: str, name: str | None, origins, scanned: set[str], seen: tuple = ()) -> str:
    """The module a name really comes from, following re-exports."""
    if name is None:
        return base
    if f"{base}.{name}" in scanned:  # a submodule of a project package
        return f"{base}.{name}"
    chain = origins.get(base, {})
    if name in chain and (base, name) not in seen:
        next_base, next_name = chain[name]
        if next_name is None:  # the name stands for that whole module
            return next_base
        return resolve(next_base, next_name, origins, scanned, (*seen, (base, name)))
    return base


def is_models(dotted: str) -> bool:
    """A ``models`` module or package of a domain module, at any depth below it."""
    parts = dotted.split(".")
    return len(parts) > 2 and parts[0] == PROJECT and parts[2] == "models"


def violations(scan=None) -> list[str]:
    found = []
    if scan is None:
        scan = scan_project()
    origins = bound_names(scan)
    scanned = set(scan)
    for module, entries in scan.items():
        own_top = split(module)[0]
        for line, base, name, _bound in entries:
            if not base.startswith((PROJECT, *CELERY_ROOTS)):
                continue
            written = f"{base}.{name}" if name else base
            origin = resolve(base, name, origins, scanned)
            target_top = split(origin)[0]

            if origin.startswith(CELERY_ROOTS):
                if own_top != "jobs" and own_top not in {"", "celery"}:
                    found.append(f"{module}:{line} uses Celery ({written}); only jobs does")
            elif own_top in PROJECT_FILES:
                if target_top not in PROJECT_FILES_MAY_IMPORT:
                    found.append(
                        f"{module}:{line} imports {written} (a project file may import only "
                        "other project files, entry points and core)"
                    )
            elif target_top in PROJECT_FILES:
                # Domain code reads django.conf.settings, never a settings module.
                found.append(f"{module}:{line} imports {written} (not allowed in a domain module)")
            elif split(module)[1] == "__init__":
                found.append(
                    f"{module}:{line} imports {written} (a domain package __init__ imports "
                    "no project module: no re-exports)"
                )
            elif split(origin) == TASK_MODULE and own_top != "jobs":
                found.append(
                    f"{module}:{line} imports {written} (tasks are private to jobs; "
                    "call a jobs service)"
                )
            elif target_top != own_top and is_models(origin):
                # Another module's models are reached only through its services.
                found.append(
                    f"{module}:{line} imports {written} from {origin} (models of another "
                    "module are reached only through its services)"
                )
            elif own_top in ENTRY_MODULES and target_top in ADAPTER_MODULES:
                found.append(
                    f"{module}:{line} imports {written} (entry points never call an "
                    "adapter; call a service)"
                )
            elif (
                own_top != "gateway"
                and target_top == "gateway"
                and split(origin)[1] not in GATEWAY_PUBLIC
            ):
                # Ruling D: every path to a paid transport passes the guard,
                # structurally -- a caller outside gateway reaches the types
                # (``gateway.interface``) and the accessor
                # (``gateway.runtime``), never a transport, a completer, a
                # record or the configuration.
                found.append(
                    f"{module}:{line} imports {written} (outside gateway only "
                    "gateway.interface and gateway.runtime are imported; call a "
                    "service, never an adapter)"
                )
            elif target_top != own_top and target_top not in ALLOWED.get(own_top, DOMAIN_MODULES):
                found.append(
                    f"{module}:{line} imports {written} (allowed for {own_top}: "
                    f"{sorted(ALLOWED.get(own_top, DOMAIN_MODULES))})"
                )
    return found


def _excluded_literals(tree: ast.AST) -> set[int]:
    """String literals that are not module references: docstrings, and the
    ``name`` of a Django app configuration class (``AppConfig.name`` is a dotted
    path by definition, and ``apps.py`` files are Django's own mechanism)."""
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            body = getattr(node, "body", [])
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                ids.add(id(body[0].value))
        if isinstance(node, ast.ClassDef) and any(
            (isinstance(base, ast.Name) and base.id == "AppConfig")
            or (isinstance(base, ast.Attribute) and base.attr == "AppConfig")
            for base in node.bases
        ):
            # Only there: a ``name`` assigned anywhere else is an ordinary string.
            for statement in node.body:
                if (
                    isinstance(statement, ast.Assign)
                    and isinstance(statement.value, ast.Constant)
                    and any(
                        isinstance(target, ast.Name) and target.id == "name"
                        for target in statement.targets
                    )
                ):
                    ids.add(id(statement.value))
    return ids


# Calls that run code given as text, and so can import anything.
_TEXT_EXECUTORS = ("exec", "eval")


def _code_from_text_called(node: ast.AST) -> str | None:
    """The name of a call that runs code given as text, or imports by a name
    built at run time; None for any other node.

    ``exec`` and ``eval`` count only as plain calls: a method of the same name
    (``expression.eval()``) is ordinary code.
    """
    if not isinstance(node, ast.Call):
        return None
    function = node.func
    if isinstance(function, ast.Name) and function.id in ("__import__", *_TEXT_EXECUTORS):
        return function.id
    if isinstance(function, ast.Attribute) and function.attr == "__import__":
        return "__import__"  # ``builtins.__import__``
    return None


def dynamic_import_problems(module: str, source: str) -> list[str]:
    """Dynamic imports and project module names in strings, for one module."""
    found = []
    tree = ast.parse(source)
    documentation = _excluded_literals(tree)
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names = [node.module or ""] + [
                f"{node.module}.{alias.name}" if node.module else alias.name for alias in node.names
            ]
        for name in names:
            if name in _DYNAMIC_IMPORT_MODULES or name.startswith(
                tuple(part + "." for part in _DYNAMIC_IMPORT_MODULES)
            ):
                found.append(f"{module}:{node.lineno} imports {name}")
        called = _code_from_text_called(node)
        if called:
            found.append(f"{module}:{node.lineno} calls {called}")
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in documentation
            and _DOTTED_PROJECT_MODULE.fullmatch(node.value.strip())
        ):
            found.append(f"{module}:{node.lineno} names a project module in a string: {node.value}")
    return found


def dynamic_imports() -> list[str]:
    """``dynamic_import_problems`` for every domain module of the project."""
    return [
        problem
        for module, path, _ in iter_python_files()
        if split(module)[0] not in PROJECT_FILES
        for problem in dynamic_import_problems(module, path.read_text(encoding="utf-8"))
    ]


# A model looked up by its label (``apps.get_model``) is a way around the
# module map: the rows of another app are reached through its services and
# through the relations the models of this app declare, never by a label.
# The exceptions are named here, in ONE place -- module: fragments of the
# line that is allowed. Today none is needed in the gateway (ruling of the
# second review, V11: the anchor of the gate is named by its id, and its
# revision is read through the foreign key the jobs declare).
_LABEL_LOOKUPS: dict[str, tuple[str, ...]] = {}


def label_lookup_problems(module: str, source: str) -> list[str]:
    """The models looked up by their label in one module, but for the
    exceptions named in ``_LABEL_LOOKUPS``."""
    allowed = _LABEL_LOOKUPS.get(module, ())
    found = []
    for number, line in enumerate(source.splitlines(), start=1):
        if "get_model(" not in line:
            continue
        if any(fragment in line for fragment in allowed):
            continue
        found.append(f"{module}:{number} looks a model up by its label: {line.strip()}")
    return found


def label_lookups() -> list[str]:
    """``label_lookup_problems`` for every domain module of the project."""
    return [
        problem
        for module, path, _ in iter_python_files()
        if split(module)[0] not in PROJECT_FILES
        for problem in label_lookup_problems(module, path.read_text(encoding="utf-8"))
    ]


def test_the_allowed_table_is_acyclic():
    remaining = {module: set(targets) for module, targets in ALLOWED.items()}
    resolved = []
    while remaining:
        ready = sorted(module for module, targets in remaining.items() if not targets)
        assert ready, f"cycle in the module map: {sorted(remaining)}"
        for module in ready:
            resolved.append(module)
            del remaining[module]
        for targets in remaining.values():
            targets.difference_update(ready)
    assert resolved[0] == "core"


@pytest.mark.parametrize(
    ("source", "module", "is_package", "expected"),
    [
        (
            "from .models import Trip",
            "travelbook.trips.services",
            False,
            [("travelbook.trips.models", "Trip")],
        ),
        (
            "from travelbook.core import refs",
            "travelbook.trips.services",
            False,
            [("travelbook.core", "refs")],
        ),
        (
            "import travelbook.core.refs as r",
            "travelbook.trips.services",
            False,
            [("travelbook.core.refs", None)],
        ),
        (
            "from ..core import errors",
            "travelbook.trips.services",
            False,
            [("travelbook.core", "errors")],
        ),
        ("from . import services", "travelbook.trips", True, [("travelbook.trips", "services")]),
        ("from .celery import app", "travelbook", True, [("travelbook.celery", "app")]),
        ("from django.db import models", "travelbook.trips.models", False, []),
    ],
)
def test_import_collector_resolves_names(source, module, is_package, expected):
    assert imports_of(source, module, is_package) == expected


def test_type_checking_imports_are_not_run_time_dependencies():
    source = (
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    from travelbook.core import x\n"
        "else:\n"
        "    from travelbook.gateway import y\n"
    )
    # The if branch does not run; the else branch does and its import counts.
    assert imports_of(source, "travelbook.trips.services") == [("travelbook.gateway", "y")]


def named(*entries) -> dict[str, list[Entry]]:
    """A scan of synthetic modules: ``named((module, base, imported name), ...)``."""
    scan: dict[str, list[Entry]] = {}
    for module, base, name in entries:
        scan.setdefault(module, []).append((1, base, name, name))
    return scan


RULES = [
    # a higher layer may import every module the table lists -- except the
    # gateway's own files: ruling D leaves it interface and runtime only.
    ("travelbook.knowledge.services", "travelbook.gateway.client", False),
    # the gateway's public face is its interface and its runtime, nothing else
    ("travelbook.knowledge.services", "travelbook.gateway.interface", True),
    ("travelbook.knowledge.services", "travelbook.gateway.runtime", True),
    ("travelbook.knowledge.services", "travelbook.gateway.completer", False),
    ("travelbook.knowledge.services", "travelbook.gateway.transport", False),
    ("travelbook.knowledge.services", "travelbook.gateway.config", False),
    ("travelbook.catalog.services", "travelbook.gateway.models", False),
    ("travelbook.trips.services", "travelbook.jobs.services", True),
    ("travelbook.web.views", "travelbook.knowledge.services", True),
    ("travelbook.trips.services", "travelbook.trips.models", True),
    ("travelbook.urls", "travelbook.web.urls", True),
    ("travelbook.urls", "travelbook.settings", True),
    ("travelbook.jobs.tasks", "travelbook.jobs.registry", True),
    # the reverse direction is a cycle
    ("travelbook.trips.services", "travelbook.gateway.client", False),
    ("travelbook.jobs.tasks", "travelbook.trips.services", False),
    ("travelbook.core.refs", "travelbook.contracts.schemas", False),
    ("travelbook.artwork.producers", "travelbook.interview.services", False),
    # publishing never calls a model
    ("travelbook.publishing.renderer", "travelbook.gateway.client", False),
    # another module's models are reached through its services, everywhere
    ("travelbook.knowledge.services", "travelbook.trips.models", False),
    ("travelbook.web.views", "travelbook.trips.models", False),
    ("travelbook.api.views", "travelbook.trips.models", False),
    # entry points call services, never an adapter or a task
    ("travelbook.web.views", "travelbook.gateway.client", False),
    ("travelbook.api.views", "travelbook.gateway.client", False),
    ("travelbook.web.views", "travelbook.jobs.tasks", False),
    # domain code never imports settings, Celery or a URL module
    ("travelbook.core.health", "travelbook.settings.base", False),
    ("travelbook.knowledge.services", "travelbook.celery", False),
    ("travelbook.publishing.renderer", "travelbook.urls", False),
    # a project file imports entry points and core only
    ("travelbook.urls", "travelbook.knowledge.services", False),
]


@pytest.mark.parametrize(("module", "target", "allowed"), RULES)
def test_rules(module, target, allowed):
    found = violations(named((module, target, None)))
    assert (found == []) is allowed, found


def test_a_reexport_does_not_hide_the_origin():
    # trips/__init__ re-exports a model; knowledge imports it from the package.
    scan = named(
        ("travelbook.trips", "travelbook.trips.models", "Trip"),
        ("travelbook.knowledge.services", "travelbook.trips", "Trip"),
    )
    problems = violations(scan)
    assert len(problems) == 2, problems
    assert "__init__ imports no project module" in problems[0]
    assert "models of another module" in problems[1]


def test_a_reexport_through_a_helper_does_not_hide_the_adapter():
    # web/helpers re-exports the gateway client; a view imports it.
    scan = named(
        ("travelbook.web.helpers", "travelbook.gateway.client", "call"),
        ("travelbook.web.views", "travelbook.web.helpers", "call"),
    )
    problems = violations(scan)
    assert len(problems) == 2, problems
    assert all("never call an adapter" in problem for problem in problems)


def test_a_reexport_of_celery_is_caught():
    # jobs/__init__ re-exports a decorator; knowledge imports it.
    scan = named(
        ("travelbook.jobs", "celery", "shared_task"),
        ("travelbook.knowledge.services", "travelbook.jobs", "shared_task"),
    )
    problems = violations(scan)
    assert len(problems) == 1, problems
    assert "only jobs does" in problems[0]


def test_celery_inside_jobs_and_the_project_files_is_allowed():
    scan = named(
        ("travelbook.jobs.tasks", "celery", "shared_task"),
        ("travelbook.jobs.tasks", "travelbook.jobs.services", "enqueue"),
        ("travelbook", "travelbook.celery", "app"),
        ("travelbook.celery", "celery", "Celery"),
    )
    assert violations(scan) == []


def test_domain_package_init_may_import_nothing_from_the_project():
    scan = named(("travelbook.knowledge", "travelbook.knowledge.services", "create"))
    problems = violations(scan)
    assert problems and "no re-exports" in problems[0]


def test_a_module_bound_to_another_name_is_followed_to_its_origin():
    # artwork/producers binds a public gateway module to a name; publishing
    # imports that name, which stands for the whole module.
    scan = {
        "travelbook.artwork.producers": [(3, "travelbook.gateway.interface", None, "client")],
        "travelbook.publishing.renderer": [(7, "travelbook.artwork.producers", "client", "client")],
    }
    problems = violations(scan)
    assert len(problems) == 1, problems
    assert problems[0].startswith(
        "travelbook.publishing.renderer:7 imports travelbook.artwork.producers.client "
        "(allowed for publishing:"
    )


def test_the_broker_library_counts_as_celery():
    outside = violations(named(("travelbook.knowledge.services", "kombu", "Connection")))
    assert outside == [
        "travelbook.knowledge.services:1 uses Celery (kombu.Connection); only jobs does"
    ]
    assert violations(named(("travelbook.jobs.tasks", "kombu", "Connection"))) == []


def test_a_models_package_is_recognised_at_any_depth():
    # ``trips/models/base.py`` instead of ``trips/models.py`` changes nothing.
    other = violations(
        named(("travelbook.knowledge.services", "travelbook.trips.models.base", "Trip"))
    )
    assert len(other) == 1 and "models of another module" in other[0]
    own = violations(named(("travelbook.trips.services", "travelbook.trips.models.base", "Trip")))
    assert own == []


def test_dynamic_import_problems_are_found():
    source = (
        '"""A docstring may name travelbook.jobs.tasks."""\n'
        "import importlib\n"
        "import importlib.util\n"
        'x = __import__("os")\n'
        'y = "travelbook.gateway.client"\n'
        'z = f"travelbook.core.{name}"\n'
        'w = "see travelbook.core.refs for details"\n'
    )
    assert dynamic_import_problems("travelbook.trips.services", source) == [
        "travelbook.trips.services:2 imports importlib",
        "travelbook.trips.services:3 imports importlib.util",
        "travelbook.trips.services:4 calls __import__",
        "travelbook.trips.services:5 names a project module in a string: travelbook.gateway.client",
    ]


def test_dynamic_import_problems_allow_ordinary_code():
    source = (
        "import logging\n"
        "from django.apps import AppConfig\n"
        "from django.conf import settings\n"
        "logger = logging.getLogger(__name__)\n"
        'MESSAGE = "cannot reach travelbook.jobs right now"\n'
        "class TripsConfig(AppConfig):\n"
        '    name = "travelbook.trips"\n'
    )
    assert dynamic_import_problems("travelbook.trips.apps", source) == []


def test_the_loader_imported_from_its_parent_and_other_hidden_imports_are_found():
    # The calls are written from the names the rule knows, so that this file
    # does not itself contain a line that runs code given as text.
    calls = [f"{name}(argument)" for name in _TEXT_EXECUTORS]
    source = (
        "\n".join(
            [
                "from django.utils import module_loading",
                "import builtins",
                "builtins.__import__('x')",
                *calls,
                "expression.eval()",  # a method of that name is ordinary code
            ]
        )
        + "\n"
    )
    assert dynamic_import_problems("travelbook.trips.services", source) == [
        "travelbook.trips.services:1 imports django.utils.module_loading",
        "travelbook.trips.services:3 calls __import__",
        *[
            f"travelbook.trips.services:{number} calls {name}"
            for number, name in enumerate(_TEXT_EXECUTORS, start=4)
        ],
    ]


def test_a_module_name_assigned_outside_an_app_config_is_a_reference():
    # The exemption of ``name = "..."`` is for Django app configurations only.
    source = 'name = "travelbook.jobs.tasks"\n'
    assert dynamic_import_problems("travelbook.trips.services", source) == [
        "travelbook.trips.services:1 names a project module in a string: travelbook.jobs.tasks"
    ]


def test_a_model_named_by_label_and_relation_strings_are_not_imports():
    # A relation string is how a lower layer refers to a model without
    # importing it; the label lookup beside it is caught by the rule of its
    # own (``test_no_label_lookup_of_a_model_in_domain_code``), not here.
    source = (
        "from django.apps import apps\n"
        "from django.db import models\n"
        'Trip = apps.get_model("trips", "Trip")\n'
        'trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE)\n'
    )
    assert dynamic_import_problems("travelbook.catalog.services", source) == []


def test_a_label_lookup_in_domain_code_is_found():
    source = 'from django.apps import apps\nTrip = apps.get_model("trips", "Trip")\n'
    assert label_lookup_problems("travelbook.gateway.runtime", source) == [
        "travelbook.gateway.runtime:2 looks a model up by its label: "
        'Trip = apps.get_model("trips", "Trip")'
    ]


def test_a_label_lookup_exception_is_named_in_one_place(monkeypatch):
    # The exceptions live in the one table, and hold for the module that
    # names them alone.
    source = 'Trip = apps.get_model("trips", "Trip")\n'
    assert label_lookup_problems("travelbook.trips.services", source) != []
    monkeypatch.setattr(
        sys.modules[__name__],
        "_LABEL_LOOKUPS",
        {"travelbook.trips.services": ('get_model("trips"')},
    )
    assert label_lookup_problems("travelbook.trips.services", source) == []
    assert label_lookup_problems("travelbook.gateway.runtime", source) != []


def test_no_label_lookup_of_a_model_in_domain_code():
    problems = label_lookups()
    assert not problems, "\n".join(problems)


def test_every_module_of_the_map_exists():
    packages = {split(module)[0] for module, _, _ in iter_python_files()}
    assert packages - PROJECT_FILES == DOMAIN_MODULES


def test_app_configs_declare_their_package_and_a_unique_label():
    ours = [config for config in apps.get_app_configs() if config.name.startswith(PROJECT)]
    labels = [config.label for config in ours]
    assert len(labels) == len(set(labels))
    for config in ours:
        if config.name != PROJECT:
            assert config.name == f"{PROJECT}.{config.label}"


def test_no_violation_of_the_module_map():
    problems = violations()
    assert not problems, "\n".join(problems)


def test_no_dynamic_import_in_domain_code():
    assert dynamic_imports() == []


# Lane B — PR-08


def _file_of(module: str) -> Path:
    return PACKAGE_ROOT.joinpath(*module.split(".")[1:]).with_suffix(".py")


@pytest.mark.parametrize("entry", ["travelbook.api.l1", "travelbook.web.l1"])
def test_an_entry_point_of_l1_reads_what_knowledge_counted_through_its_services(entry):
    """The progress page and its API route reach knowledge through ``analysis``
    alone: never the job handlers (the runner registers them), the prompt, or
    the overlay; and nothing of the gateway."""
    imported = imports_of(_file_of(entry).read_text(encoding="utf-8"), entry)
    reached = [pair for pair in imported if pair[0].startswith("travelbook.knowledge")]
    assert reached == [("travelbook.knowledge", "analysis")]
    assert not any(base.startswith("travelbook.gateway") for base, _name in imported)


# Lane B — PR-09


@pytest.mark.parametrize("entry", ["travelbook.api.l2", "travelbook.web.l2"])
def test_an_entry_point_of_l2_reads_what_knowledge_grouped_through_its_services(entry):
    """The topics page and its API route reach knowledge through ``grouping``
    alone: never the job handlers (the runner registers them), the prompt, the
    snapshot or the services that write; and nothing of the gateway."""
    imported = imports_of(_file_of(entry).read_text(encoding="utf-8"), entry)
    reached = [pair for pair in imported if pair[0].startswith("travelbook.knowledge")]
    assert reached == [("travelbook.knowledge", "grouping")]
    assert not any(base.startswith("travelbook.gateway") for base, _name in imported)


def test_the_module_of_l2_reaches_the_model_only_through_the_interfaces():
    """``knowledge.l2`` and ``knowledge.grouping`` never import ``registry``
    or ``services`` of ``travelbook.jobs``: the runner's services and its
    registry are the job layer's, and a job is what ``jobs.interface`` hands
    over. ``knowledge.l2_job`` is the registrar: it imports ``registry`` of
    ``travelbook.jobs`` at its top, to register the operation with the
    runner, and ``services`` inside ``register()``, the checkpoint of a paid
    call and the pause of a person -- and no other name of ``travelbook.jobs``
    anywhere, in the plain spelling or the dotted-module form
    (``from travelbook.jobs.services import x``, ``import travelbook.jobs.registry``);
    for the registrar the dotted modules are as forbidden, outside
    ``register()``."""
    forbidden = {
        ("travelbook.jobs", "registry"),
        ("travelbook.jobs", "services"),
    }
    forbidden_bases = ("travelbook.jobs.services", "travelbook.jobs.registry")
    for module in ("travelbook.knowledge.l2", "travelbook.knowledge.grouping"):
        imported = imports_of(_file_of(module).read_text(encoding="utf-8"), module)
        assert not (
            forbidden & set(imported) or any(base in forbidden_bases for base, _name in imported)
        ), module
    source = _file_of("travelbook.knowledge.l2_job").read_text(encoding="utf-8")
    collector = ImportCollector("travelbook.knowledge.l2_job")
    collector.visit(ast.parse(source))
    register = next(
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef) and node.name == "register"
    )
    outside, inside = set(), set()
    for line, base, name, _bound in collector.found:
        if base != "travelbook.jobs" or name is None:
            continue
        (inside if register.lineno <= line <= register.end_lineno else outside).add(name)
    assert outside == {"registry"}  # the operation is registered with the runner
    assert inside == {"services"}  # the checkpoint and the pause are the runner's
    dotted = [
        f"line {line}: the dotted module {base} of the runner, outside register()"
        for line, base, _name, _bound in collector.found
        if base in forbidden_bases and not (register.lineno <= line <= register.end_lineno)
    ]
    assert not dotted, "; ".join(dotted)


# Lane B — PR-11


def test_the_interview_reaches_no_gateway_and_no_runner():
    """``travelbook.interview`` shows the plan and writes what a person chose
    through knowledge alone: nothing of the gateway (a model is never called
    from the session) and nothing of the job runner (the dispatch of L4 is
    PR-13, through a service)."""
    for module in (
        "travelbook.interview.services",
        "travelbook.interview.models",
        "travelbook.interview.refs",
        "travelbook.interview.rules",
    ):
        imported = imports_of(_file_of(module).read_text(encoding="utf-8"), module)
        assert not [pair for pair in imported if pair[0].startswith("travelbook.gateway")], module
        assert not [pair for pair in imported if pair[0].startswith("travelbook.jobs")], module

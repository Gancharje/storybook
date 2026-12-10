"""Validate the TravelBook engineering kit committed in this repository.

Stdlib-only on purpose: this is the first CI gate (PR-00) and runs before any
project dependency exists. It checks

* ``AGENTS.md`` and the project Skills / subagent definitions against the ZCode
  file-format rules (name rules, description limit, read-only allowlists) and
  against the hashes recorded when they were copied from the handoff;
* presence and shape of the project management documents;
* internal consistency of the shared live-budget ledger, including that it
  stays within the owner-authorized cap;
* shape of the handoff baseline manifest;
* a hygiene scan of the repository text files for credential-shaped strings.

Exit status 0 when every check passes, 1 otherwise. No network, no secrets.

Usage: ``python -I tools/check_engineering_kit.py [REPO_ROOT]``
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

EXPECTED_SKILLS = {
    "django-engineering",
    "llm-evaluation",
    "premium-ui-ux",
    "print-pdf-qa",
    "production-deployment",
    "runware-integration",
    "security-and-privacy",
    "travelbook-architecture",
    "travelbook-pr-workflow",
    "travelbook-prompt-engineering",
    "visual-lego",
}
EXPECTED_AGENTS = {
    "backend-engineer",
    "code-reviewer",
    "frontend-designer",
    "prompt-engineer",
    "qa-engineer",
}
EXPECTED_KIT_PATHS = {
    "AGENTS.md",
    *(f".zcode/agents/{name}.md" for name in sorted(EXPECTED_AGENTS)),
    *(f".zcode/skills/{name}/SKILL.md" for name in sorted(EXPECTED_SKILLS)),
}
READ_ONLY_AGENTS = {"code-reviewer", "prompt-engineer"}
READ_ONLY_TOOLS = {"Read", "Grep", "Glob"}
SKILL_NAME = re.compile(r"^[a-z0-9-]+$")
AGENT_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{2,49}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
# Decimal string, up to 12 places: a reservation of 3001 tokens at $0.102 per
# million is 0.000306102, so two places are not enough.
MONEY = re.compile(r"^\d{1,6}(\.\d{1,12})?$")
MAX_DESCRIPTION = 1024

# Owner-authorized live-development budget. Changing these numbers is a decision
# for the owner, not for a contributor: edit here only together with the ledger.
# The stage PR-08 (cap 0.10) was created by the Lead on 2026-12-09 inside this
# total, for the live gate of PR-08, and the owner confirmed it on 2026-12-10
# ("Подтверждаю лимит, используй столько сколько тебе потребуется на любом шаге"
# -- I confirm the limit; use as much as you need at any step): live calls may
# be made at any step as the work needs, within the authorized total. The stage
# PR-09 (cap 0.10) was created by the Lead on 2026-12-10 inside the same total,
# for the live gate of L2, under the same confirmation.
AUTHORIZED_TOTAL = Decimal("5.00")
STAGE_CAPS = {
    "PR-07": Decimal("0.25"),
    "PR-08": Decimal("0.10"),
    "PR-09": Decimal("0.10"),
    "PR-22": Decimal("0.50"),
    "PR-32": Decimal("1.50"),
    "PR-33": Decimal("2.00"),
    "documented_fix_reserve": Decimal("0.75"),
}
MONEY_STATES = ("settled_actual", "estimated", "unknown", "reserved")
ENTRY_REQUIRED = ("id", "date", "stage", "state", "amount_usd", "purpose", "model")
ENTRY_STATES = {
    "settled": "settled_actual",
    "estimated": "estimated",
    "unknown": "unknown",
    "reserved": "reserved",
}

REQUIRED_DOCS = (
    "AGENTS.md",
    "PROGRESS.md",
    "docs/decisions.md",
    "docs/architecture-review.md",
    "docs/inventory.md",
)
# Every line of the progress template: a rewrite must keep each label so that a
# new session can always resume.
PROGRESS_LABELS = (
    "Handoff version",
    "Repo, branch",
    "Environment and run commands",
    "Current PR",
    "Completed PRs with evidence",
    "Pending/blocked PRs",
    "API models verified",
    "Gates",
    "Decisions/deviations",
    "Next precise action",
    "Runware budget ledger",
    "Model capability proof",
    "Art task recovery",
    "GitHub repo URL",
    "G6 deployment",
    "Photo intake scope",
)

# The baseline manifest is a sha256sum-format file with comment-delimited sections.
BASELINE_FILE = "docs/handoff-baseline.sha256"
BASELINE_LINE = re.compile(r"^([0-9a-f]{64}) [ \t]\*?(.+)$")
BASELINE_SECTION = re.compile(r"^# --- ([a-z0-9_]+)")
BASELINE_META = {
    "archive_sha256": re.compile(r"^# archive_sha256: [0-9a-f]{64}$"),
    "sha256sums_sha256": re.compile(r"^# sha256sums_sha256: [0-9a-f]{64}$"),
}
# Section name -> exact number of entries, or None for "at least one".
BASELINE_SECTIONS = {
    "agent_kit": len(EXPECTED_KIT_PATHS),
    "runtime_prompts_v1_3_baseline": 8,
    "normative_files": None,
    "synthetic_examples": None,
    "specification": None,
}

THIS_FILE = Path(__file__).resolve()
TEXT_SUFFIXES = {
    ".md",
    ".sha256",
    ".json",
    ".py",
    ".sh",
    ".mjs",
    ".yml",
    ".yaml",
    ".toml",
    ".ini",
    ".cfg",
    ".txt",
    ".example",
}
# Spacing around the separator is horizontal only: a blank value at the end of
# a line must not be read together with the next line's variable name.
SECRET_PATTERNS = (
    (
        "private key material",
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----\s*\n[A-Za-z0-9+/=]{40,}"),
    ),
    (
        "named credential assigned a value",
        re.compile(
            r"\b(?:RUNWARE_API_KEY|DJANGO_SECRET_KEY|[A-Z0-9_]*(?:_API_KEY|_SECRET_KEY|_ACCESS_TOKEN|_AUTH_TOKEN|_PASSWORD))[\"']?[ \t]*[:=][ \t]*['\"]?[A-Za-z0-9+/=_.-]{8,}"
        ),
    ),
    (
        "credential-shaped assignment",
        re.compile(
            r"(?i)\b(?:password|passwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token|token)[\"']?[ \t]*[:=][ \t]*['\"]?[A-Za-z0-9+/=_-]{20,}"
        ),
    ),
    # The rule for application and test source only, where a credential name is
    # followed by a message as often as by a value: a quoted string of eight or
    # more characters assigned to it is a value, whatever precedes the name.
    (
        "credential name assigned a quoted value",
        re.compile(
            r"\b(?:RUNWARE_API_KEY|DJANGO_SECRET_KEY|[A-Z0-9_]*(?:_API_KEY|_SECRET_KEY|_ACCESS_TOKEN|_AUTH_TOKEN|_PASSWORD))[\"']?[ \t]*[:=][ \t]*[\"'][A-Za-z0-9+/=_.-]{8,}[\"']"
        ),
    ),
)
# Everything that is written by hand is scanned: instructions and documents,
# configuration, the workflow, the tools, the application and its tests, and
# the build files.
SCAN_ROOTS = (
    "AGENTS.md",
    "PROGRESS.md",
    "README.md",
    ".env.example",
    ".gitleaks.toml",
    ".zcode",
    "docs",
    "tools",
    ".github",
    "deploy",
    "travelbook",
    "tests",
    "manage.py",
    "Dockerfile",
    "Makefile",
)
SCAN_ROOT_FILES = ("*.yml", "*.yaml", "*.toml", "*.ini", "*.cfg")
# Text files that have no suffix.
TEXT_NAMES = {".env.example", "Dockerfile", "Makefile"}
# Rules that apply only outside, or only inside, application and test source.
SOURCE_SKIP = frozenset({"named credential assigned a value"})
SOURCE_ONLY = frozenset({"credential name assigned a quoted value"})


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def parse_frontmatter(block: str) -> dict:
    """Parse the simple ``key: value`` plus dash-list frontmatter used by ZCode."""
    data: dict[str, object] = {}
    current_list: list[str] | None = None
    for raw in block.split("\n"):
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.lstrip().startswith("- "):
            if current_list is None:
                raise ValueError(f"list item outside a list: {line!r}")
            current_list.append(unquote(line.strip()[2:]))
            continue
        key, separator, value = line.partition(":")
        key = key.strip()
        if not separator or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", key):
            raise ValueError(f"unexpected frontmatter line: {line!r}")
        value = value.strip()
        if value == "":
            current_list = []
            data[key] = current_list
        else:
            current_list = None
            data[key] = unquote(value)
    return data


def load_definition(path: Path) -> tuple[dict, str]:
    text = read_text(path)
    if not text.startswith("---\n"):
        raise ValueError("missing frontmatter")
    head, separator, body = text[4:].partition("\n---\n")
    if not separator:
        raise ValueError("unterminated frontmatter")
    return parse_frontmatter(head), body


def valid_definition(front: dict, body: str, name: str, name_rule: re.Pattern) -> bool:
    description = front.get("description")
    return (
        front.get("name") == name
        and name_rule.fullmatch(name) is not None
        and isinstance(description, str)
        and bool(description.strip())
        and len(description) <= MAX_DESCRIPTION
        and body.strip() != ""
    )


def money(value: object, label: str) -> Decimal:
    if not isinstance(value, str) or not MONEY.fullmatch(value):
        raise ValueError(f"{label}: expected a non-negative decimal string, got {value!r}")
    return Decimal(value)


def check_skills(root: Path, problems: list[str]) -> int:
    base = root / ".zcode" / "skills"
    entries = sorted(base.iterdir()) if base.is_dir() else []
    names = sorted(
        entry.name for entry in entries if entry.is_dir() and (entry / "SKILL.md").is_file()
    )
    for entry in entries:
        if entry.name not in names:
            problems.append(
                f"skills: unexpected entry {entry.name!r} (only <skill-name>/SKILL.md is allowed)"
            )
    if set(names) != EXPECTED_SKILLS:
        problems.append(
            f"skills: expected exactly {sorted(EXPECTED_SKILLS)}, found {names}; "
            "a deliberate change updates EXPECTED_SKILLS and docs/handoff-baseline.sha256 together"
        )
    checked = 0
    for name in names:
        path = base / name / "SKILL.md"
        try:
            front, body = load_definition(path)
            if not valid_definition(front, body, name, SKILL_NAME):
                problems.append(
                    f"skill {name}: name must equal the folder name, description must be 1..{MAX_DESCRIPTION} chars, body must not be empty"
                )
        except (OSError, ValueError) as error:
            problems.append(f"skill {name}: {error}")
        checked += 1
    return checked


def check_agents(root: Path, problems: list[str]) -> int:
    base = root / ".zcode" / "agents"
    files = sorted(path for path in base.glob("*.md")) if base.is_dir() else []
    names = sorted(path.stem for path in files)
    if set(names) != EXPECTED_AGENTS:
        problems.append(
            f"agents: expected exactly {sorted(EXPECTED_AGENTS)}, found {names}; "
            "a deliberate change updates EXPECTED_AGENTS and docs/handoff-baseline.sha256 together"
        )
    checked = 0
    for path in files:
        name = path.stem
        try:
            front, body = load_definition(path)
            if not valid_definition(front, body, name, AGENT_NAME):
                problems.append(
                    f"agent {name}: name/description/body do not follow the subagent file rules"
                )
        except (OSError, ValueError) as error:
            problems.append(f"agent {name}: {error}")
            continue
        if front.get("injectAgentsMd") != "true":
            problems.append(f"agent {name}: injectAgentsMd must be true")
        tools = front.get("tools")
        if name in READ_ONLY_AGENTS and (
            not isinstance(tools, list) or set(tools) != READ_ONLY_TOOLS
        ):
            problems.append(
                f"agent {name}: must be read-only with tools {sorted(READ_ONLY_TOOLS)}, got {tools!r}"
            )
        checked += 1
    return checked


def check_documents(root: Path, problems: list[str]) -> None:
    for relative in REQUIRED_DOCS:
        path = root / relative
        if not path.is_file() or not path.read_text(encoding="utf-8").strip():
            problems.append(f"document missing or empty: {relative}")
    progress = root / "PROGRESS.md"
    if progress.is_file():
        missing = [label for label in PROGRESS_LABELS if label not in read_text(progress)]
        if missing:
            problems.append(f"PROGRESS.md lost required sections: {missing}")


def load_json(path: Path, label: str, problems: list[str]):
    try:
        return json.loads(read_text(path))
    except (OSError, ValueError) as error:
        problems.append(f"{label}: cannot read: {error}")
        return None


def check_ledger(ledger: dict, problems: list[str]) -> None:
    try:
        authorization = ledger["authorization"]
        authorized = money(authorization["authorized_total_usd"], "authorized_total_usd")
        recorded_caps = {
            key: money(value, f"stage_caps_usd.{key}")
            for key, value in ledger["stage_caps_usd"].items()
        }
        if recorded_caps != STAGE_CAPS or authorized != AUTHORIZED_TOTAL:
            problems.append(
                f"budget ledger: caps differ from the owner authorization ({AUTHORIZED_TOTAL}; "
                f"{ {key: str(value) for key, value in STAGE_CAPS.items()} }); only the owner may change them"
            )
        if (
            authorization.get("auto_top_up") is not False
            or authorization.get("live_authorized_by_default") is not False
        ):
            problems.append(
                "budget ledger: auto_top_up and live_authorized_by_default must be false"
            )
        stage_sums = {state: Decimal(0) for state in MONEY_STATES}
        for stage, cap in STAGE_CAPS.items():
            record = ledger["stages"][stage]
            if money(record["cap_usd"], f"{stage}.cap_usd") != cap:
                problems.append(f"budget ledger: {stage} cap differs from stage_caps_usd")
            spent = Decimal(0)
            for state in MONEY_STATES:
                amount = money(record[f"{state}_usd"], f"{stage}.{state}_usd")
                stage_sums[state] += amount
                spent += amount
            if spent > cap:
                problems.append(f"budget ledger: {stage} spent {spent} exceeds its cap {cap}")
        total_spent = Decimal(0)
        for state in MONEY_STATES:
            total = money(ledger["totals"][f"{state}_usd"], f"totals.{state}_usd")
            total_spent += total
            if total != stage_sums[state]:
                problems.append(
                    f"budget ledger: totals.{state}_usd {total} != sum over stages {stage_sums[state]}"
                )
        if money(ledger["totals"]["spent_usd"], "totals.spent_usd") != total_spent:
            problems.append("budget ledger: totals.spent_usd is not the sum of its states")
        remaining = money(ledger["totals"]["remaining_usd"], "totals.remaining_usd")
        if remaining != authorized - total_spent or remaining < 0:
            problems.append(
                "budget ledger: remaining_usd must equal authorized minus spent and never be negative"
            )
    except (KeyError, TypeError, ValueError, InvalidOperation, AttributeError) as error:
        problems.append(f"budget ledger: malformed: {error!r}")


def check_ledger_entries(ledger: dict, problems: list[str]) -> None:
    """Stage counters must equal the sum of their entries, in both directions."""
    try:
        entries = ledger["entries"]
        if not isinstance(entries, list):
            raise TypeError("entries must be a list")
    except (KeyError, TypeError) as error:
        problems.append(f"budget ledger: malformed entries: {error!r}")
        return
    seen: set[str] = set()
    per_stage: dict[tuple[str, str], Decimal] = {}
    for entry in entries:
        try:
            missing = [key for key in ENTRY_REQUIRED if key not in entry]
            if missing:
                problems.append(f"budget ledger entry {entry!r}: missing {missing}")
                continue
            if entry["id"] in seen:
                problems.append(f"budget ledger: duplicate entry id {entry['id']!r}")
            seen.add(entry["id"])
            if entry["stage"] not in STAGE_CAPS or entry["state"] not in ENTRY_STATES:
                problems.append(f"budget ledger entry {entry['id']}: unknown stage or state")
                continue
            key = (entry["stage"], ENTRY_STATES[entry["state"]])
            per_stage[key] = per_stage.get(key, Decimal(0)) + money(
                entry["amount_usd"], f"entry {entry['id']} amount_usd"
            )
        except (TypeError, ValueError) as error:
            problems.append(f"budget ledger entry {entry!r}: {error!r}")
    stages = ledger.get("stages")
    if not isinstance(stages, dict):
        return
    for (stage, state), amount in per_stage.items():
        try:
            recorded = money(stages.get(stage, {}).get(f"{state}_usd", "0"), f"{stage}.{state}_usd")
        except ValueError as error:
            problems.append(f"budget ledger: {error}")
            continue
        if recorded != amount:
            problems.append(
                f"budget ledger: {stage}.{state}_usd is {recorded} but its entries sum to {amount}"
            )
    for stage in STAGE_CAPS:
        for state in MONEY_STATES:
            if (stage, state) in per_stage:
                continue
            try:
                recorded = money(
                    stages.get(stage, {}).get(f"{state}_usd", "0"), f"{stage}.{state}_usd"
                )
            except ValueError as error:
                problems.append(f"budget ledger: {error}")
                continue
            if recorded != 0:
                problems.append(
                    f"budget ledger: {stage}.{state}_usd is {recorded} without a matching entry"
                )


def parse_baseline(text: str, problems: list[str]) -> dict[str, dict[str, str]]:
    """Parse the sha256sum-format manifest into ``{section: {path: digest}}``."""
    sections: dict[str, dict[str, str]] = {}
    current: str | None = None
    for number, raw in enumerate(text.split("\n"), start=1):
        line = raw.rstrip()
        if not line:
            continue
        if line.startswith("#"):
            section = BASELINE_SECTION.match(line)
            if section:
                current = section.group(1)
                sections.setdefault(current, {})
            continue
        match = BASELINE_LINE.match(line)
        if not match:
            problems.append(f"handoff baseline: malformed line {number}")
            continue
        if current is None:
            problems.append(f"handoff baseline: digest before any section header (line {number})")
            continue
        sections[current][match.group(2)] = match.group(1)
    for name, pattern in BASELINE_META.items():
        if not any(pattern.match(raw.rstrip()) for raw in text.split("\n")):
            problems.append(f"handoff baseline: missing a well-formed {name} header")
    return sections


def check_baseline(root: Path, problems: list[str]) -> int:
    path = root / BASELINE_FILE
    try:
        sections = parse_baseline(read_text(path), problems)
    except (OSError, ValueError) as error:
        problems.append(f"handoff baseline: cannot read: {error}")
        return 0
    for name, expected in BASELINE_SECTIONS.items():
        count = len(sections.get(name, {}))
        if count == 0 or (expected is not None and count != expected):
            problems.append(
                f"handoff baseline: section {name} must list {expected if expected is not None else 'at least one'} file(s), found {count}"
            )
    kit = sections.get("agent_kit", {})
    if set(kit) != EXPECTED_KIT_PATHS:
        problems.append(
            f"handoff baseline: agent_kit must list exactly the {len(EXPECTED_KIT_PATHS)} kit files"
        )
    verified = 0
    for relative, recorded in sorted(kit.items()):
        file = root / relative
        actual = hashlib.sha256(file.read_bytes()).hexdigest() if file.is_file() else None
        if actual != recorded:
            problems.append(
                f"agent kit file {relative} differs from the handoff baseline; "
                "edit it deliberately and update docs/handoff-baseline.sha256 in the same change"
            )
        else:
            verified += 1
    return verified


def scan_for_secrets(root: Path, problems: list[str]) -> int:
    files: set[Path] = set()
    for name in SCAN_ROOTS:
        path = root / name
        if path.is_file():
            files.add(path)
        elif path.is_dir():
            files.update(item for item in path.rglob("*") if item.is_file())
    for pattern in SCAN_ROOT_FILES:
        files.update(path for path in root.glob(pattern) if path.is_file())
    scanned = 0
    for path in sorted(files):
        if path == THIS_FILE or (path.suffix not in TEXT_SUFFIXES and path.name not in TEXT_NAMES):
            continue
        scanned += 1
        in_source = path.is_relative_to(root / "travelbook") or path.is_relative_to(root / "tests")
        text = read_text(path)
        for label, secret_pattern in SECRET_PATTERNS:
            # In source code a name that merely looks like a credential is
            # normal: tests carry stand-ins and messages name the variable.
            # There only a quoted value counts as a value. A real key of any
            # kind is also caught by the entropy-based scan (Gitleaks) that
            # runs before every push and in CI.
            if in_source and label in SOURCE_SKIP:
                continue
            if not in_source and label in SOURCE_ONLY:
                continue
            if secret_pattern.search(text):
                problems.append(f"hygiene: {label} in {path.relative_to(root).as_posix()}")
    return scanned


def main(repo_root: str) -> int:
    root = Path(repo_root).resolve()
    problems: list[str] = []
    skills = check_skills(root, problems)
    agents = check_agents(root, problems)
    check_documents(root, problems)
    ledger = load_json(root / "docs" / "budget-ledger.json", "budget ledger", problems)
    if ledger is not None:
        check_ledger(ledger, problems)
        check_ledger_entries(ledger, problems)
    kit_verified = check_baseline(root, problems)
    scanned = scan_for_secrets(root, problems)
    for problem in problems:
        print(f"FAIL: {problem}")
    if problems:
        print(f"engineering kit: FAIL ({len(problems)} problem(s))")
        return 1
    print(
        f"engineering kit: PASS — {skills} skills, {agents} agents, {kit_verified} kit files match the handoff baseline, "
        f"{len(REQUIRED_DOCS)} documents, budget ledger within {AUTHORIZED_TOTAL} USD, baseline manifest, "
        f"{scanned} files hygiene-scanned"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))

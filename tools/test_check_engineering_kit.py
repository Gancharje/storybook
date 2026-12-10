"""Tests for tools/check_engineering_kit.py. Stdlib only.

Run: ``python -I tools/test_check_engineering_kit.py``

Each test builds a throw-away copy of the repository's engineering kit and
changes exactly one thing, so every rule of the checker is shown to reject a
real violation and to accept a legitimate file.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "check_engineering_kit", REPO_ROOT / "tools" / "check_engineering_kit.py"
)
kit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(kit)

# Files a valid fixture tree needs. Built by concatenation where a literal
# would itself look like a credential to the repository scan.
KIT_FILES = [
    "AGENTS.md",
    "PROGRESS.md",
    "README.md",
    "docs/decisions.md",
    "docs/architecture-review.md",
    "docs/inventory.md",
    "docs/budget-ledger.json",
    "docs/handoff-baseline.sha256",
    ".zcode",
]


def run(root: Path) -> tuple[int, str]:
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = kit.main(str(root))
    return code, output.getvalue()


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def dump_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def entry(entry_id: str, stage: str, state: str, amount: str) -> dict:
    return {
        "id": entry_id,
        "date": "2026-12-06",
        "stage": stage,
        "state": state,
        "amount_usd": amount,
        "purpose": "fixture",
        "model": "fixture:model",
    }


def ledger_with(entries: list[dict]) -> dict:
    """A consistent ledger for the given entries: counters and totals derived from them."""
    ledger = load_json(REPO_ROOT / "docs" / "budget-ledger.json")
    ledger["entries"] = entries
    for stage, record in ledger["stages"].items():
        for state in kit.MONEY_STATES:
            record[f"{state}_usd"] = str(
                sum(
                    (
                        Decimal(item["amount_usd"])
                        for item in entries
                        if item["stage"] == stage and kit.ENTRY_STATES[item["state"]] == state
                    ),
                    Decimal(0),
                )
            )
    spent = Decimal(0)
    for state in kit.MONEY_STATES:
        total = sum(
            (Decimal(record[f"{state}_usd"]) for record in ledger["stages"].values()), Decimal(0)
        )
        ledger["totals"][f"{state}_usd"] = str(total)
        spent += total
    ledger["totals"]["spent_usd"] = str(spent)
    ledger["totals"]["remaining_usd"] = str(Decimal(kit.AUTHORIZED_TOTAL) - spent)
    return ledger


class KitCheckTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "repo"
        self.root.mkdir()
        for relative in KIT_FILES:
            source, target = REPO_ROOT / relative, self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir():
                shutil.copytree(source, target)
            else:
                shutil.copy2(source, target)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, relative: str, text: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def replace_text(self, relative: str, old: str, new: str) -> None:
        path = self.root / relative
        path.write_text(path.read_text(encoding="utf-8").replace(old, new, 1), encoding="utf-8")

    # --- the real repository and an untouched copy -------------------------

    def test_repository_itself_passes(self) -> None:
        code, output = run(REPO_ROOT)
        self.assertEqual(code, 0, output)

    def test_untouched_copy_passes(self) -> None:
        code, output = run(self.root)
        self.assertEqual(code, 0, output)
        self.assertIn("engineering kit: PASS", output)

    # --- budget ledger ------------------------------------------------------

    def test_counter_without_entry_fails(self) -> None:
        # Built from an EMPTY ledger: the repository's own ledger carries real
        # entries from PR-07's live gate on, and with entries present the
        # checker names their sum instead of a missing entry.
        ledger = ledger_with([])
        ledger["stages"]["PR-07"]["settled_actual_usd"] = "0.01"
        ledger["totals"]["settled_actual_usd"] = "0.01"
        ledger["totals"]["spent_usd"] = "0.01"
        ledger["totals"]["remaining_usd"] = "4.99"
        dump_json(self.root / "docs" / "budget-ledger.json", ledger)
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("without a matching entry", output)

    def test_entry_without_counter_fails(self) -> None:
        ledger = ledger_with([])
        ledger["entries"] = [entry("L-0001", "PR-07", "reserved", "0.10")]
        dump_json(self.root / "docs" / "budget-ledger.json", ledger)
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("entries sum to 0.10", output)

    def test_consistent_entries_pass(self) -> None:
        entries = [
            entry("L-0001", "PR-07", "settled", "0.0125"),
            entry("L-0002", "PR-07", "unknown", "0.000306102"),
            entry("L-0003", "documented_fix_reserve", "estimated", "0.02"),
        ]
        dump_json(self.root / "docs" / "budget-ledger.json", ledger_with(entries))
        code, output = run(self.root)
        self.assertEqual(code, 0, output)

    def test_high_precision_amounts_are_accepted(self) -> None:
        ledger = ledger_with([entry("L-0001", "PR-07", "settled", "0.000306102")])
        self.assertEqual(ledger["totals"]["remaining_usd"], "4.999693898")
        dump_json(self.root / "docs" / "budget-ledger.json", ledger)
        code, output = run(self.root)
        self.assertEqual(code, 0, output)

    def test_stage_over_cap_fails(self) -> None:
        dump_json(
            self.root / "docs" / "budget-ledger.json",
            ledger_with([entry("L-0001", "PR-07", "settled", "0.30")]),
        )
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("exceeds its cap", output)

    def test_total_over_authorization_fails(self) -> None:
        entries = [
            entry(f"L-{index}", stage, "settled", str(kit.STAGE_CAPS[stage]))
            for index, stage in enumerate(kit.STAGE_CAPS)
        ]
        entries.append(
            entry("L-99", "PR-33", "settled", "0.01")
        )  # pushes PR-33 over its cap and the total over 5.00
        dump_json(self.root / "docs" / "budget-ledger.json", ledger_with(entries))
        code, _ = run(self.root)
        self.assertEqual(code, 1)

    def test_caps_are_compared_as_numbers(self) -> None:
        ledger = load_json(self.root / "docs" / "budget-ledger.json")
        ledger["stage_caps_usd"]["PR-07"] = "0.250"
        ledger["stages"]["PR-07"]["cap_usd"] = "0.2500"
        dump_json(self.root / "docs" / "budget-ledger.json", ledger)
        code, output = run(self.root)
        self.assertEqual(code, 0, output)

    def test_changed_authorization_fails(self) -> None:
        ledger = load_json(self.root / "docs" / "budget-ledger.json")
        ledger["stage_caps_usd"]["PR-07"] = "0.30"
        dump_json(self.root / "docs" / "budget-ledger.json", ledger)
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("only the owner may change them", output)

    def test_live_authorized_by_default_fails(self) -> None:
        ledger = load_json(self.root / "docs" / "budget-ledger.json")
        ledger["authorization"]["live_authorized_by_default"] = True
        dump_json(self.root / "docs" / "budget-ledger.json", ledger)
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("must be false", output)

    def test_negative_amount_fails(self) -> None:
        dump_json(
            self.root / "docs" / "budget-ledger.json",
            ledger_with([entry("L-0001", "PR-07", "settled", "-0.01")]),
        )
        code, _ = run(self.root)
        self.assertEqual(code, 1)

    # --- agent kit ----------------------------------------------------------

    def test_modified_kit_file_fails(self) -> None:
        self.replace_text("AGENTS.md", "# TravelBook", "# TravelBook (edited)")
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("differs from the handoff baseline", output)

    def test_stray_skill_entry_fails(self) -> None:
        self.write(".zcode/skills/notes.txt", "scratch\n")
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("unexpected entry 'notes.txt'", output)

    def test_missing_baseline_kit_entry_fails(self) -> None:
        baseline = self.root / "docs" / "handoff-baseline.sha256"
        kept = [
            line
            for line in baseline.read_text(encoding="utf-8").splitlines(keepends=True)
            if not line.endswith("  AGENTS.md\n")
        ]
        baseline.write_text("".join(kept), encoding="utf-8")
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("agent_kit must list exactly", output)

    def test_baseline_malformed_line_fails(self) -> None:
        baseline = self.root / "docs" / "handoff-baseline.sha256"
        baseline.write_text(
            "not-a-digest  AGENTS.md\n" + baseline.read_text(encoding="utf-8"), encoding="utf-8"
        )
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("malformed line 1", output)

    def test_baseline_digest_before_section_fails(self) -> None:
        baseline = self.root / "docs" / "handoff-baseline.sha256"
        digest = "0" * 64
        baseline.write_text(
            f"{digest}  AGENTS.md\n" + baseline.read_text(encoding="utf-8"), encoding="utf-8"
        )
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("digest before any section header (line 1)", output)

    def test_baseline_missing_archive_header_fails(self) -> None:
        baseline = self.root / "docs" / "handoff-baseline.sha256"
        kept = [
            line
            for line in baseline.read_text(encoding="utf-8").splitlines(keepends=True)
            if not line.startswith("# archive_sha256:")
        ]
        baseline.write_text("".join(kept), encoding="utf-8")
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("missing a well-formed archive_sha256 header", output)

    def test_read_only_allowlist_is_enforced_independently_of_hashes(self) -> None:
        import hashlib

        path = self.root / ".zcode" / "agents" / "code-reviewer.md"
        path.write_text(
            path.read_text(encoding="utf-8").replace("  - Glob", "  - Glob\n  - Bash"),
            encoding="utf-8",
        )
        new_digest = hashlib.sha256(path.read_bytes()).hexdigest()
        baseline = self.root / "docs" / "handoff-baseline.sha256"
        updated = re.sub(
            r"^[0-9a-f]{64}(  \.zcode/agents/code-reviewer\.md)$",
            rf"{new_digest}\1",
            baseline.read_text(encoding="utf-8"),
            flags=re.MULTILINE,
        )
        self.assertNotEqual(updated, baseline.read_text(encoding="utf-8"))
        baseline.write_text(updated, encoding="utf-8")
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("must be read-only", output)

    def test_skill_with_wrong_name_fails(self) -> None:
        path = self.root / ".zcode" / "skills" / "visual-lego" / "SKILL.md"
        path.write_text(
            path.read_text(encoding="utf-8").replace("name: visual-lego", "name: other-name"),
            encoding="utf-8",
        )
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("skill visual-lego:", output)

    def test_skill_frontmatter_without_closing_fence_fails(self) -> None:
        path = self.root / ".zcode" / "skills" / "visual-lego" / "SKILL.md"
        path.write_text(
            '---\nname: visual-lego\ndescription: "x"\n# no closing fence\n', encoding="utf-8"
        )
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("unterminated frontmatter", output)

    # --- documents ----------------------------------------------------------

    def test_missing_progress_label_fails(self) -> None:
        self.replace_text("PROGRESS.md", "Next precise action", "What comes next")
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("PROGRESS.md lost required sections: ['Next precise action']", output)

    def test_missing_document_fails(self) -> None:
        (self.root / "docs" / "architecture-review.md").unlink()
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("document missing or empty: docs/architecture-review.md", output)

    # --- hygiene scan -------------------------------------------------------

    def test_blank_env_example_passes(self) -> None:
        self.write(".env.example", "RUNWARE_API_KEY=\nDJANGO_SECRET_KEY=\nLLM_MODE=offline\n")
        code, output = run(self.root)
        self.assertEqual(code, 0, output)

    def test_mention_without_value_passes(self) -> None:
        self.write("docs/notes.md", "The key `RUNWARE_API_KEY` is read from the environment.\n")
        code, output = run(self.root)
        self.assertEqual(code, 0, output)

    def test_private_key_block_fails(self) -> None:
        self.write("docs/notes.md", "-----BEGIN " + "PRIVATE KEY-----\n" + "A" * 48 + "\nend\n")
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("private key material in docs/notes.md", output)

    def test_named_credential_with_value_fails(self) -> None:
        self.write(".env.example", "RUNWARE" + "_API_KEY=" + "k" * 24 + "\n")
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("named credential assigned a value in .env.example", output)

    def test_django_secret_with_value_fails(self) -> None:
        self.write("deploy/production.env.example", "DJANGO" + "_SECRET_KEY=" + "s" * 40 + "\n")
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("named credential assigned a value in deploy/production.env.example", output)

    def test_lowercase_and_quoted_values_fail(self) -> None:
        self.write("docs/notes.md", "access" + "_token=" + "t" * 24 + "\n")
        self.write("tools/notes.py", 'CFG = {"' + "password" + '": "' + "S" * 24 + '"}\n')
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("credential-shaped assignment in docs/notes.md", output)
        self.assertIn("credential-shaped assignment in tools/notes.py", output)

    def test_workflow_and_yaml_are_scanned(self) -> None:
        self.write(".github/workflows/x.yml", "env:\n  AUTH" + "_TOKEN: " + "a" * 20 + "\n")
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn(".github/workflows/x.yml", output)

    def test_application_and_tests_are_scanned(self) -> None:
        self.write("travelbook/x.py", "API" + "_KEY = '" + "b" * 20 + "'\n")
        self.write("tests/test_x.py", "API" + "_KEY = '" + "b" * 20 + "'\n")
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("credential-shaped assignment in travelbook/x.py", output)
        self.assertIn("credential-shaped assignment in tests/test_x.py", output)

    def test_a_credential_name_with_a_quoted_value_fails_in_source(self) -> None:
        # In source a message names the variable as often as a value does:
        # there only a quoted string of eight or more characters is a value.
        self.write("travelbook/x.py", "DJANGO" + "_SECRET_KEY = '" + "k" * 8 + "'\n")
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("credential name assigned a quoted value in travelbook/x.py", output)

    def test_messages_and_short_stand_ins_pass_in_source(self) -> None:
        # The message is split here so that this file, where the looser rule
        # applies, does not itself read as a credential followed by a value.
        self.write(
            "travelbook/y.py",
            "MESSAGE = 'DJANGO" + "_SECRET" + "_KEY: required (set the environment variable)'\n"
            "PLACEHOLDER = {'RUNWARE" + "_API" + "_KEY': 'x'}\n"
            "value = other" + "_password(12)\n",
        )
        self.write("tests/test_x.py", "os.environ['POSTGRES" + "_PASSWORD'] = os.environ[NAME]\n")
        code, output = run(self.root)
        self.assertEqual(code, 0, output)

    def test_eight_characters_are_enough_outside_source(self) -> None:
        self.write("docs/notes.md", "RUNWARE" + "_API_KEY=" + "k" * 8 + "\n")
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("named credential assigned a value in docs/notes.md", output)

    def test_build_files_are_scanned(self) -> None:
        self.write("Dockerfile", "ENV AUTH" + "_TOKEN=" + "c" * 20 + "\n")
        self.write("Makefile", "export API" + "_KEY = " + "d" * 20 + "\n")
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("credential-shaped assignment in Dockerfile", output)
        self.assertIn("credential-shaped assignment in Makefile", output)


class StagePr09TestCase(unittest.TestCase):
    """The stage of the live gate of L2 (PR-09), a block of its own at the
    end of the file: lane B8 works on this file's earlier parts at the same
    time, and the final rebase must meet only this."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "repo"
        self.root.mkdir()
        for relative in KIT_FILES:
            source, target = REPO_ROOT / relative, self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir():
                shutil.copytree(source, target)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_the_pr_09_stage_is_owner_authorized(self) -> None:
        """The stage the Lead created on 2026-12-10 for the live gate of L2,
        inside the authorized total of 5.00 USD the owner confirmed."""
        self.assertEqual(kit.STAGE_CAPS["PR-09"], Decimal("0.10"))
        self.assertEqual(kit.AUTHORIZED_TOTAL, Decimal("5.00"))

    def test_a_ledger_without_the_pr_09_stage_is_refused(self) -> None:
        """The ledger's stage caps are the table's own: a stage of the table
        that the ledger does not carry is refused, as any other difference."""
        ledger = ledger_with([])
        del ledger["stage_caps_usd"]["PR-09"]
        del ledger["stages"]["PR-09"]
        dump_json(self.root / "docs" / "budget-ledger.json", ledger)
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("caps differ from the owner authorization", output)


if __name__ == "__main__":
    sys.exit(unittest.main(verbosity=2))

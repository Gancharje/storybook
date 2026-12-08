"""The production deployment configuration, checked without Docker.

Docker is not on every development machine (ADR-0013): the stack itself is
exercised by the ``production-smoke`` job of CI. Here is everything that can be
read on any machine:

* every YAML file parses, and the Compose file of the server has what the
  deployment needs; rendered with the values of the environment template, it
  is accepted by the deployment checklist of Django;
* every image is named by a digest;
* the environment template names every variable the application reads, and no
  value in it is a secret;
* every script under deploy/ parses, keeps LF and is executable, and refuses a
  mutable image before it touches anything;
* no tracked file holds anything secret-shaped;
* the workflow releases by hand, from main, in a protected environment;
* an archive of a backup goes round: encrypted, opened, and refused when it was
  changed or opened with another passphrase.

PyYAML is a development dependency (it comes with Bandit in the lock) and is
used to parse and for nothing else.
"""

import hashlib
import importlib.util
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

from tools import check_engineering_kit

ROOT = Path(__file__).resolve().parents[1]
PRODUCTION = "compose.production.yaml"
TEMPLATE = ".env.production.example"
CADDYFILE = "Caddyfile"
RELEASE = ".github/workflows/release.yml"
CI = ".github/workflows/ci.yml"
LONG_RUNNING = {"web", "worker", "postgres", "redis", "caddy"}
APPLICATION = {"web", "worker", "migrate"}
# A repository with a tag and the digest of its manifest, as the files name images.
DIGEST_REFERENCE = re.compile(
    r"[a-z0-9][a-z0-9._/-]*:[A-Za-z0-9_][A-Za-z0-9._-]*@sha256:[0-9a-f]{64}"
)
VARIABLE = re.compile(r"\$\{([A-Z][A-Z0-9_]*)(?::([-?])([^}]*))?\}")
CADDY_VARIABLE = re.compile(r"\{\$([A-Z][A-Z0-9_]*)")
SETTINGS_VARIABLE = re.compile(
    r'(?:env\.(?:str|int|bool|list|db|float)\(|_(?:raw|path|money|optional_int)\()\s*"([A-Z][A-Z0-9_]+)"'
)
# The release workflow names the image on its command line, never in a file.
NOT_IN_THE_TEMPLATE = {"TRAVELBOOK_IMAGE"}
# Keys in the format of known providers, whatever the name next to them says.
TOKEN_FORMATS = (
    r"\bsk-[A-Za-z0-9]{20,}",
    r"\bgh[pousr]_[A-Za-z0-9]{30,}",
    r"\bgithub_pat_[A-Za-z0-9_]{20,}",
    r"\bAKIA[0-9A-Z]{16}\b",
    r"\bAIza[0-9A-Za-z_-]{35}\b",
    r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}",
)
# What is read as text: the types the engineering kit reads, in every
# directory, and the files of the deployment that have no such suffix.
TEXT_SUFFIXES = set(check_engineering_kit.TEXT_SUFFIXES) | {".service", ".timer"}
TEXT_NAMES = set(check_engineering_kit.TEXT_NAMES) | {CADDYFILE, TEMPLATE}


def text_of(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def git(*arguments: str) -> str:
    result = subprocess.run(
        ["git", *arguments], cwd=ROOT, capture_output=True, text=True, encoding="utf-8"
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def bash() -> str:
    found = shutil.which("bash")
    if found:
        return found
    pytest.skip("bash is not installed: the scripts of deploy/ are checked with it")


def run_bash(*arguments: str, environment=None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [bash(), *arguments],
        cwd=ROOT,
        env=environment or os.environ,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )


def stand_in_path(tmp_path: Path, programs: dict[str, str], environment: dict) -> dict[str, str]:
    """The environment with a directory first on ``PATH`` whose scripts stand
    in for programs this machine may not have (``flock``, ``rsync``, a
    ``docker`` that answers). Each stand-in is written to the temporary
    directory of the test and nowhere else."""
    bin_dir = tmp_path / "stand-ins"
    bin_dir.mkdir(exist_ok=True)
    for name, body in programs.items():
        path = bin_dir / name
        path.write_text(
            "#!/usr/bin/env bash\nset -eu\n" + body.rstrip() + "\n",
            encoding="utf-8",
            newline="\n",
        )
        os.chmod(path, 0o755)
    return {**environment, "PATH": f"{bin_dir}{os.pathsep}{environment.get('PATH', '')}"}


def _construct_mapping_without_duplicates(loader, node, deep=False):
    seen = set()
    for key_node, _value_node in node.value:
        if key_node.tag == "tag:yaml.org,2002:merge":
            continue
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise yaml.constructor.ConstructorError(
                None, None, f"the key {key!r} is written twice", key_node.start_mark
            )
        seen.add(key)
    # A merge (``<<``) is resolved by the loader itself, after the check.
    if hasattr(loader, "flatten_mapping"):
        loader.flatten_mapping(node)
    return yaml.constructor.BaseConstructor.construct_mapping(loader, node, deep=deep)


class UniqueSafeLoader(yaml.SafeLoader):
    """The safe loader, with one refusal more: a key written twice in one mapping."""


class UniqueBaseLoader(yaml.BaseLoader):
    """Every value as written and ``on`` a string; the same refusal."""


for _loader in (UniqueSafeLoader, UniqueBaseLoader):
    _loader.add_constructor(
        yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping_without_duplicates
    )


def read_yaml(name: str):
    # The Base loader keeps ``on`` a string and every value as written.
    return yaml.load(text_of(name), Loader=UniqueBaseLoader)


# ---- Files of the repository --------------------------------------------------


def tracked_texts() -> list[tuple[str, str]]:
    """Every tracked file that is text, and every file ``git add`` would add.

    An ignored file is never read: an environment file with values stays out.
    """
    names = git("ls-files").split("\n") + git("ls-files", "--others", "--exclude-standard").split(
        "\n"
    )
    files = []
    for name in sorted(set(names)):
        path = ROOT / name
        if not name or not path.is_file():
            continue
        data = path.read_bytes()
        if b"\0" in data:
            continue
        try:
            files.append((name, data.decode("utf-8")))
        except UnicodeDecodeError:
            continue
    return files


def read_by_the_rules(name: str) -> bool:
    path = Path(name)
    return path.suffix in TEXT_SUFFIXES or path.name in TEXT_NAMES


# ---- YAML and the Compose file ------------------------------------------------


def test_every_yaml_file_parses():
    names = [name for name, _ in tracked_texts() if name.endswith((".yaml", ".yml"))]
    assert {PRODUCTION, "compose.yaml", CI, RELEASE} <= set(names)
    for name in names:
        assert isinstance(yaml.safe_load(text_of(name)), dict), name
    # In the YAML files of the deployment no key is written twice: a reader
    # that silently keeps the last of two equal keys would hide a second
    # definition.
    for name in (PRODUCTION, RELEASE, CI):
        assert isinstance(yaml.load(text_of(name), Loader=UniqueSafeLoader), dict), name
    # A reader that silently keeps the last of two equal keys would hide a
    # definition written twice.
    with pytest.raises(yaml.YAMLError):
        yaml.load(
            "networks:\n  data:\n    internal: true\n  data:\n    internal: true\n",
            Loader=UniqueSafeLoader,
        )


@pytest.fixture(scope="module")
def production():
    return yaml.load(text_of(PRODUCTION), Loader=UniqueSafeLoader)


def test_the_stack_publishes_nothing_but_the_proxy(production):
    services = production["services"]
    assert production["name"] == "travelbook"
    assert set(services) == LONG_RUNNING | {"migrate"}
    for name in LONG_RUNNING - {"caddy"}:
        assert "ports" not in services[name], name
    assert {binding.split(":")[0] for binding in services["caddy"]["ports"]} == {"80", "443"}


def test_the_data_keeps_volumes_and_a_network_without_a_route_out(production):
    services = production["services"]
    assert set(production["volumes"]) == {
        "pgdata",
        "redisdata",
        "private-media",
        "caddy_data",
        "caddy_config",
    }
    assert "pgdata:/var/lib/postgresql/data" in services["postgres"]["volumes"]
    assert "redisdata:/data" in services["redis"]["volumes"]
    command = services["redis"]["command"]
    assert command[command.index("--appendonly") + 1] == "yes"
    for name in ("web", "worker"):
        assert "private-media:/app/private-media" in services[name]["volumes"]
    assert production["networks"]["data"] == {"internal": True}
    for name in ("postgres", "redis"):
        assert services[name]["networks"] == ["data"]
    for name, service in services.items():
        for volume in service.get("volumes", []):
            # Only the configuration of the proxy comes out of the checkout.
            assert volume.startswith("./Caddyfile") or not volume.startswith("."), (
                name,
                volume,
            )


def test_health_decides_what_starts_and_what_is_restarted(production):
    services = production["services"]
    for name in LONG_RUNNING:
        assert services[name]["restart"] == "unless-stopped", name
        assert "healthcheck" in services[name], name
        assert services[name]["logging"]["options"] == {"max-size": "10m", "max-file": "5"}
    assert services["migrate"]["restart"] == "no"
    assert "readyz" in services["web"]["healthcheck"]["test"][-1]
    assert any("pong" in part for part in services["worker"]["healthcheck"]["test"])
    for name in ("web", "worker"):
        assert services[name]["depends_on"] == {
            "migrate": {"condition": "service_completed_successfully"},
            "postgres": {"condition": "service_healthy"},
            "redis": {"condition": "service_healthy"},
        }
    assert services["caddy"]["depends_on"] == {"web": {"condition": "service_healthy"}}
    assert services["migrate"]["depends_on"] == {"postgres": {"condition": "service_healthy"}}
    assert services["web"]["stop_grace_period"] == "45s"
    assert services["worker"]["stop_grace_period"] == "300s"


def memory_in_megabytes(value: str) -> int:
    match = re.fullmatch(r"(\d+)([MG])", value)
    assert match, value
    return int(match[1]) * (1 if match[2] == "M" else 1024)


def test_every_service_has_resource_limits(production):
    total = 0
    for name, service in production["services"].items():
        limits = service["deploy"]["resources"]["limits"]
        assert 0 < float(limits["cpus"]) <= 4, name
        megabytes = memory_in_megabytes(limits["memory"])
        assert megabytes > 0, name
        if name in LONG_RUNNING:
            total += megabytes
    # The host has 8 GB; what runs all the time leaves room for the system.
    assert total <= 6 * 1024, total


def test_the_application_is_unprivileged_on_one_image_named_by_digest(production):
    services = production["services"]
    environments = []
    for name in sorted(APPLICATION):
        service = services[name]
        assert "build" not in service, name
        assert service["image"].startswith("${TRAVELBOOK_IMAGE:?"), name
        assert service["cap_drop"] == ["ALL"], name
        assert "no-new-privileges:true" in service["security_opt"], name
        environments.append(service["environment"])
    assert environments[0] == environments[1] == environments[2]
    assert services["caddy"]["cap_drop"] == ["ALL"]
    assert services["caddy"]["cap_add"] == ["NET_BIND_SERVICE"]
    assert set(services["caddy"]["volumes"]) == {
        "./Caddyfile:/etc/caddy/Caddyfile:ro",
        "caddy_data:/data",
        "caddy_config:/config",
    }


def test_images_are_named_by_digest():
    record = json.loads(text_of("docs/image-pins.json"))
    recorded = {entry["reference"] for entry in record["images"].values()}
    caddy = []
    for name in ("compose.yaml", PRODUCTION):
        references = re.findall(r"^\s*(?:-\s*)?image:\s*(\S+)", text_of(name), re.MULTILINE)
        for reference in references:
            reference = reference.strip('"')
            if reference.startswith("${TRAVELBOOK_IMAGE"):
                continue
            assert DIGEST_REFERENCE.fullmatch(reference), (name, reference)
            if reference.startswith("caddy:"):
                caddy.append(reference)
            else:
                assert reference in recorded, (name, reference)
    assert len(caddy) == 1, caddy
    for reference in re.findall(r"^FROM\s+(\S+)", text_of("Dockerfile"), re.MULTILINE):
        assert DIGEST_REFERENCE.fullmatch(reference), reference


# ---- The environment template -------------------------------------------------


def template() -> tuple[dict[str, str], set[str]]:
    """The variables the template sets, and those it names as left out."""
    set_values, left_out = {}, set()
    for line in text_of(TEMPLATE).splitlines():
        match = re.match(r"(#)?\s*([A-Z][A-Z0-9_]*)=(.*)$", line)
        if match:
            if match[1]:
                left_out.add(match[2])
            else:
                set_values[match[2]] = match[3]
    return set_values, left_out


def test_the_template_names_every_variable_the_application_reads():
    set_values, left_out = template()
    read = set()
    for path in (ROOT / "travelbook" / "settings").glob("*.py"):
        read.update(SETTINGS_VARIABLE.findall(path.read_text(encoding="utf-8")))
    assert len(read) >= 50
    assert sorted(read - set_values.keys() - left_out) == []


def test_the_template_and_the_compose_file_name_the_same_variables():
    set_values, left_out = template()
    interpolated = {match[1] for match in VARIABLE.finditer(text_of(PRODUCTION))}
    unknown = sorted(interpolated - set_values.keys() - left_out - NOT_IN_THE_TEMPLATE)
    assert unknown == [], unknown
    assert sorted(set(set_values) - interpolated) == []


SECRET_NAME = re.compile(r"KEY|PASSWORD|TOKEN|SECRET")


def test_no_value_of_the_template_is_a_secret():
    set_values, _ = template()
    for name, value in set_values.items():
        if SECRET_NAME.search(name):
            assert value == "", name
    for name in ("DJANGO_DEBUG", "SIGNUP_MODE", "DEV_TOTAL_BUDGET_USD", "DEV_STAGE_BUDGETS_PATH"):
        assert name not in set_values, name


def test_paid_processing_is_off_until_the_owner_switches_it_on():
    set_values, _ = template()
    assert set_values["LLM_MODE"] == "offline"
    assert set_values["ART_PROVIDER"] == "local"
    assert set_values["PROJECT_BUDGET_USD"] == ""
    assert set_values["MAX_PHOTOS"] == "200"
    assert set_values["MAX_BOOK_PAGES"] == "80"
    assert int(set_values["CELERY_WORKER_CONCURRENCY"]) == 2


def interpolate(text: str, values: dict[str, str]) -> str:
    """What Docker Compose does with ``${...}``: required, default, plain."""

    def replace(match):
        name, form, default = match.groups()
        if form == "?":
            if not values.get(name):
                raise ValueError(f"{name} is required by the Compose file")
            return values[name]
        if form == "-":
            return values.get(name) or default
        return values[name]

    return VARIABLE.sub(replace, text)


def synthetic_values() -> dict[str, str]:
    """The template with the values a smoke test makes up for one run."""
    set_values, _ = template()
    name = "travelbook.localhost"
    return {
        **set_values,
        "TRAVELBOOK_DOMAIN": name,
        "ALLOWED_HOSTS": name,
        "CSRF_TRUSTED_ORIGINS": f"https://{name}",
        "DJANGO_SECRET_KEY": secrets.token_urlsafe(48),
        "POSTGRES_PASSWORD": secrets.token_urlsafe(24),
        "TRAVELBOOK_IMAGE": "registry.example/travelbook@sha256:" + "a" * 64,
    }


def test_the_rendered_stack_holds_the_site_and_the_secrets_of_the_environment():
    values = synthetic_values()
    services = yaml.load(interpolate(text_of(PRODUCTION), values), Loader=UniqueSafeLoader)[
        "services"
    ]
    assert services["web"]["image"] == values["TRAVELBOOK_IMAGE"]
    assert services["caddy"]["image"].startswith("caddy:")
    environment = services["web"]["environment"]
    assert environment["DJANGO_SETTINGS_MODULE"] == "travelbook.settings.production"
    assert environment["DJANGO_SECRET_KEY"] == values["DJANGO_SECRET_KEY"]
    assert environment["DATABASE_URL"].startswith("postgresql://travelbook:")
    assert values["POSTGRES_PASSWORD"] in environment["DATABASE_URL"]
    assert environment["ALLOWED_HOSTS"] == "travelbook.localhost,127.0.0.1"
    assert environment["MEDIA_ROOT_PRIVATE"] == "/app/private-media"
    assert environment["LLM_MODE"] == "offline"
    assert environment["RUNWARE_API_KEY"] == ""
    # Nothing else of the environment file reaches a container.
    for name in ("TRAVELBOOK_DOMAIN", "POSTGRES_PASSWORD", "DJANGO_DEBUG", "SIGNUP_MODE"):
        assert name not in environment, name
    assert set(services["caddy"]["environment"]) == {"TRAVELBOOK_DOMAIN"}


def as_received(environment: dict) -> dict[str, str]:
    """What a container receives: Compose writes every value as text."""
    received = {}
    for name, value in environment.items():
        received[name] = (
            "" if value is None else str(value).lower() if value is True else str(value)
        )
    return received


def test_the_rendered_production_environment_passes_the_deployment_check():
    """``manage.py check --deploy`` on what a container really receives.

    The secrets are made up for the run. A warning the checklist may still
    name is a deliberate choice of the template: W021, the preload list, is
    for the owner to submit.
    """
    stack = yaml.load(interpolate(text_of(PRODUCTION), synthetic_values()), Loader=UniqueSafeLoader)
    environment = as_received(stack["services"]["web"]["environment"])
    complete = {
        **os.environ,
        **environment,
        "DJANGO_SETTINGS_MODULE": "travelbook.settings.production",
    }
    result = subprocess.run(
        [sys.executable, "manage.py", "check", "--deploy"],
        cwd=ROOT,
        env=complete,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert set(re.findall(r"\b[A-Z]\d{3}\b", output)) <= {"W021"}, output


# ---- The scripts --------------------------------------------------------------


def shell_scripts() -> list[Path]:
    return sorted((ROOT / "deploy").glob("*.sh"))


def deployment_scripts() -> list[Path]:
    """The scripts of the deployment: everything but the entry point of the
    container, which the Dockerfile makes executable itself."""
    return [path for path in shell_scripts() if path.name != "entrypoint.sh"]


def test_every_shell_script_passes_bash_n_and_keeps_lf():
    scripts = shell_scripts()
    assert len(scripts) >= 7
    for path in scripts:
        assert b"\r" not in path.read_bytes(), path.name
        result = run_bash("-n", f"deploy/{path.name}")
        assert result.returncode == 0, (path.name, result.stderr)


def test_the_scripts_are_executable_in_git():
    if not (ROOT / ".git").exists():
        pytest.skip("not a checkout of the repository")
    modes = {}
    for line in git("ls-files", "--stage", "deploy/*.sh").splitlines():
        mode, name = line.split("\t")
        modes[name] = mode.split()[0]
    scripts = {f"deploy/{path.name}": "100755" for path in deployment_scripts()}
    assert {name: mode for name, mode in modes.items() if name != "deploy/entrypoint.sh"} == scripts


@pytest.mark.parametrize(
    ("script", "argument"),
    [
        ("deploy.sh", "travelbook:latest"),
        ("deploy.sh", "travelbook:latest@sha256:abc"),
        ("deploy.sh", "index.docker.io/travelbook/release"),
        ("rollback.sh", "v1.0.0"),
        ("rollback.sh", "sha256:tooshort"),
    ],
)
def test_a_mutable_or_malformed_image_is_refused_before_anything_is_touched(script, argument):
    result = run_bash(f"deploy/{script}", argument)
    assert result.returncode == 1, result.stderr
    assert "digest" in result.stderr


def test_an_image_by_digest_passes_the_check():
    accepted = run_bash(
        "-c",
        'source deploy/common.sh; check_image_reference "$1" && echo accepted',
        "x",
        "registry.example/a-b/travelbook@sha256:" + "b" * 64,
    )
    assert accepted.returncode == 0 and "accepted" in accepted.stdout, accepted.stderr


@pytest.mark.parametrize(
    ("script", "arguments", "code"),
    [
        ("deploy/deploy.sh", [], 2),
        ("deploy/deploy.sh", ["--bogus"], 2),
        ("deploy/rollback.sh", ["--bogus"], 2),
        ("deploy/backup.sh", ["--bogus"], 2),
        ("deploy/backup.sh", ["--finalize"], 2),
        ("deploy/restore.sh", ["x.tar.enc"], 2),
        ("deploy/manage.sh", [], 2),
    ],
)
def test_scripts_explain_themselves_instead_of_guessing(script, arguments, code):
    result = run_bash(script, *arguments)
    assert result.returncode == code, result.stderr
    assert "Usage" in result.stderr


def test_a_restore_needs_an_explicit_yes():
    without = run_bash("deploy/restore.sh", "x.tar.enc")
    assert without.returncode == 2
    assert "--yes" in without.stderr
    missing = run_bash("deploy/restore.sh", "no-such-archive.tar.enc", "--yes")
    assert missing.returncode == 1
    assert "no archive" in missing.stderr


def test_the_migration_check_names_what_an_image_does_not_know():
    environment = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "travelbook.settings.test",
        "BACKUP_MIGRATIONS": "accounts.0001_initial\nzzz.9999_never_made\n",
    }
    result = subprocess.run(
        [sys.executable, "-c", text_of("deploy/known_migrations.py")],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["zzz.9999_never_made"]


def test_the_helper_of_the_smoke_job_runs_against_the_application(db, capsys, monkeypatch):
    """seed, mutate and state, with the signatures, the password rule and the
    private storage of the application itself (CI runs the same code in the
    container). The digest changes when a trip and its file do, and asking
    again gives the same one."""
    spec = importlib.util.spec_from_file_location("smoke_state", ROOT / "deploy/smoke_state.py")
    smoke = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(smoke)

    def run(command: str) -> str:
        """The output of one command; seed and mutate print nothing."""
        monkeypatch.setattr(sys, "argv", ["-c", command])
        capsys.readouterr()
        assert smoke.main() == 0
        return capsys.readouterr().out

    def digest() -> str:
        out = run("state").splitlines()
        assert out[-1].startswith("STATE "), out
        return out[-1]

    assert run("seed") == ""
    seeded = digest()
    assert run("mutate") == ""
    changed = digest()
    assert changed != seeded
    assert digest() == changed


# ---- A backup goes round, without Docker --------------------------------------

# POSIX paths inside bash: a drive letter has a colon, which tar reads as a
# remote archive on a Windows development machine.
POSIX_PATHS = (
    'TRAVELBOOK_BACKUP_DIR="$(cd "$TRAVELBOOK_BACKUP_DIR" && pwd)"; export TRAVELBOOK_BACKUP_DIR\n'
)
OPEN = (
    "source deploy/common.sh; encryption_options; "
    'work="$(new_set_directory)"; backup_unpack "$1" "$work"'
)


def test_a_backup_archive_is_encrypted_and_refused_when_it_cannot_be_trusted(tmp_path):
    backups = tmp_path / "backups"
    backups.mkdir()
    phrase = tmp_path / "phrase"
    phrase.write_text("a passphrase made up for one test\n", encoding="utf-8")
    os.chmod(phrase, 0o600)
    environment = {
        **os.environ,
        "LC_ALL": "C",
        "TRAVELBOOK_BACKUP_DIR": backups.as_posix(),
        "TRAVELBOOK_BACKUP_PASSPHRASE_FILE": phrase.as_posix(),
    }

    # A set as the scripts leave it, with content that is not for anybody.
    set_directory = backups / ".set-roundtrip"
    set_directory.mkdir()
    contents = {
        "database.dump": b"private content of one test\x00" + os.urandom(64),
        "media.tar": os.urandom(4096),
        "migrations.txt": b"accounts.0001_initial\n",
        "tables.txt": b"accounts_user 3\n",
        "media.sha256": b"0" * 64 + b"  ./a/b.png\n",
    }
    for name, data in contents.items():
        (set_directory / name).write_bytes(data)
    sums = "".join(
        f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in contents.items()
    )
    # With LF, whatever the platform of the test: the sums are read by sha256sum.
    (set_directory / "SHA256SUMS").write_bytes(sums.encode())
    (set_directory / "manifest.txt").write_bytes(b"created=20261206T120000Z\nimage=none\n")

    program = (
        POSIX_PATHS
        + """
source deploy/common.sh
encryption_options
set_directory="$(cd "$1" && pwd)"
archive="$(backup_pack "$set_directory")"
test ! -d "$set_directory" || exit 3
test -f "$archive.sha256" || exit 4
work="$(new_set_directory)"
backup_unpack "$archive" "$work"
(cd "$work" && sha256sum database.dump media.tar migrations.txt tables.txt media.sha256)
remove_set_directory "$work"
test ! -d "$work" || exit 5
"""
    )
    result = run_bash("-c", program, "x", set_directory.as_posix(), environment=environment)
    assert result.returncode == 0, result.stderr
    # sha256sum marks a binary read with a star before the name on some platforms.
    listed = {
        name.lstrip("*"): digest
        for digest, name in (line.split() for line in result.stdout.splitlines())
    }
    assert listed == {name: hashlib.sha256(data).hexdigest() for name, data in contents.items()}

    archive = backups / "travelbook-20261206T120000Z.tar.enc"
    assert archive.is_file()
    # Encrypted, not merely renamed: none of the content is in the archive.
    assert b"private content" not in archive.read_bytes()

    # A changed byte is seen, by the sum that travels with the archive.
    elsewhere = tmp_path / "tampered"
    elsewhere.mkdir()
    changed = bytearray(archive.read_bytes())
    changed[len(changed) // 2] ^= 0xFF
    (elsewhere / archive.name).write_bytes(changed)
    (elsewhere / f"{archive.name}.sha256").write_bytes(Path(f"{archive}.sha256").read_bytes())
    tampered = run_bash(
        "-c",
        POSIX_PATHS + OPEN,
        "x",
        (elsewhere / archive.name).as_posix(),
        environment=environment,
    )
    assert tampered.returncode == 1, tampered.stderr
    assert "does not match the sum" in tampered.stderr

    # Another passphrase opens nothing that passes as a backup.
    other = tmp_path / "other"
    other.write_text("another passphrase made up for one test\n", encoding="utf-8")
    wrong = run_bash(
        "-c",
        POSIX_PATHS + OPEN,
        "x",
        archive.as_posix(),
        environment={**environment, "TRAVELBOOK_BACKUP_PASSPHRASE_FILE": other.as_posix()},
    )
    assert wrong.returncode == 1, wrong.stderr
    assert "cannot be decrypted" in wrong.stderr or "do not match their sums" in wrong.stderr


def test_a_directory_outside_the_backup_directory_is_never_removed(tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "keep").write_text("kept", encoding="utf-8")
    environment = {
        **os.environ,
        "LC_ALL": "C",
        "TRAVELBOOK_BACKUP_DIR": (tmp_path / "backups").as_posix(),
    }
    result = run_bash(
        "-c",
        POSIX_PATHS + 'source deploy/common.sh; backup_directory; remove_set_directory "$1"',
        "x",
        outside.as_posix(),
        environment=environment,
    )
    assert result.returncode == 1, result.stderr
    assert (outside / "keep").is_file()


def test_a_finalized_backup_prints_its_archive_and_nothing_else(tmp_path):
    """Found by the smoke job: the client of the database reported
    ``CREATE DATABASE`` on its output, and the backup script handed two lines
    to the caller that keeps its output as the path of the archive. Docker is
    stood in for; the statements answer with their report, the files are read
    back for real."""
    backups = tmp_path / "backups"
    work = backups / ".set-finalize"
    work.mkdir(parents=True)
    media = tmp_path / "media"
    (media / "trips").mkdir(parents=True)
    (media / "trips" / "a.png").write_bytes(b"private content of one test\x00" + os.urandom(64))
    name = "travelbook-20261206T120000Z.tar.enc"
    (work / "database.dump").write_bytes(os.urandom(4096))
    (work / "migrations.txt").write_bytes(b"accounts.0001_initial\n")
    (work / "tables.txt").write_bytes(b"accounts_user 3\n")
    (work / "manifest.txt").write_bytes(b"created=20261206T120000Z\nimage=sha256:abc\n")
    phrase = tmp_path / "phrase"
    phrase.write_text("a passphrase made up for one test\n", encoding="utf-8")
    os.chmod(phrase, 0o600)
    program = """
source deploy/common.sh
set_directory="$(cd "$1" && pwd)"
media="$(cd "$2" && pwd)"
tar -C "$media" -cf "$set_directory/media.tar" .
compose() {
    case "$*" in
        *"CREATE DATABASE"*) printf 'CREATE DATABASE\\n' ;;
        *"SELECT table_name ||"*) cat "$SMOKE_TABLES" ;;
    esac
    return 0
}
docker() {
    while [ "$1" != --entrypoint ]; do shift; done
    program="$2"
    shift 3
    # A container is its own process: the program runs in a subshell.
    ("$program" "$@")
}
backup_finalize "$set_directory" no sha256:abc
"""
    result = run_bash(
        "-c",
        POSIX_PATHS + program,
        "x",
        work.as_posix(),
        media.as_posix(),
        environment={
            **os.environ,
            "LC_ALL": "C",
            "TRAVELBOOK_BACKUP_DIR": backups.as_posix(),
            "TRAVELBOOK_BACKUP_PASSPHRASE_FILE": phrase.as_posix(),
            "SMOKE_TABLES": (work / "tables.txt").as_posix(),
        },
    )
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert len(lines) == 1, result.stdout
    assert lines[0].endswith(f"/backups/{name}"), lines[0]
    assert (backups / name).is_file()
    assert (backups / f"{name}.sha256").is_file()
    assert not work.exists()


# ---- The worker answers, without Docker ----------------------------------------

# What ``celery inspect ping`` does (5.7): the reply is printed at once, the
# client goes on listening until its timeout and prints the nodes then. The
# scripts run under ``pipefail``: a reader that stops at ``pong`` breaks the
# pipe, and a worker that answers must not be reported as missing.
CHECK_INTERNAL = """
source deploy/common.sh
compose() {
    case "$3" in
        web) return 0 ;;
        worker) %s ;;
    esac
}
check_internal
"""
ANSWERING_WORKER = (
    r"printf -- '-> celery@one: OK\n    pong\n'; sleep 0.3; printf '\n1 node online.\n'"
)


def test_a_worker_that_answers_is_not_reported_as_missing():
    result = run_bash("-c", CHECK_INTERNAL % ANSWERING_WORKER)
    assert result.returncode == 0, result.stderr
    assert "does not answer" not in result.stderr


def test_a_worker_that_does_not_answer_is_reported():
    # 69 is what the client exits with when no node replied.
    result = run_bash("-c", CHECK_INTERNAL % "return 69")
    assert result.returncode == 1, result.stderr
    assert "the worker does not answer celery inspect ping" in result.stderr


# ---- The watchdog: the lock, the restarts, the disk ----------------------------
#
# Docker is stood in for. Every invocation of the stand-in is logged, and the
# environment of the test decides what it answers: HEALTH_<SERVICE> the health
# of a container, RUNNING_SERVICES the services ``compose ps`` finds running,
# LIVENESS_RC the exit status of the liveness probe. ``flock`` is not on every
# development machine (Git Bash): the tests that need a really held lock skip
# there and the ``production-smoke`` job of CI proves them.

DOCKER_WATCHDOG = r"""
printf '%s\n' "$*" >> "$DOCKER_LOG"
if [ "$1" = compose ]; then
    case "$*" in
        *" exec "*) exit "${LIVENESS_RC:-0}" ;;
        *" restart "* | *" up "*) exit 0 ;;
        *"ps --all"*) printf 'c-%s\n' "${*: -1}" ;;
        *"ps --status running"*)
            case " ${RUNNING_SERVICES:-web worker postgres redis caddy} " in
                *" ${*: -1} "*) printf 'c-%s\n' "${*: -1}" ;;
            esac ;;
        *) exit 0 ;;
    esac
    exit 0
fi
case "$1" in
    inspect)
        case "${*: -1}" in
            c-web) printf '%s\n' "${HEALTH_WEB:-healthy}" ;;
            c-worker) printf '%s\n' "${HEALTH_WORKER:-healthy}" ;;
            c-postgres) printf '%s\n' "${HEALTH_POSTGRES:-healthy}" ;;
            c-redis) printf '%s\n' "${HEALTH_REDIS:-healthy}" ;;
            c-caddy) printf '%s\n' "${HEALTH_CADDY:-healthy}" ;;
        esac
        ;;
    info) printf '/var/lib/docker\n' ;;
esac
"""


def watchdog_environment(tmp_path: Path, programs: dict[str, str] | None = None, **extra):
    """A recorded release, an empty environment file and the docker stand-in:
    everything the watchdog reads, under the paths of one test."""
    backups = tmp_path / "backups"
    backups.mkdir(exist_ok=True)
    # A backup of today, so that the tests of the restarts and of the disk are
    # not also reports about backups (the leftover test makes its own).
    (backups / "travelbook-20261207T120000Z.tar.enc").write_bytes(os.urandom(64))
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    (state / "current").write_text("IMAGE=sha256:" + "0" * 64 + "\n", encoding="utf-8")
    env_file = tmp_path / "travelbook.env"
    env_file.write_text("", encoding="utf-8")
    log = tmp_path / "docker.log"
    environment = {
        **os.environ,
        "LC_ALL": "C",
        "TRAVELBOOK_ENV_FILE": env_file.as_posix(),
        "TRAVELBOOK_STATE_DIR": state.as_posix(),
        "TRAVELBOOK_BACKUP_DIR": backups.as_posix(),
        "DOCKER_LOG": log.as_posix(),
        **extra,
    }
    with_flock = {"flock": 'exit "${FLOCK_RC:-0}"'} if shutil.which("flock") is None else {}
    return (
        stand_in_path(tmp_path, {**{"docker": DOCKER_WATCHDOG}, **with_flock, **(programs or {})}, environment),
        log,
    )


def docker_calls(log: Path) -> list[str]:
    return log.read_text(encoding="utf-8").splitlines()


def test_the_watchdog_waits_while_a_run_holds_the_lock(tmp_path):
    """Found by the review: the watchdog ran every minute without the lock and
    restarted web and worker while a backup, a release or a restore had
    stopped them on purpose. With the lock held it starts nothing (H1)."""
    environment, log = watchdog_environment(tmp_path)
    holder = None
    if shutil.which("flock") is None:
        environment["FLOCK_RC"] = "1"
    else:
        # A real holder: a process that has the lock for a minute.
        lock = tmp_path / "state" / "travelbook.lock"
        holder = subprocess.Popen(
            [bash(), "-c", f'exec 9>>"{lock.as_posix()}" && flock --nonblock 9 && sleep 60'],
            cwd=ROOT,
        )
        time.sleep(1)  # the holder has the lock before the watchdog runs
    try:
        result = run_bash("deploy/watchdog.sh", environment=environment)
    finally:
        if holder is not None:
            holder.terminate()
            holder.wait()
    assert result.returncode == 0, result.stderr
    assert "holds the lock" in result.stderr
    assert "PROBLEM" not in result.stderr
    started = [line for line in docker_calls(log) if " up " in line or " restart " in line]
    assert started == [], started


def test_the_watchdog_starts_one_service_and_never_the_data_ones(tmp_path):
    """web was left exited. Only web is started, without its dependencies:
    postgres, redis and caddy are never started by the watchdog."""
    environment, log = watchdog_environment(tmp_path, RUNNING_SERVICES="worker postgres redis caddy")
    result = run_bash("deploy/watchdog.sh", environment=environment)
    assert result.returncode == 1, result.stderr
    ups = [line for line in docker_calls(log) if " up " in line]
    assert len(ups) == 1, docker_calls(log)
    assert "--no-deps" in ups[0]
    assert ups[0].endswith(" web")
    assert not [line for line in docker_calls(log) if " restart " in line]
    problems = [line for line in result.stderr.splitlines() if "PROBLEM" in line]
    assert len(problems) == 1, result.stderr
    assert "web is exited" in problems[0]


def test_a_living_web_is_reported_not_ready_and_not_restarted(tmp_path):
    """Found by the review: ``timeout`` cannot run the shell function
    ``compose``; it exited 127, the probe looked dead, and the watchdog
    restarted a living web whenever readiness failed. The full ``docker
    compose`` command line stands under ``timeout`` (H4), and a web that
    answers its liveness probe is left alone."""
    environment, log = watchdog_environment(tmp_path, HEALTH_WEB="unhealthy", LIVENESS_RC="0")
    result = run_bash("deploy/watchdog.sh", environment=environment)
    assert result.returncode == 1, result.stderr
    assert "web is not ready" in result.stderr
    assert not [line for line in docker_calls(log) if " restart " in line]


def test_a_web_that_answers_nothing_is_restarted(tmp_path):
    """Unhealthy and without an answer to liveness is the one state a restart
    can cure."""
    environment, log = watchdog_environment(tmp_path, HEALTH_WEB="unhealthy", LIVENESS_RC="1")
    result = run_bash("deploy/watchdog.sh", environment=environment)
    assert result.returncode == 1, result.stderr
    assert "web is hung" in result.stderr
    restarts = [line for line in docker_calls(log) if " restart " in line]
    assert len(restarts) == 1, docker_calls(log)
    assert restarts[0].endswith(" web")


def test_a_data_service_that_is_still_starting_is_not_an_outage(tmp_path):
    """``starting`` is the health check of a container inside its start
    period; the watchdog must not report it (review, L3)."""
    environment, _log = watchdog_environment(
        tmp_path,
        HEALTH_WEB="starting",
        HEALTH_WORKER="starting",
        HEALTH_POSTGRES="starting",
        HEALTH_REDIS="starting",
        HEALTH_CADDY="starting",
    )
    result = run_bash("deploy/watchdog.sh", environment=environment)
    assert result.returncode == 0, result.stderr
    assert "watchdog: all is well" in result.stderr


def test_the_backup_directory_is_watched_for_space_too(tmp_path):
    """The backup directory can be another mount than the Docker directory;
    both are watched (review, L3)."""
    backups = tmp_path / "backups"
    df = r"""
case "$2" in
    "$DF_SMALL"*)
        printf 'Filesystem 1024-blocks Used Available Capacity Mounted\n'
        printf 'df 100000000 99000000 1000000 99%% /small\n'
        ;;
    *)
        printf 'Filesystem 1024-blocks Used Available Capacity Mounted\n'
        printf 'df 100000000 1000000 99000000 1%% /big\n'
        ;;
esac
"""
    environment, _log = watchdog_environment(
        tmp_path, {"df": df}, DF_SMALL=(tmp_path / "backups").as_posix()
    )
    result = run_bash("deploy/watchdog.sh", environment=environment)
    assert result.returncode == 1, result.stderr
    problems = [line for line in result.stderr.splitlines() if "PROBLEM" in line]
    assert len(problems) == 1, result.stderr
    assert "backup directory" in problems[0]


def test_the_watchdog_timer_re_arms_after_a_failed_run():
    """On a ``Type=oneshot`` unit ``OnUnitActiveSec`` counts from the start of
    a run and may not re-arm after a failed first one; the timer counts from
    the end (review, L3)."""
    text = text_of("deploy/systemd/travelbook-watchdog.timer")
    assert "OnUnitInactiveSec=1min" in text
    assert not re.search(r"^OnUnitActiveSec", text, re.MULTILINE)


@pytest.mark.skipif(
    shutil.which("flock") is None,
    reason="flock is not installed here; the production-smoke job of CI proves the lock",
)
def test_the_lock_is_exclusive_and_released_with_the_process(tmp_path):
    """The second script of deploy/ is held off while one runs, and goes
    through once the holder releases the lock (H1)."""
    program = """
source deploy/common.sh
open_lock
flock --nonblock 9 || exit 3
( source deploy/common.sh; open_lock; flock --nonblock 9 ) && exit 4
flock -u 9
( source deploy/common.sh; open_lock; flock --nonblock 9 ) || exit 5
"""
    environment = {
        **os.environ,
        "LC_ALL": "C",
        "TRAVELBOOK_STATE_DIR": (tmp_path / "state").as_posix(),
    }
    result = run_bash("-c", program, environment=environment)
    assert result.returncode == 0, (result.returncode, result.stderr)


def test_the_tls_check_reads_a_long_page_without_a_broken_pipe(tmp_path):
    """Found by the review: the answer of a probe was searched through a pipe,
    and under ``pipefail`` a page whose ``ok`` comes before its last bytes
    ended the pipeline with 141 (SIGPIPE); a healthy site was reported as
    broken (L2)."""
    env_file = tmp_path / "travelbook.env"
    env_file.write_text("TRAVELBOOK_DOMAIN=travelbook.example\n", encoding="utf-8")
    curl = """
printf '"status": "ok"'
head -c 200000 /dev/zero | tr '\\0' 'x'
"""
    program = "source deploy/common.sh\ncheck_https && echo check-passed\n"
    environment = stand_in_path(
        tmp_path,
        {"curl": curl},
        {**os.environ, "LC_ALL": "C", "TRAVELBOOK_ENV_FILE": env_file.as_posix()},
    )
    result = run_bash("-c", program, environment=environment)
    assert result.returncode == 0, result.stderr
    assert "check-passed" in result.stdout


def test_the_watchdog_reports_a_backup_set_left_in_plaintext(tmp_path):
    """Three sets were left behind. The first is named and the script reports
    instead of dying: the listing is read to its end, where a ``head`` would
    stop at the first line and end ``find`` with SIGPIPE under ``pipefail``."""
    backups = tmp_path / "backups"
    backups.mkdir()
    (backups / "travelbook-20261206T120000Z.tar.enc").write_bytes(os.urandom(64))
    for name in (".set-b", ".set-a", ".set-c"):
        (backups / name).mkdir()
    environment, _log = watchdog_environment(tmp_path)
    result = run_bash("deploy/watchdog.sh", environment=environment)
    assert result.returncode == 1, result.stderr
    problems = [line for line in result.stderr.splitlines() if "PROBLEM" in line]
    assert len(problems) == 1, result.stderr
    assert ".set-a" in problems[0]
    assert "did not succeed" not in result.stderr


CONTAINER_ARGUMENTS = """
source deploy/common.sh
docker() { printf '%s\\n' "$@"; }
private_volume() { printf 'travelbook_private-media\\n'; }
media_container sha256:abc "$1" sh -c 'true' sh
"""
# What the throwaway container of the private files is given, in order: the
# volume of the private files and nothing else of the deployment.
WITHOUT_THE_MODE = [
    "run",
    "--rm",
    "--interactive",
    "--network",
    "none",
    "--user",
    "10001:10001",
    "--cap-drop",
    "ALL",
    "--security-opt",
    "no-new-privileges:true",
    "--mount",
    "type=volume,source=travelbook_private-media,target=/restore",
]


def container_arguments(mode: str) -> list[str]:
    result = run_bash("-c", CONTAINER_ARGUMENTS, "x", mode)
    assert result.returncode == 0, result.stderr
    return result.stdout.splitlines()


def test_the_files_are_read_from_a_container_that_writes_nowhere():
    # Found by the first run of the smoke job: the volume was made read-only by
    # appending to the option added just before, which gave ``--read-only,readonly``.
    assert container_arguments("ro") == [
        *WITHOUT_THE_MODE[:-1],
        "type=volume,source=travelbook_private-media,target=/restore,readonly",
        "--read-only",
        "--entrypoint",
        "sh",
        "sha256:abc",
        "-c",
        "true",
        "sh",
    ]


def test_a_container_that_brings_files_in_may_write_to_the_volume_only():
    arguments = container_arguments("rw")
    assert arguments == [*WITHOUT_THE_MODE, "--entrypoint", "sh", "sha256:abc", "-c", "true", "sh"]
    assert "--read-only" not in arguments


def test_every_client_of_the_database_is_the_role_of_the_application():
    """Found by the smoke job: a client of the container runs as its default
    user, root, which is no role of this database. Each one names the role on
    the line that starts it (``pg_restore --list`` reads the file only and
    needs no role, so it proved nothing)."""
    for script in deployment_scripts():
        for number, line in enumerate(text_of(f"deploy/{script.name}").splitlines(), 1):
            if re.search(r"postgres (pg_restore|pg_dump|psql)\b", line):
                assert "--username" in line, f"deploy/{script.name}:{number}"


# ---- Nothing secret-shaped in the repository ----------------------------------


def findings(name: str, text: str) -> list[str]:
    """What a scanner sees in a file: the rules of the engineering kit, and
    the formats of keys of known providers."""
    source = name.startswith(("travelbook/", "tests/"))
    found = []
    for label, pattern in check_engineering_kit.SECRET_PATTERNS:
        if source and label in check_engineering_kit.SOURCE_SKIP:
            continue
        if not source and label in check_engineering_kit.SOURCE_ONLY:
            continue
        if pattern.search(text):
            found.append(label)
    if any(re.search(format_, text) for format_ in TOKEN_FORMATS):
        found.append("a key in the format of a provider")
    return found


def test_no_tracked_file_holds_a_secret():
    read = 0
    for name, text in tracked_texts():
        found = findings(name, text)
        if read_by_the_rules(name):
            read += 1
        else:
            # A file of a type the rules were not written for (a stylesheet, a
            # page) is asked one thing only: is there a key in it.
            found = [label for label in found if "key" in label.lower()]
        assert found == [], (name, found)
    assert read > 100


def test_the_scanner_sees_what_it_should_see():
    # Made here, and never written into the repository.
    block = "-----BEGIN " + "RSA PRIVATE KEY-----\n" + "A" * 64
    key = "Zm9v" * 12
    assert findings("deploy/x.sh", block) == ["private key material"]
    assert findings("docs/x.md", block) == ["private key material"]
    assert "named credential assigned a value" in findings(
        "deploy/x.sh", "DJANGO_SECRET_KEY=" + key
    )
    assert "credential name assigned a quoted value" in findings(
        "tests/x.py", "DJANGO_SECRET_KEY = " + '"' + key + '"'
    )
    # In source a name next to a message is normal: only a quoted value counts.
    assert findings("tests/x.py", "DJANGO_SECRET_KEY=" + key) == []
    assert "a key in the format of a provider" in findings("docs/x.md", "gh" + "p_" + "a1" * 18)
    assert findings("docs/x.md", "DJANGO_SECRET_KEY=\nRUNWARE_API_KEY=\n") == []


def test_the_real_environment_file_stays_out_of_the_repository():
    if not (ROOT / ".git").exists():
        pytest.skip("not a checkout of the repository")
    for name in (".env", ".env.production", ".env.production.local"):
        assert subprocess.run(["git", "check-ignore", "-q", name], cwd=ROOT).returncode == 0
    assert TEMPLATE in git("ls-files").split("\n")


# ---- The proxy and the workflows ----------------------------------------------


def test_the_proxy_terminates_tls_for_the_site_and_speaks_to_the_application():
    text = text_of(CADDYFILE)
    assert "\r" not in text
    assert "{$TRAVELBOOK_DOMAIN} {" in text
    assert "\treverse_proxy web:8000\n" in text
    assert "skip_install_trust" in text
    assert "header -Server" in text
    for forbidden in (
        "tls off",
        "http://",
        "0.0.0.0:2019",
        "basic_auth",
        ":80 {",
        "header_up",
    ):
        assert forbidden not in text, forbidden
    assert set(CADDY_VARIABLE.findall(text)) <= template()[0].keys()


def uses_of(document: dict) -> list[str]:
    return [
        step["uses"]
        for job in document["jobs"].values()
        for step in job.get("steps", [])
        if "uses" in step
    ]


PINNED = re.compile(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}")


def test_actions_are_pinned_to_full_commits_everywhere():
    for name in (CI, RELEASE):
        actions = uses_of(read_yaml(name))
        assert actions, name
        for action in actions:
            assert PINNED.fullmatch(action), (name, action)


def test_the_release_runs_by_hand_from_main_in_a_protected_environment():
    document = read_yaml(RELEASE)
    assert set(document["on"]) == {"workflow_dispatch"}
    (job,) = document["jobs"].values()
    assert (
        job["if"] == "github.ref == 'refs/heads/main' && github.event_name == 'workflow_dispatch'"
    )
    assert job["environment"]
    # The workflow reads; the job alone may write the package.
    assert document["permissions"] == {"contents": "read"}
    assert job["permissions"] == {"contents": "read", "packages": "write"}
    assert job["steps"][0]["uses"].startswith("actions/checkout@")
    assert job["steps"][0]["with"]["persist-credentials"] == "false"
    assert document["concurrency"]
    text = text_of(RELEASE)
    for forbidden in ("--build-arg", "pull_request_target", "git push"):
        assert forbidden not in text, forbidden
    # An input reaches a script through the environment, never through its text.
    for job in document["jobs"].values():
        for step in job["steps"]:
            assert "${{" not in step.get("run", "")
    assert set(re.findall(r"secrets\.([A-Z_]+)", text)) == {"GITHUB_TOKEN"}


def test_the_smoke_job_is_part_of_ci():
    document = read_yaml(CI)
    job = document["jobs"]["production-smoke"]
    assert job["name"] == "production-smoke"
    assert re.search(r"secrets\.[A-Z]", yaml.safe_dump(job)) is None
    assert job["steps"][0]["uses"].startswith("actions/checkout@")
    text = yaml.safe_dump(job)
    for needed in (
        "deploy/deploy.sh",
        "deploy/backup.sh",
        "deploy/restore.sh",
        "deploy/rollback.sh",
        "deploy/watchdog.sh",
        "smoke_state.py",
    ):
        assert needed in text, needed


# ---- The runbook --------------------------------------------------------------


def test_the_runbook_names_every_operation_and_its_scripts():
    text = text_of("docs/runbook.md")
    for heading in ("## Prerequisites", "## Deploy", "## Verify", "## Back up"):
        assert heading in text, heading
    for heading in ("## Restore", "## Roll back", "## What is not verified here"):
        assert heading in text, heading
    for script in deployment_scripts():
        assert script.name in text, script.name

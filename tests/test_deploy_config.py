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
import tempfile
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


def run_bash(*arguments: str, environment=None, timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(
        [bash(), *arguments],
        cwd=ROOT,
        env=environment or os.environ,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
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
            # Only configuration comes out of the checkout, never data: the
            # Caddyfile and the script that creates the role of the
            # application. Both are read by tests of their own.
            assert (
                volume.startswith("./Caddyfile")
                or volume.startswith("./deploy/postgres/init/")
                or not volume.startswith(".")
            ), (
                name,
                volume,
            )


def test_the_worker_is_its_own_beat_without_a_file_scheduler(production):
    """Found by the second review: ``-B`` alone picks the scheduler that
    writes its schedule into the working directory, and the root of the
    container is read-only -- the worker crashed at start (S5). The beat runs
    in memory, in this one worker; no other service of the stack carries a
    beat (ruling K4). The fifth run of the smoke died anyway: in ``celery
    worker`` the ``-S`` flag is ``--statedb`` (celery/bin/worker.py of the
    installed Celery 5.7), so the ``-S celery.beat.Scheduler`` of the fourth
    round silently switched the worker's persistent state database on -- a
    shelve file in the read-only working directory (N1). The scheduler class
    of the embedded beat is named by ``--scheduler``; the state database
    stays off: it keeps only revoked task ids between restarts, and nothing
    of this stack revokes across one."""
    command = production["services"]["worker"]["command"]
    assert command[:4] == ["celery", "-A", "travelbook", "worker"]
    assert command[command.index("-B") + 1] == "--scheduler"
    assert command[command.index("--scheduler") + 1] == "celery.beat.Scheduler"
    assert command[command.index("-l") + 1] == "INFO"
    # No flag of the command names a file: the state database, the schedule
    # file, a pid or a log file would all land on the read-only root (N1).
    for flag in (
        "-S",
        "--statedb",
        "-s",
        "--schedule",
        "--schedule-filename",
        "--pidfile",
        "--logfile",
    ):
        assert flag not in command
    for name, service in production["services"].items():
        if name != "worker":
            assert "-B" not in service.get("command", []), name


def strings_of(node):
    """Every string of a structure of maps and lists, keys included."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for key, value in node.items():
            yield from strings_of(key)
            yield from strings_of(value)
    elif isinstance(node, (list, tuple)):
        for item in node:
            yield from strings_of(item)


def test_every_place_the_worker_could_write_lies_on_a_mount_it_names(production):
    """Ruling N1 (the red ``production-smoke`` job): the worker died writing
    its state database into the image's read-only root. The configuration of
    the worker pins its writable map: no element of the command and no
    setting of the environment names a file to write, so nothing is written
    on the image's root and nothing in the home of the application user --
    what is left is scratch on the tmpfs and the private files on their
    named volume."""
    service = production["services"]["worker"]
    # The command is pinned whole, not scanned: the state database the fourth
    # round switched on was a RELATIVE name -- ``shelve`` opened it in the
    # working directory of the image -- and no scan for path separators
    # catches that.
    assert service["command"] == [
        "celery",
        "-A",
        "travelbook",
        "worker",
        "-B",
        "--scheduler",
        "celery.beat.Scheduler",
        "-l",
        "INFO",
    ]
    for text in strings_of(service):
        # The home of the application user holds no path of this service:
        # gunicorn's default socket there is what the fifth run of the smoke
        # died on in web, and the worker must never learn the same place.
        assert not text.startswith("/home/"), text
    # The only writable places the configuration names are the two mounts.
    assert service["tmpfs"] == ["/tmp"]
    assert "private-media:/app/private-media" in service["volumes"]


RUNTIME_TMPFS = "/run/gunicorn"


def tmpfs_mounts(service) -> dict:
    """The tmpfs of a service, target -> the whole entry (the short syntax of
    the Compose file carries the options after the target, ``/x:mode=...``)."""
    return {entry.split(":", 1)[0]: entry for entry in service["tmpfs"]}


def test_the_files_gunicorn_writes_lie_on_the_tmpfs_the_compose_file_names(production):
    """Ruling N2 (the fifth run of the smoke): the web served, but gunicorn 27
    logged ``[Errno 30] Read-only file system: '/home/travelbook/.gun...'`` --
    its control server wants a socket, and the directory it reads for it
    (``_get_default_control_socket`` in gunicorn/config.py 27.0.1) is
    ``XDG_RUNTIME_DIR``, falling back to ``$HOME/.gunicorn`` on the read-only
    root of the image. The heartbeat file of its workers is created in
    ``worker_tmp_dir`` (``--worker-tmp-dir``, gunicorn/workers/workertmp.py),
    which otherwise follows the system temporary directory. The compose file
    pins both on one tmpfs of the web container: mode 0700, owned by the
    application user."""
    service = production["services"]["web"]
    # The directory of the control server: the variable gunicorn 27 reads,
    # pointed at the tmpfs of this service.
    assert service["environment"]["XDG_RUNTIME_DIR"] == RUNTIME_TMPFS
    # The heartbeat of the workers: the same directory, set on the command
    # the image runs.
    dockerfile = text_of("Dockerfile")
    match = re.search(r'^CMD \["gunicorn"(.*?)\]$', dockerfile, re.MULTILINE | re.DOTALL)
    assert match
    arguments = re.findall(r'"([^"]+)"', match.group(1))
    assert arguments[arguments.index("--worker-tmp-dir") + 1] == RUNTIME_TMPFS
    # The tmpfs both live on: mode 0700, owned by the application user (the
    # uid and group of the image), so nothing else of the container writes
    # or reads there.
    mounts = tmpfs_mounts(service)
    options = dict(
        piece.split("=", 1) for piece in mounts[RUNTIME_TMPFS].split(":", 1)[1].split(",")
    )
    assert options["mode"] == "0700"
    assert options["uid"] == "10001" and options["gid"] == "10001"
    # The fallback into the home is dead: no string of the web service names
    # a path there.
    for text in strings_of(service):
        assert not text.startswith("/home/"), text


def test_the_image_carries_the_directory_the_command_names_for_gunicorn():
    """Ruling V1 (the sixth round, run 48395233814, the ``docker`` job): the
    command of the image names ``--worker-tmp-dir /run/gunicorn``, and
    gunicorn 27 reads the same directory for its control socket -- but the
    image had no such directory, and the CI stack (``compose.yaml``, whose
    web service had neither the variable nor the tmpfs) died at start with
    ``/run/gunicorn doesn't exist. Can't create workertmp.`` The image now
    carries the directory, made for the application user (uid/gid 10001)
    and closed for everybody else -- the same map the production tmpfs
    gives -- so the command works wherever the image runs; in production
    the tmpfs overlays it."""
    dockerfile = text_of("Dockerfile")
    created = re.search(r"^RUN install -d [^\n]* /run/gunicorn$", dockerfile, re.MULTILINE)
    assert created, "no RUN line of the Dockerfile makes /run/gunicorn"
    line = created.group(0)
    assert "--mode=0700" in line
    assert "--owner=travelbook" in line and "--group=travelbook" in line
    # The application user exists before the directory is made for it, and
    # the directory exists before the CMD that names it.
    assert dockerfile.index("useradd --create-home --uid 10001") < dockerfile.index(line)
    assert dockerfile.index(line) < dockerfile.index('"--worker-tmp-dir"')


def test_both_stacks_agree_on_where_gunicorn_writes(production):
    """Ruling V1 (the sixth round), one test over BOTH files: the fifth
    round put the variable and the tmpfs into ``compose.production.yaml``
    only, while the command they serve lives in the image both stacks run --
    the CI stack of ``compose.yaml`` was left with a command naming a
    directory nothing provided. The web service of each stack declares the
    same ``XDG_RUNTIME_DIR`` and the same ``/run/gunicorn`` tmpfs with the
    same options: a later divergence of either file fails this test."""
    root = yaml.load(text_of("compose.yaml"), Loader=UniqueBaseLoader)
    for name, web in (
        ("compose.yaml", root["services"]["web"]),
        (PRODUCTION, production["services"]["web"]),
    ):
        assert web["environment"]["XDG_RUNTIME_DIR"] == RUNTIME_TMPFS, name
    entry = tmpfs_mounts(root["services"]["web"])[RUNTIME_TMPFS]
    assert entry == tmpfs_mounts(production["services"]["web"])[RUNTIME_TMPFS]
    options = dict(piece.split("=", 1) for piece in entry.split(":", 1)[1].split(","))
    assert options["mode"] == "0700"
    assert options["uid"] == "10001" and options["gid"] == "10001"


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
        assert service["read_only"] is True, name
        assert "/tmp" in service["tmpfs"], name
        environments.append(service["environment"])
    # The three services of the application differ in the role they connect
    # to the database as, and in nothing else of the shared environment:
    # migrate and the backups are the owner; web and worker are the role of
    # the application, which owns nothing (deploy/postgres/init/01-app-role.sh
    # makes it).
    database_url = "DATABASE_URL"

    def without_role(environment):
        # XDG_RUNTIME_DIR is web's alone (ruling N2: only web runs gunicorn),
        # named apart below.
        return {
            key: value
            for key, value in {**environment, database_url: None}.items()
            if key != "XDG_RUNTIME_DIR"
        }

    shared = without_role(services["migrate"]["environment"])
    for environment in environments:
        assert without_role(environment) == shared
    assert set(services["web"]["environment"]) - set(services["worker"]["environment"]) == {
        "XDG_RUNTIME_DIR"
    }
    assert "XDG_RUNTIME_DIR" not in services["migrate"]["environment"]
    assert services["migrate"]["environment"][database_url].startswith("postgresql://travelbook:")
    for name in ("web", "worker"):
        url = services[name]["environment"][database_url]
        assert url.startswith("postgresql://travelbook_app:"), name
        assert "${POSTGRES_APP_PASSWORD:?set POSTGRES_APP_PASSWORD" in url
    # The static files are carried by the image, collected at build time
    # (ruling Y2): web mounts no tmpfs over them; what the service writes at
    # its start -- gunicorn's heartbeat and control socket -- goes to the
    # /run/gunicorn tmpfs (ruling N2), and the root stays read-only.
    assert "/app/staticfiles" not in services["web"].get("tmpfs", [])
    assert "tmpfs" not in services["postgres"]
    assert "tmpfs" not in services["redis"]


def test_the_static_files_are_carried_by_the_image_and_written_by_nobody():
    """Ruling Y2 (the red ``production-smoke`` job): the tmpfs mounted at the
    static root is not writable by the application user, and the first start
    of web died collecting into it. The image carries its static files
    instead: they are collected at build time, into the image, and the entry
    point writes nothing at start. (Until the fifth round the web service
    wrote nothing at start either; since N2 it writes gunicorn's heartbeat
    and control socket, on the /run/gunicorn tmpfs.) The signing key the
    collection needs (the start-up validation runs in every process) is
    generated for that one build and carried in no layer."""
    dockerfile = text_of("Dockerfile")
    build = dockerfile[dockerfile.index("COPY . /app") : dockerfile.index("USER travelbook")]
    assert "collectstatic --noinput --clear" in build
    assert "RUN" in build
    entrypoint = text_of("deploy/entrypoint.sh")
    assert "collectstatic" not in entrypoint
    # A worker still starts only against a migrated database.
    assert "migrate --check" in entrypoint
    # The web service mounts no tmpfs over the static root.
    assert "/app/staticfiles" not in text_of(PRODUCTION)


def test_the_data_services_cannot_gain_a_privilege_and_keep_their_least_caps(production):
    """Found by the review: postgres, redis and caddy ran without
    no-new-privileges, caps or a read-only root. The root of the database and
    of the broker stays writable on purpose -- their entrypoints rewrite their
    directories at every start (ADR-0054 says so) -- and their caps are only
    the ones chown and the step down to their user need."""
    services = production["services"]
    for name in ("postgres", "redis", "caddy"):
        assert "no-new-privileges:true" in services[name]["security_opt"], name
    assert set(services["postgres"]["cap_add"]) == {
        "CHOWN",
        "DAC_OVERRIDE",
        "FOWNER",
        "SETGID",
        "SETUID",
    }
    assert set(services["redis"]["cap_add"]) == {"CHOWN", "SETGID", "SETUID"}
    assert services["caddy"]["read_only"] is True
    assert services["caddy"]["cap_drop"] == ["ALL"]
    assert services["caddy"]["cap_add"] == ["NET_BIND_SERVICE"]
    assert set(services["caddy"]["volumes"]) == {
        "./Caddyfile:/etc/caddy/Caddyfile:ro",
        "caddy_data:/data",
        "caddy_config:/config",
    }


def test_the_role_of_the_application_is_made_with_the_least_privilege():
    """Ruling K6 and the second review (S14): web and worker connect as a role
    that can change rows and nothing else; the owner keeps the schema. The
    password of the role reaches psql through a QUOTED heredoc and a psql
    variable -- the expansion of the shell broke on a value with a quote or a
    dollar -- and the script can run again on a data directory that has the
    role. The default privileges hand the same grants to every table a later
    migration adds."""
    script = (ROOT / "deploy/postgres/init/01-app-role.sh").read_text(encoding="utf-8")
    assert "\r" not in script
    # The quoted heredoc: the shell hands the SQL over untouched, and psql
    # reads the password out of its own environment (\getenv, psql 17).
    assert "<<-'EOSQL'" in script
    assert "\\getenv app_password POSTGRES_APP_PASSWORD" in script
    assert "quote_literal(:'app_password')" in script
    assert "'$POSTGRES_APP_PASSWORD'" not in script
    # A second run on an initialised data directory: the CREATE is emitted
    # only when the role is not there yet (\gexec runs what the SELECT prints).
    assert "WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'travelbook_app')" in script
    assert "\\gexec" in script
    # psql runs as the owner the database container names, never as the user
    # of the process (ruling L6).
    assert '--username "$POSTGRES_USER"' in script
    assert "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public" in script
    assert "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public" in script
    # The default privileges belong to the role psql runs as; a FOR ROLE line
    # through the shell would stay unexpanded inside a quoted heredoc.
    assert "ALTER DEFAULT PRIVILEGES IN SCHEMA public" in script
    assert "FOR ROLE" not in script
    assert "NOSUPERUSER" not in script and "CREATEDB" not in script
    assert "set -eu" in script and "ON_ERROR_STOP=1" in script
    # No secret of anybody is in the file: the password is a variable.
    assert findings("deploy/postgres/init/01-app-role.sh", script) == []


def test_the_role_script_hands_the_password_to_psql_untouched_by_the_shell(tmp_path):
    """Ruling S14: with the expansion of the shell, a password holding a
    quote or a dollar reached psql as broken SQL (and the heredoc was the
    place that did it). The quoted heredoc hands the statements over
    untouched; psql reads the value out of its own environment. A stand-in
    for psql records what arrives on its standard input."""
    captured = tmp_path / "stdin.sql"
    odd_value = "tw'o $dollar"
    psql = f'tee "{captured.as_posix()}" > /dev/null\n'
    environment = stand_in_path(
        tmp_path,
        {"psql": psql},
        {
            **os.environ,
            "POSTGRES_USER": "travelbook",
            "POSTGRES_DB": "travelbook",
            "POSTGRES_APP_PASSWORD": odd_value,
        },
    )
    result = run_bash("deploy/postgres/init/01-app-role.sh", environment=environment)
    assert result.returncode == 0, result.stderr
    sql = captured.read_text(encoding="utf-8")
    assert "\\getenv app_password POSTGRES_APP_PASSWORD" in sql
    assert "quote_literal(:'app_password')" in sql
    # The value itself never travels through the script.
    assert odd_value not in sql


def test_the_application_command_admits_one_maximum_upload():
    """Ruling K7 and the second review (S4): gunicorn's timeout admits one
    maximum upload of the proxy cap (256 MiB) on a slow link, with three
    sync workers, and the forwarded headers are trusted on the private
    network only -- web publishes no port and the proxy overwrites them."""
    command = text_of("Dockerfile")
    match = re.search(r'^CMD \["gunicorn"(.*?)\]$', command, re.MULTILINE | re.DOTALL)
    assert match
    arguments = re.findall(r'"([^"]+)"', match.group(1))
    assert arguments[arguments.index("--timeout") + 1] == "900"
    assert arguments[arguments.index("--graceful-timeout") + 1] == "30"
    assert arguments[arguments.index("--forwarded-allow-ips") + 1] == "*"
    assert arguments[arguments.index("--workers") + 1] == "3"


def test_images_are_named_by_digest():
    record = json.loads(text_of("docs/image-pins.json"))
    recorded = {entry["reference"] for entry in record["images"].values()}
    for name in ("compose.yaml", PRODUCTION):
        references = re.findall(r"^\s*(?:-\s*)?image:\s*(\S+)", text_of(name), re.MULTILINE)
        for reference in references:
            reference = reference.strip('"')
            if reference.startswith("${TRAVELBOOK_IMAGE"):
                continue
            assert DIGEST_REFERENCE.fullmatch(reference), (name, reference)
            assert reference in recorded, (name, reference)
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
        "POSTGRES_APP_PASSWORD": secrets.token_urlsafe(24),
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
    # web connects as the role of the application; migrate as the owner.
    assert environment["DATABASE_URL"].startswith("postgresql://travelbook_app:")
    assert values["POSTGRES_APP_PASSWORD"] in environment["DATABASE_URL"]
    assert services["migrate"]["environment"]["DATABASE_URL"].startswith("postgresql://travelbook:")
    assert values["POSTGRES_PASSWORD"] in services["migrate"]["environment"]["DATABASE_URL"]
    assert environment["ALLOWED_HOSTS"] == "travelbook.localhost,127.0.0.1"
    assert environment["MEDIA_ROOT_PRIVATE"] == "/app/private-media"
    assert environment["LLM_MODE"] == "offline"
    assert environment["RUNWARE_API_KEY"] == ""
    # Nothing else of the environment file reaches a container.
    for name in (
        "TRAVELBOOK_DOMAIN",
        "POSTGRES_PASSWORD",
        "POSTGRES_APP_PASSWORD",
        "DJANGO_DEBUG",
        "SIGNUP_MODE",
    ):
        assert name not in environment, name
    assert set(services["caddy"]["environment"]) == {
        "TRAVELBOOK_DOMAIN",
        "TRAVELBOOK_UPLOAD_MAX_BYTES",
    }
    assert services["caddy"]["environment"]["TRAVELBOOK_UPLOAD_MAX_BYTES"] == "256MiB"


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
    tracked = set()
    for line in git("ls-files", "--stage", "deploy/").splitlines():
        info, name = line.split("\t")
        tracked.add(name)
        if name.endswith(".sh") and name != "deploy/entrypoint.sh":
            assert info.split()[0] == "100755", name
    scripts = {f"deploy/{path.name}" for path in deployment_scripts()}
    # The script that makes the role of the application is executed by the
    # entrypoint of the database image and by the operator (docs/runbook.md,
    # step 4): it is in git, and executable like the rest.
    assert "deploy/postgres/init/01-app-role.sh" in tracked
    assert scripts <= tracked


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


def test_manage_sh_explains_itself_and_refuses_a_pipe(tmp_path):
    """Found by the review: --help exited 2 and nothing asked for a terminal,
    so an invitation code could land in a pipe or a log (review, L5). The
    scripts run through the harness stand-ins; help needs none of them."""
    environment, _calls, _volume = script_environment(tmp_path)
    helped = run_bash("deploy/manage.sh", "--help", environment=environment)
    assert helped.returncode == 0, helped.stderr
    assert "Usage" in helped.stderr
    empty = run_bash("deploy/manage.sh", environment=environment)
    assert empty.returncode == 2
    invited = run_bash("deploy/manage.sh", "createinvite", environment=environment)
    assert invited.returncode == 1, invited.stderr
    assert "terminal" in invited.stderr
    shelled = run_bash("deploy/manage.sh", "shell", environment=environment)
    assert shelled.returncode == 1, shelled.stderr
    assert "terminal" in shelled.stderr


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


def test_the_migration_check_accepts_a_migration_that_a_squash_replaced():
    """Found by the review: a database that recorded migrations before they
    were squashed looked newer than every image that carries the squash.
    The loader's replacements hold the squashed MIGRATIONS as values, and
    what each one replaces is counted as known (S9); the fake loader here has
    Django's structure."""
    spec = importlib.util.spec_from_file_location(
        "known_migrations", ROOT / "deploy/known_migrations.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    class SquashedMigration:
        def __init__(self):
            self.replaces = [
                ("accounts", "0002_old"),
                ("accounts", "0003_older"),
                ("zzz", "9999_replaced_elsewhere"),
            ]

    class Loader:
        def __init__(self):
            self.disk_migrations = {
                ("accounts", "0001_initial"),
                ("accounts", "0002_squashed_0002_0004"),
            }
            self.replacements = {
                ("accounts", "0002_squashed_0002_0004"): SquashedMigration(),
            }

    unknown = module.unknown_recorded(
        Loader(),
        [
            "accounts.0001_initial",
            "accounts.0002_old",
            "accounts.0003_older",
            "zzz.9999_replaced_elsewhere",
            "zzz.9998_never_made",
        ],
    )
    assert unknown == ["zzz.9998_never_made"]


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


def test_a_pack_with_a_broken_digest_refuses_and_keeps_the_set(tmp_path):
    """Found by the second review: the digest of the plaintext was read from
    a hasher that nobody had waited for, and a wrong or empty digest went
    into the header. The hasher is waited for and its answer must be a
    SHA-256, or the pack refuses and keeps the set (S8). The several-MiB
    round trip through the same pipeline is
    ``test_an_archive_well_above_the_pipe_buffer_round_trips``."""
    backups = tmp_path / "backups"
    backups.mkdir()
    phrase = tmp_path / "phrase"
    phrase.write_text("a passphrase made up for one test\n", encoding="utf-8")
    os.chmod(phrase, 0o600)
    subprocess.run([bash(), "-c", f'chmod 600 "{phrase.as_posix()}"'], check=True)
    environment = stand_in_path(
        tmp_path,
        {
            "python3": f'exec "{Path(sys.executable).as_posix()}" "$@"',
            "stat": STAT_OF_POSIX_HOST,
            # The first call is the hasher of the pipeline: its answer is what
            # the guard must refuse.
            "sha256sum": f"""
if [ -e "$SHAMARKER" ]; then exec "{SHA256SUM_OF_THIS_HOST}" "$@"; fi
: > "$SHAMARKER"
printf 'zzz  -\\n'
""",
        },
        {
            **os.environ,
            "LC_ALL": "C",
            "TRAVELBOOK_BACKUP_DIR": backups.as_posix(),
            "TRAVELBOOK_BACKUP_PASSPHRASE_FILE": phrase.as_posix(),
            "SHAMARKER": (tmp_path / "sha-marker").as_posix(),
        },
    )
    set_directory = backups / ".set-broken"
    set_directory.mkdir()
    (set_directory / "database.dump").write_bytes(os.urandom(1024))
    (set_directory / "media.tar").write_bytes(os.urandom(1024))
    (set_directory / "migrations.txt").write_bytes(b"accounts.0001_initial\n")
    (set_directory / "tables.txt").write_bytes(b"accounts_user 3\n")
    (set_directory / "media.sha256").write_bytes(b"0" * 64 + b"  ./a/b.png\n")
    (set_directory / "SHA256SUMS").write_bytes(
        "".join(
            f"{hashlib.sha256(data).hexdigest()}  {name}\n"
            for name, data in (
                (path.name, path.read_bytes()) for path in sorted(set_directory.iterdir())
            )
        ).encode()
    )
    (set_directory / "manifest.txt").write_bytes(b"created=20261208T130000Z\nimage=none\n")
    program = (
        POSIX_PATHS
        + PHRASE_600
        + """
source deploy/common.sh
encryption_options
set_directory="$(cd "$1" && pwd)"
backup_pack "$set_directory"
"""
    )
    result = run_bash("-c", program, "x", set_directory.as_posix(), environment=environment)
    assert result.returncode == 1, result.stderr
    assert "is not a SHA-256" in result.stderr
    assert set_directory.is_dir()
    assert not (backups / "travelbook-20261208T130000Z.tar.enc").exists()


# ---- A backup goes round, without Docker --------------------------------------


def test_an_archive_well_above_the_pipe_buffer_round_trips(tmp_path):
    """Found by the second review: the decrypting slice was a pipeline (tail
    into head into openssl) that died with SIGPIPE under ``pipefail`` once
    the archive grew past the pipe buffer (S2). The slice is one byte-exact
    ``dd``, and a set of two mebibytes goes round."""
    backups = tmp_path / "backups"
    backups.mkdir()
    phrase = tmp_path / "phrase"
    phrase.write_text("a passphrase made up for one test\n", encoding="utf-8")
    os.chmod(phrase, 0o600)
    subprocess.run([bash(), "-c", f'chmod 600 "{phrase.as_posix()}"'], check=True)
    environment = stand_in_path(
        tmp_path,
        {
            "python3": f'exec "{Path(sys.executable).as_posix()}" "$@"',
            "stat": STAT_OF_POSIX_HOST,
        },
        {
            **os.environ,
            "LC_ALL": "C",
            "TRAVELBOOK_BACKUP_DIR": backups.as_posix(),
            "TRAVELBOOK_BACKUP_PASSPHRASE_FILE": phrase.as_posix(),
        },
    )

    set_directory = backups / ".set-big"
    set_directory.mkdir()
    contents = {
        "database.dump": os.urandom(1048576),
        "media.tar": os.urandom(2097152),
        "migrations.txt": b"accounts.0001_initial\n",
        "tables.txt": b"accounts_user 3\n",
        "media.sha256": b"0" * 64 + b"  ./a/b.png\n",
    }
    for name, data in contents.items():
        (set_directory / name).write_bytes(data)
    sums = "".join(
        f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in contents.items()
    )
    (set_directory / "SHA256SUMS").write_bytes(sums.encode())
    (set_directory / "manifest.txt").write_bytes(b"created=20261208T120000Z\nimage=none\n")

    program = (
        POSIX_PATHS
        + PHRASE_600
        + """
source deploy/common.sh
encryption_options
set_directory="$(cd "$1" && pwd)"
archive="$(backup_pack "$set_directory")"
work="$(new_set_directory)"
backup_unpack "$archive" "$work"
(cd "$work" && sha256sum database.dump media.tar migrations.txt tables.txt media.sha256)
"""
    )
    result = run_bash("-c", program, "x", set_directory.as_posix(), environment=environment)
    assert result.returncode == 0, result.stderr
    listed = {
        name.lstrip("*"): digest
        for digest, name in (line.split() for line in result.stdout.splitlines())
    }
    assert listed == {name: hashlib.sha256(data).hexdigest() for name, data in contents.items()}
    archive = backups / "travelbook-20261208T120000Z.tar.enc"
    assert archive.stat().st_size > 2 * 1048576


# POSIX paths inside bash: a drive letter has a colon, which tar reads as a
# remote archive on a Windows development machine.
POSIX_PATHS = (
    'TRAVELBOOK_BACKUP_DIR="$(cd "$TRAVELBOOK_BACKUP_DIR" && pwd)"; export TRAVELBOOK_BACKUP_DIR\n'
)
PHRASE_600 = 'chmod 600 -- "$TRAVELBOOK_BACKUP_PASSPHRASE_FILE"\n'
OPEN = (
    POSIX_PATHS + PHRASE_600 + "source deploy/common.sh; encryption_options; "
    'work="$(new_set_directory)"; backup_unpack "$1" "$work"'
)
# The scripts ask ``stat -c %a`` whether a file of the deployment is private.
# On the NTFS mounts of a Windows development machine ``chmod`` writes no
# POSIX mode at all (every file answers 644), so the tests stand in for the
# ``stat`` of a POSIX host: STAT_MODE is what it answers, STAT_FAIL makes it
# fail the way a host without POSIX modes does. Everything else goes to the
# real stat: the size of an archive is read by the scripts as well. The real
# stat is the one of THIS host (ruling S16): Git Bash and the runner of CI
# name it differently, and /usr/bin is only where some of them keep it.
STAT_OF_THIS_HOST = shutil.which("stat") or "/usr/bin/stat"
# The scripts compare listings of files: "<sha256>  <path>", the format of
# ``find | LC_ALL=C sort | xargs sha256sum``. On a Linux host -- the server
# and the runner of CI -- that is exactly the format; on the MSYS of a
# Windows development machine ``sha256sum`` marks a binary read with a star
# before the name. The harness answers with the format of a Linux host
# (ruling Y8, which put the streaming listing next to the ``find`` ones).
SHA256SUM_OF_THIS_HOST = shutil.which("sha256sum") or "/usr/bin/sha256sum"
STAT_OF_POSIX_HOST = f"""
case "$*" in
    *-c\\ %a*)
        if [ "${{STAT_FAIL:-}}" = yes ]; then exit 1; fi
        printf '%s\\n' "${{STAT_MODE:-600}}"
        ;;
    *) exec "{STAT_OF_THIS_HOST}" "$@" ;;
esac"""
SHA256SUM_OF_POSIX_HOST = f"""
out="$(mktemp)"
"{SHA256SUM_OF_THIS_HOST}" "$@" > "$out"
status=$?
sed "s# \\*\\.#  .#" "$out"
rm -f -- "$out"
exit "$status"
"""


def test_a_backup_archive_is_encrypted_authenticated_and_refused_when_changed(tmp_path):
    """Ruling K5 on the whole archive: streamed into its cipher (the plaintext
    of the set never sits next to it), sealed with HMAC-SHA256, and a flipped
    bit -- with or without the sum next to it -- refused before anything is
    decrypted."""
    backups = tmp_path / "backups"
    backups.mkdir()
    phrase = tmp_path / "phrase"
    phrase.write_text("a passphrase made up for one test\n", encoding="utf-8")
    os.chmod(phrase, 0o600)
    subprocess.run([bash(), "-c", f'chmod 600 "{phrase.as_posix()}"'], check=True)
    environment = stand_in_path(
        tmp_path,
        {
            "python3": f'exec "{Path(sys.executable).as_posix()}" "$@"',
            "stat": STAT_OF_POSIX_HOST,
        },
        {
            **os.environ,
            "LC_ALL": "C",
            "TRAVELBOOK_BACKUP_DIR": backups.as_posix(),
            "TRAVELBOOK_BACKUP_PASSPHRASE_FILE": phrase.as_posix(),
        },
    )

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
        + PHRASE_600
        + """
source deploy/common.sh
encryption_options
set_directory="$(cd "$1" && pwd)"
archive="$(backup_pack "$set_directory")"
test ! -d "$set_directory" || exit 3
test -f "$archive.sha256" || exit 4
test -z "$(find "$TRAVELBOOK_BACKUP_DIR" -maxdepth 1 -name '*.plain' -o -name '*.tmp')" || exit 6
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
    sealed = archive.read_bytes()
    # Encrypted, not merely renamed: none of the content is in the archive.
    assert b"private content" not in sealed
    # The header names the archive for what it is, and the MAC is at the end.
    assert sealed.startswith(b"travelbook-backup encrypted v2")
    assert len(sealed) > 512 + 32

    # A flipped bit anywhere is refused before any decryption (ruling K5). The
    # sum next to the archive is the first refusal; the authentication is the
    # second, and it stands on its own when the sum was rewritten along.
    def flipped(source: bytes) -> bytes:
        changed = bytearray(source)
        changed[len(changed) // 2] ^= 0xFF
        return bytes(changed)

    elsewhere = tmp_path / "tampered"
    elsewhere.mkdir()
    (elsewhere / archive.name).write_bytes(flipped(sealed))
    (elsewhere / f"{archive.name}.sha256").write_bytes(
        (backups / f"{archive.name}.sha256").read_bytes()
    )
    tampered = run_bash(
        "-c", OPEN, "x", (elsewhere / archive.name).as_posix(), environment=environment
    )
    assert tampered.returncode == 1, tampered.stderr
    assert "does not match the sum next to it" in tampered.stderr

    # Without the sum next to it: refused, not warned.
    bare = tmp_path / "bare"
    bare.mkdir()
    (bare / archive.name).write_bytes(sealed)
    missing_sum = run_bash(
        "-c", OPEN, "x", (bare / archive.name).as_posix(), environment=environment
    )
    assert missing_sum.returncode == 1, missing_sum.stderr
    assert "has no sum next to it" in missing_sum.stderr

    # A sum that was rewritten along with the archive does not help: the
    # authentication code at the end of the archive refuses it, still before
    # anything is decrypted.
    (elsewhere / f"{archive.name}.sha256").write_bytes(
        hashlib.sha256(flipped(sealed)).hexdigest().encode() + b"  " + archive.name.encode() + b"\n"
    )
    forged_sum = run_bash(
        "-c", OPEN, "x", (elsewhere / archive.name).as_posix(), environment=environment
    )
    assert forged_sum.returncode == 1, forged_sum.stderr
    assert "does not match its authentication code" in forged_sum.stderr
    assert "cannot be decrypted" not in forged_sum.stderr

    # Another passphrase authenticates nothing: the refusal comes before any
    # decryption is tried.
    other = tmp_path / "other"
    other.write_text("another passphrase made up for one test\n", encoding="utf-8")
    os.chmod(other, 0o600)
    subprocess.run([bash(), "-c", f'chmod 600 "{other.as_posix()}"'], check=True)
    wrong = run_bash(
        "-c",
        OPEN,
        "x",
        archive.as_posix(),
        environment={**environment, "TRAVELBOOK_BACKUP_PASSPHRASE_FILE": other.as_posix()},
    )
    assert wrong.returncode == 1, wrong.stderr
    assert "does not match its authentication code" in wrong.stderr


def test_the_archive_is_listed_by_streaming_and_never_extracted(tmp_path):
    """Ruling Y8 (M4): the read-back of the media ran ``tar -xf`` of the
    whole archive into the scratch of the helper -- a tmpfs, RAM with no
    ceiling -- and grew with the largest set anybody ever packs. The listing
    is streamed now, member by member: the helper extracts nothing, holds one
    member in memory at a time, and answers the same lines as the listing of
    the live files."""
    environment, _calls, _volume = script_environment(tmp_path)
    media = tmp_path / "media"
    (media / "trips" / "b").mkdir(parents=True)
    (media / "trips" / "a.png").write_bytes(os.urandom(4096))
    (media / "trips" / "b" / "c.png").write_bytes(os.urandom(8192))
    live = (tmp_path / "live.sha256").as_posix()
    from_archive = (tmp_path / "from-archive.sha256").as_posix()
    program = f"""
source deploy/common.sh
media="$(cd "$1" && pwd)"
(cd "$media" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 -r sha256sum) > "{live}"
tar -C "$media" -cf - . | list_archive sha256:abc > "{from_archive}"
"""
    result = run_bash("-c", program, "x", media.as_posix(), environment=environment)
    assert result.returncode == 0, result.stderr
    # The same lines as the listing of the live files, in the same order.
    # sha256sum marks a binary read with a star before the name on some
    # platforms; the listing of the archive carries none.
    live_lines = Path(live).read_text(encoding="utf-8").splitlines()
    assert [line.replace(" *./", "  ./") for line in live_lines] == Path(from_archive).read_text(
        encoding="utf-8"
    ).splitlines()
    # The listing in the helper reads the archive as a stream: no member is
    # extracted, whatever the size of the set.
    assert "LIST_ARCHIVE" not in text_of("deploy/common.sh")
    streaming = text_of("deploy/media_listing.py")
    assert 'mode="r|"' in streaming
    assert "extractall" not in streaming and "mktemp" not in streaming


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
        timeout=420,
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
    subprocess.run([bash(), "-c", f'chmod 600 "{phrase.as_posix()}"'], check=True)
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
        POSIX_PATHS + PHRASE_600 + program,
        "x",
        work.as_posix(),
        media.as_posix(),
        environment=stand_in_path(
            tmp_path,
            {
                "python3": f'exec "{Path(sys.executable).as_posix()}" "$@"',
                "stat": STAT_OF_POSIX_HOST,
            },
            {
                **os.environ,
                "LC_ALL": "C",
                "TRAVELBOOK_BACKUP_DIR": backups.as_posix(),
                "TRAVELBOOK_BACKUP_PASSPHRASE_FILE": phrase.as_posix(),
                "SMOKE_TABLES": (work / "tables.txt").as_posix(),
            },
        ),
    )
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert len(lines) == 1, result.stdout
    assert lines[0].endswith(f"/backups/{name}"), lines[0]
    assert (backups / name).is_file()
    assert (backups / f"{name}.sha256").is_file()
    assert not work.exists()


def test_a_failing_finalize_of_a_standalone_backup_is_refused_and_named(tmp_path):
    """Ruled by the second round and repeated by Y5: the standalone
    ``deploy/backup.sh --finalize`` refuses a set it cannot seal, names what
    failed and keeps the set for a later ``--finalize`` -- nothing is removed
    and no empty archive comes back as a success."""
    environment, _calls, _volume = script_environment(tmp_path)
    backups = tmp_path / "backups"
    backups.mkdir(exist_ok=True)
    work = backups / ".set-final"
    work.mkdir()
    (work / "database.dump").write_bytes(os.urandom(64))
    # Not a tar: the read-back of the seal fails, and with it the finalize.
    (work / "media.tar").write_bytes(b"this is not an archive of a set")
    (work / "migrations.txt").write_bytes(b"accounts.0001_initial\n")
    (work / "tables.txt").write_bytes(b"accounts_user 3\n")
    (work / "manifest.txt").write_bytes(b"created=20261209T120000Z\nimage=none\n")
    result = run_bash(
        "deploy/backup.sh",
        "--finalize",
        msys_path(work),
        "--no-copy",
        environment=environment,
        timeout=420,
    )
    assert result.returncode == 1, result.stderr
    assert "cannot be read back" in result.stderr
    assert "the captured set was kept" in result.stderr
    assert "--finalize" in result.stderr
    assert work.is_dir()
    assert not list(backups.glob("*.tar.enc")), "an archive came back from a failed seal"


def lines_with(calls: list[str], needle: str) -> list[int]:
    return [index for index, line in enumerate(calls) if needle in line]


def test_a_restore_runs_the_counts_before_the_migrations_and_checks_them_after(tmp_path):
    """Ruling K3, on the whole restore: right after the swap the restored
    database is the backup exactly; then the migrations run, ``migrate
    --check`` passes, and every domain table of the backup is still there with
    at least its rows. The broker is emptied only when the swap succeeded, and
    the displaced state goes only after the checks."""
    archive, counts = make_archive(tmp_path, BACKUP_COUNTS)
    environment, _calls, _volume = script_environment(tmp_path, COUNTS_FILE=counts.as_posix())
    result = run_bash(
        "deploy/restore.sh",
        msys_path(archive),
        "--yes",
        "--skip-safety-backup",
        "--skip-https-check",
        environment=environment,
        timeout=420,
    )
    assert result.returncode == 0, result.stderr
    assert "restore done" in result.stderr
    with open(environment["CALL_LOG"], encoding="utf-8") as handle:
        calls = handle.read().splitlines()
    counts_at = lines_with(calls, "SELECT table_name")
    restores = [
        index
        for index, line in enumerate(calls)
        if " pg_restore " in line and " --dbname travelbook " in line
    ]
    assert len(counts_at) == 3, calls
    assert len(restores) == 1, calls
    live_migrate = [
        index
        for index, line in enumerate(calls)
        if " run " in line and line.rstrip().endswith(" -T migrate")
    ]
    checks = lines_with(calls, " migrate --check")
    assert len(live_migrate) == 1 and len(checks) == 1, calls
    # counts: scratch, live before the migrations, live after them
    assert restores[0] < counts_at[1] < live_migrate[0] < checks[0] < counts_at[2]
    flushes = lines_with(calls, "FLUSHALL")
    assert flushes and flushes[0] > restores[0], calls
    drops = lines_with(calls, "DROP DATABASE travelbook_displaced_")
    assert drops and drops[0] > lines_with(calls, " up ")[0], calls
    removed = lines_with(calls, "-rf -- /restore/.displaced-")
    assert removed, calls


def test_an_older_backup_restores_onto_a_newer_release(tmp_path):
    """Found by the review: the comparison counted every table, and the rows
    the migrations add to Django's bookkeeping failed every restore of an
    older backup onto a newer release. The bookkeeping may grow (H2, K3)."""
    archive, counts = make_archive(tmp_path, BACKUP_COUNTS)
    grown = tmp_path / "grown.txt"
    grown.write_text(
        "accounts_user 3\nauth_permission 12\ndjango_content_type 8\n"
        "django_migrations 8\ntrips_trip 1\n",
        encoding="utf-8",
        newline="\n",
    )
    environment, _calls, _volume = script_environment(
        tmp_path, COUNTS_FILE=counts.as_posix(), COUNTS_AFTER=grown.as_posix()
    )
    result = run_bash(
        "deploy/restore.sh",
        msys_path(archive),
        "--yes",
        "--skip-safety-backup",
        "--skip-https-check",
        environment=environment,
        timeout=420,
    )
    assert result.returncode == 0, result.stderr


def test_a_restore_refuses_when_a_domain_table_lost_rows(tmp_path):
    """The other direction of the same guard: a domain table of the backup
    that lost rows is refused after the migrations."""
    archive, counts = make_archive(tmp_path, BACKUP_COUNTS)
    emptied = tmp_path / "emptied.txt"
    emptied.write_text(
        "accounts_user 3\nauth_permission 9\ndjango_content_type 7\n"
        "django_migrations 5\ntrips_trip 0\n",
        encoding="utf-8",
        newline="\n",
    )
    environment, _calls, _volume = script_environment(
        tmp_path, COUNTS_FILE=counts.as_posix(), COUNTS_AFTER=emptied.as_posix()
    )
    result = run_bash(
        "deploy/restore.sh",
        msys_path(archive),
        "--yes",
        "--skip-safety-backup",
        "--skip-https-check",
        environment=environment,
        timeout=420,
    )
    assert result.returncode == 1, result.stderr
    assert "trips_trip lost rows: 0 of 1" in result.stderr
    assert "the stack does not answer" not in result.stderr


def test_a_failed_swap_names_what_is_kept_and_starts_nothing(tmp_path):
    """Found by the review: a failed ``pg_restore`` was followed by a failed
    ``DROP DATABASE`` that hid the displaced database, the message said
    nothing was replaced, and web and worker were started on the half-restored
    database after the broker had been emptied. Now nothing is started, the
    displaced database is named, and the broker keeps its messages (H6)."""
    archive, counts = make_archive(tmp_path, BACKUP_COUNTS)
    environment, _calls, _volume = script_environment(
        tmp_path, COUNTS_FILE=counts.as_posix(), LIVE_RESTORE_RC="1", DROP_RC="1"
    )
    result = run_bash(
        "deploy/restore.sh",
        msys_path(archive),
        "--yes",
        "--skip-safety-backup",
        "--skip-https-check",
        environment=environment,
        timeout=420,
    )
    assert result.returncode == 1, result.stderr
    assert "the database could not be restored" in result.stderr
    assert "travelbook_displaced_" in result.stderr
    assert "web and worker stay stopped" in result.stderr
    calls = docker_calls(Path(environment["CALL_LOG"]))
    assert not [line for line in calls if " up " in line], calls
    assert not [line for line in calls if "FLUSHALL" in line], calls
    assert not [line for line in calls if "redis-cli" in line], calls


def test_a_failed_broker_flush_starts_nothing_and_names_what_is_kept(tmp_path):
    """Ruling Y6 (M2): the broker is emptied only after the database swap
    succeeded -- and a flush that fails is a failure on a half-restored
    state. The phase ``swapped`` is set when the swap is in, so the flush
    fails into it: the displaced database is named, and nothing is started on
    the database of the backup under the files of before."""
    archive, counts = make_archive(tmp_path, BACKUP_COUNTS)
    environment, _calls, _volume = script_environment(
        tmp_path, COUNTS_FILE=counts.as_posix(), FLUSHALL_RC="1"
    )
    result = run_bash(
        "deploy/restore.sh",
        msys_path(archive),
        "--yes",
        "--skip-safety-backup",
        "--skip-https-check",
        environment=environment,
        timeout=420,
    )
    assert result.returncode == 1, result.stderr
    assert "web and worker stay stopped" in result.stderr
    assert "travelbook_displaced_" in result.stderr
    calls = docker_calls(Path(environment["CALL_LOG"]))
    assert not [line for line in calls if " up " in line], calls
    assert not [line for line in calls if " restart " in line], calls
    # The flush was asked, after the swap: the failure is about the state
    # that was already replaced.
    flushes = lines_with(calls, "FLUSHALL")
    restores = [
        index
        for index, line in enumerate(calls)
        if " pg_restore " in line and "--exit-on-error" in line
    ]
    assert flushes and restores and flushes[0] > restores[0], calls


def test_a_verify_only_restore_touches_nothing_of_the_volume(tmp_path):
    """Found by the review: the EXIT trap mounted the live volume read-write
    to clean a directory that a --verify-only run never created (M7)."""
    archive, counts = make_archive(tmp_path, BACKUP_COUNTS)
    environment, _calls, _volume = script_environment(tmp_path, COUNTS_FILE=counts.as_posix())
    result = run_bash(
        "deploy/restore.sh", msys_path(archive), "--verify-only", environment=environment
    )
    assert result.returncode == 0, result.stderr
    assert "Nothing was changed" in result.stderr
    calls = docker_calls(Path(environment["CALL_LOG"]))
    assert not [line for line in calls if "rm -rf" in line], calls
    assert not [line for line in calls if " stop " in line], calls
    assert not [line for line in calls if " up " in line], calls


def test_an_interrupted_backup_restarts_the_application(tmp_path):
    """Found by the review: the flag that says the application was stopped was
    set only after the stop returned, and an interruption in the worker's
    graceful stop (up to five minutes) left web down (M7). ``--no-copy``
    waives the target on purpose, so the run reaches the capture (ruling Y1)."""
    environment, _calls, _volume = script_environment(tmp_path, STOP_RC="145")
    result = run_bash("deploy/backup.sh", "--no-copy", environment=environment)
    assert result.returncode == 1, result.stderr
    assert "starting web and worker again" in result.stderr
    calls = docker_calls(Path(environment["CALL_LOG"]))
    assert [line for line in calls if " up " in line], calls


def test_an_interrupted_capture_leaves_the_start_to_the_caller(tmp_path):
    """``--capture-only`` stays stopped on purpose: deploy.sh, its caller,
    starts the application again (M7)."""
    environment, _calls, _volume = script_environment(tmp_path, STOP_RC="145")
    result = run_bash("deploy/backup.sh", "--capture-only", environment=environment)
    assert result.returncode == 1, result.stderr
    calls = docker_calls(Path(environment["CALL_LOG"]))
    assert not [line for line in calls if " up " in line], calls


def deploy_environment(tmp_path: Path, **extra):
    """Everything deploy.sh reads: a recorded release, web running on another
    image, postgres up, and a volume with one file for the capture."""
    environment, calls, volume = script_environment(tmp_path, **extra)
    (volume / "trips").mkdir()
    (volume / "trips" / "a.png").write_bytes(b"the content of one photo")
    return environment, calls


def test_a_release_that_cannot_stop_the_application_changes_nothing(tmp_path):
    """Ruling Y5 (M1): the capture runs under ``if !``, where ``set -e`` and
    the ERR trap are off, and its steps asked nobody -- a stop that failed was
    followed by a full reading and a release. Every step is asked now: a stop
    that fails ends the capture, the release stops here, nothing was started
    and the half-read set is gone."""
    environment, _calls = deploy_environment(tmp_path, STOP_RC="1")
    result = run_bash(
        "deploy/deploy.sh", "sha256:" + "d" * 64, "--skip-https-check", environment=environment
    )
    assert result.returncode == 1, result.stderr
    assert "nothing was changed" in result.stderr
    calls = docker_calls(Path(environment["CALL_LOG"]))
    # The one start is the way back: the capture had stopped web and worker,
    # and the EXIT trap starts them again on the image from before. The
    # release itself started nothing (ruling Y5).
    ups = [line for line in calls if " up " in line]
    assert len(ups) == 1, calls
    assert "starting the application again" in result.stderr
    assert not list((tmp_path / "backups").glob(".set-*")), "the half-read set stayed behind"


def test_an_interrupted_release_restarts_the_application(tmp_path):
    """Found by the review: while the stack took minutes to start, the flag
    said the application was not stopped; a dropped SSH line in that window
    left the site down. The EXIT trap starts it again on the image from
    before (M7)."""
    environment, _calls = deploy_environment(
        tmp_path,
        COUNTS_FILE=(tmp_path / "counts.txt").as_posix(),
        UP_KILL_ONCE="yes",
        UP_KILLED=(tmp_path / "up-killed").as_posix(),
    )
    (tmp_path / "counts.txt").write_text(BACKUP_COUNTS, encoding="utf-8", newline="\n")
    result = run_bash(
        "deploy/deploy.sh", "sha256:" + "d" * 64, "--skip-https-check", environment=environment
    )
    assert result.returncode != 0, result.stderr
    assert "starting the application again on sha256:" in result.stderr
    ups = [line for line in docker_calls(Path(environment["CALL_LOG"])) if " up " in line]
    assert len(ups) >= 2, ups  # the interrupted start and the way back


def test_a_failed_release_names_the_real_next_step(tmp_path):
    """Found by the review: when the previous release does not answer either,
    the message named an archive that did not exist yet; the next step is
    sealing the kept set, then restoring it (H7)."""
    environment, _calls = deploy_environment(
        tmp_path,
        COUNTS_FILE=(tmp_path / "counts.txt").as_posix(),
        UP_RC="1",
    )
    (tmp_path / "counts.txt").write_text(BACKUP_COUNTS, encoding="utf-8", newline="\n")
    result = run_bash(
        "deploy/deploy.sh", "sha256:" + "d" * 64, "--skip-https-check", environment=environment
    )
    assert result.returncode == 1, result.stderr
    assert "unsealed" in result.stderr
    assert "deploy/backup.sh --finalize" in result.stderr and "--no-copy" in result.stderr
    assert "deploy/restore.sh" in result.stderr
    assert not [line for line in result.stderr.splitlines() if "restore.sh <archive>" in line]


def test_a_failed_release_names_the_service_that_died_and_its_last_lines(tmp_path):
    """Ruling N3 (the fifth run of the smoke): web came up healthy and the
    worker died on the read-only root, ``compose up --wait`` failed, and the
    verdict was only "there is no previous release to return to ... to see
    why" -- an operator had to guess between "web is fine" and "the worker
    crashed". The verdict names the service that did not stay up, and its
    last lines are printed under its name."""
    environment, _calls = deploy_environment(
        tmp_path,
        COUNTS_FILE=(tmp_path / "counts.txt").as_posix(),
        UP_RC="1",
        NOT_UP="worker",
    )
    (tmp_path / "counts.txt").write_text(BACKUP_COUNTS, encoding="utf-8", newline="\n")
    # The first release of a host: no previous one to return to -- the state
    # the smoke job was in when the worker died.
    (tmp_path / "state" / "current").write_text("", encoding="utf-8", newline="\n")
    result = run_bash(
        "deploy/deploy.sh", "sha256:" + "d" * 64, "--skip-https-check", environment=environment
    )
    assert result.returncode == 1, result.stderr
    assert "no previous release to return to: worker did not stay up" in result.stderr
    assert "the worker service did not stay up; its last lines:" in result.stderr
    # The services that stayed up are not named: the operator must not have
    # to check web when it is web that answers.
    assert "web did not stay up" not in result.stderr
    assert "migrate did not stay up" not in result.stderr
    calls = docker_calls(Path(environment["CALL_LOG"]))
    assert [line for line in calls if " logs " in line and line.rstrip().endswith(" worker")], calls


# ---- The records of the releases and the rollback -------------------------------

RELEASE_A = "sha256:" + "a" * 64
RELEASE_B = "sha256:" + "b" * 64


def record_of(image: str) -> str:
    return f"IMAGE={image}\nIMAGE_ID={image}\nREVISION=none\nBACKUP=none\nMIGRATIONS=none\n"


def test_redeploying_the_current_digest_keeps_the_way_back(tmp_path):
    """Deploying the current digest again is how the environment file is
    reloaded (docs/runbook.md). A -> B -> B must keep A as ``previous``:
    the second deploy of B used to write B into ``previous`` and the rollback
    refused (H5)."""
    environment, _calls, _volume = script_environment(tmp_path)
    state = tmp_path / "state"
    program = """
source deploy/common.sh
state_init
printf '%s\\n' "$1" > "$TRAVELBOOK_STATE_DIR/current"
promote_release "$1" "$1" none none none "$3" "$(cat "$4")"
printf 'previous=%s\\ncurrent=%s\\n' "$(state_read previous IMAGE)" "$(state_read current IMAGE)"
"""
    # A -> B
    (state / "current.record").write_text(record_of(RELEASE_A), encoding="utf-8")
    first = run_bash(
        "-c",
        program,
        "x",
        RELEASE_B,
        RELEASE_B,
        RELEASE_A,
        msys_path(state / "current.record"),
        environment=environment,
        timeout=420,
    )
    assert first.returncode == 0, first.stderr
    assert "previous=sha256:" + "a" * 64 in first.stdout, first.stdout
    # B -> B: the release is deployed again, the way back stays A
    (state / "current.record").write_text(record_of(RELEASE_B), encoding="utf-8")
    second = run_bash(
        "-c",
        program,
        "x",
        RELEASE_B,
        RELEASE_B,
        RELEASE_B,
        msys_path(state / "current.record"),
        environment=environment,
        timeout=420,
    )
    assert second.returncode == 0, second.stderr
    assert "previous=sha256:" + "a" * 64 in second.stdout, second.stdout
    assert "current=sha256:" + "b" * 64 in second.stdout


def rollback_environment(tmp_path: Path, **extra):
    """The state after A -> B -> B: current is B, previous is A."""
    environment, calls, _volume = script_environment(tmp_path, **extra)
    state = tmp_path / "state"
    (state / "current").write_text(record_of(RELEASE_B), encoding="utf-8")
    (state / "previous").write_text(record_of(RELEASE_A), encoding="utf-8")
    return environment, calls, state


def test_the_rollback_after_a_redeploy_brings_the_release_before_back(tmp_path):
    """A -> B -> B, then the rollback without arguments: B goes back to A,
    from the record that deploy.sh kept (H5)."""
    environment, _calls, state = rollback_environment(tmp_path)
    result = run_bash("deploy/rollback.sh", "--skip-https-check", environment=environment)
    assert result.returncode == 0, result.stderr
    assert "rollback done" in result.stderr
    assert (state / "current").read_text(encoding="utf-8").startswith(f"IMAGE={RELEASE_A}\n")
    assert (state / "previous").read_text(encoding="utf-8").startswith(f"IMAGE={RELEASE_B}\n")


def test_the_rollback_refuses_an_image_that_misses_a_migration_of_the_database(tmp_path):
    """The guard of the rollback compares what the database records as applied
    with the target image in the image itself; the record of a release says
    nothing any more. The refusal happens before anything is started, and
    --allow-newer-schema is the one way past it (H5)."""
    environment, calls, state = rollback_environment(
        tmp_path, UNKNOWN_MIGRATION="accounts.9999_added_by_a_newer_release"
    )
    refused = run_bash("deploy/rollback.sh", "--skip-https-check", environment=environment)
    assert refused.returncode == 1, refused.stderr
    assert "rollback refused" in refused.stderr
    assert "accounts.9999_added_by_a_newer_release" in refused.stderr
    assert not [line for line in docker_calls(calls) if " up " in line]
    assert (state / "current").read_text(encoding="utf-8").startswith(f"IMAGE={RELEASE_B}\n")
    allowed = run_bash(
        "deploy/rollback.sh", "--allow-newer-schema", "--skip-https-check", environment=environment
    )
    assert allowed.returncode == 0, allowed.stderr
    assert "continuing because --allow-newer-schema was given" in allowed.stderr
    assert (state / "current").read_text(encoding="utf-8").startswith(f"IMAGE={RELEASE_A}\n")


# ---- The backup is authenticated and copied off the host ------------------------


def test_the_authenticator_seals_an_archive_and_reads_a_passphrase_line(tmp_path):
    """deploy/backup_crypto.py: the MAC covers everything but the bytes it
    travels in, the key comes from the first line of the passphrase file (what
    OpenSSL reads from ``-pass file:``), and a changed byte is refused."""
    data = tmp_path / "data.bin"
    data.write_bytes(os.urandom(2048))
    phrase = tmp_path / "phrase"
    phrase.write_text("first line of the passphrase\nsecond line, never read\n", encoding="utf-8")
    arguments = ["--pass-file", str(phrase), "--salt-hex", "ab" * 16]

    def crypto(*arguments):
        result = subprocess.run(
            [sys.executable, "deploy/backup_crypto.py", *arguments],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
        )
        return result

    sealed = data.with_suffix(".sealed")
    sealed.write_bytes(data.read_bytes())
    first = crypto("mac", str(data), *arguments)
    assert first.returncode == 0, first.stderr
    again = crypto("mac", str(data), *arguments)
    assert again.stdout == first.stdout  # deterministic
    # The second line of the passphrase file plays no part.
    short = tmp_path / "short-phrase"
    short.write_text("first line of the passphrase", encoding="utf-8")
    same = crypto("mac", str(data), "--pass-file", str(short), "--salt-hex", "ab" * 16)
    assert same.stdout == first.stdout
    appended = crypto("append-mac", str(sealed), *arguments)
    assert appended.returncode == 0, appended.stderr
    assert sealed.stat().st_size == data.stat().st_size + 32
    verified = crypto("verify", str(sealed), *arguments)
    assert verified.returncode == 0, verified.stderr
    # The MAC in the file is the MAC of everything but itself: over the whole
    # plain archive, and over the sealed one with its MAC left out.
    over_data = crypto("mac", str(data), *arguments, "--skip-last", "0")
    over_sealed = crypto("mac", str(sealed), *arguments)  # default: skip the MAC
    assert over_data.returncode == 0 and over_sealed.returncode == 0
    assert over_sealed.stdout == over_data.stdout
    changed = bytearray(sealed.read_bytes())
    changed[len(changed) // 2] ^= 0xFF
    sealed.write_bytes(bytes(changed))
    refused = crypto("verify", str(sealed), *arguments)
    assert refused.returncode == 1, refused.stderr
    assert "does not match its authentication code" in refused.stderr
    # An archive shorter than its MAC is refused before any comparison, with
    # a named message and no traceback; the MAC of an empty archive goes
    # round (S7).
    short = tmp_path / "short.bin"
    short.write_bytes(os.urandom(10))
    refused_short = crypto("verify", str(short), *arguments)
    assert refused_short.returncode == 1, refused_short.stderr
    assert "smaller than" in refused_short.stderr
    assert "Traceback" not in refused_short.stderr
    empty = tmp_path / "empty.bin"
    empty.write_bytes(b"")
    assert crypto("append-mac", str(empty), *arguments).returncode == 0
    assert empty.stat().st_size == 32
    assert crypto("verify", str(empty), *arguments).returncode == 0


RSYNC = r"""
printf '%s\n' "$*" >> "$RSYNC_LOG"
if [ "${RSYNC_REFUSE:-}" = yes ]; then exit 1; fi
dry=no
while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) dry=yes ;;
        --) shift; break ;;
    esac
    shift
done
if [ "$dry" = yes ]; then exit 0; fi
dest="${*: -1}"
while [ $# -gt 1 ]; do
    case "$dest" in
        *:*) ;;
        *) cp -- "$1" "$dest/" ;;
    esac
    shift
done
exit 0
"""


def test_a_backup_without_a_target_is_refused_and_one_with_a_target_is_copied(tmp_path):
    """Found by the review: a backup with no target exited 0 and stayed on the
    host, and the copy over SSH waited for an unknown host key. A run without
    a target is refused now, `--no-copy` stays the way to say it on purpose,
    and the copy over SSH runs without a terminal (M9)."""
    archive, _counts = make_archive(tmp_path, BACKUP_COUNTS)
    environment, _calls, _volume = script_environment(tmp_path)
    environment["RSYNC_LOG"] = (tmp_path / "rsync.log").as_posix()
    environment["PATH"] = stand_in_path(tmp_path, {"rsync": RSYNC}, {"PATH": environment["PATH"]})[
        "PATH"
    ]
    without = run_bash("deploy/backup.sh", environment=environment, timeout=420)
    assert without.returncode == 1, without.stderr
    assert "TRAVELBOOK_BACKUP_TARGET is not set" in without.stderr
    on_purpose = run_bash("deploy/backup.sh", "--no-copy", environment=environment, timeout=420)
    assert on_purpose.returncode == 0, on_purpose.stderr
    assert "not copied off the host on this run" in on_purpose.stderr
    assert archive.is_file() and archive.with_name(archive.name + ".sha256").is_file()

    target = tmp_path / "off-host"
    target.mkdir()
    copied = run_bash(
        "deploy/backup.sh",
        environment={**environment, "TRAVELBOOK_BACKUP_TARGET": msys_path(target)},
        timeout=420,
    )
    assert copied.returncode == 0, copied.stderr
    # The run packs its own archive under the time of its capture.
    copied_over = sorted(p.name for p in target.iterdir())
    assert len(copied_over) == 2 and copied_over[1] == copied_over[0] + ".sha256", copied_over
    assert copied_over[0].startswith("travelbook-")
    remote = run_bash(
        "deploy/backup.sh",
        environment={
            **environment,
            "TRAVELBOOK_BACKUP_TARGET": "operator@backup.example:travelbook/",
        },
        timeout=420,
    )
    assert remote.returncode == 0, remote.stderr
    rsync_log = Path(environment["RSYNC_LOG"]).read_text(encoding="utf-8")
    assert (
        "--rsh=ssh -o BatchMode=yes -o ConnectTimeout=30 -o StrictHostKeyChecking=yes" in rsync_log
    )
    refused_copy = run_bash(
        "deploy/backup.sh",
        environment={
            **environment,
            "TRAVELBOOK_BACKUP_TARGET": msys_path(target),
            "RSYNC_REFUSE": "yes",
        },
        timeout=420,
    )
    assert refused_copy.returncode == 1, refused_copy.stderr
    assert "could not be copied" in refused_copy.stderr


def test_a_backup_never_reuses_a_name_and_refuses_before_it_stops(tmp_path):
    """Ruling Y1 (the red ``test`` job of CI): two backups in one second made
    two sets under one name, and the second failed at the pack -- after it had
    stopped web and worker. A name is never reused: a set whose name is taken
    packs under the next free one, and a refusal the code can foresee (no
    target off the host, copy not waived) comes before the stop. The stamp of
    the capture is fixed by a stand-in for ``date``, so the collision is
    forced and not raced against the clock."""
    environment, _calls, _volume = script_environment(tmp_path)
    backups = tmp_path / "backups"
    backups.mkdir(exist_ok=True)
    prepared = backups / "travelbook-20261209T121958Z.tar.enc"
    prepared.write_bytes(os.urandom(256))
    date_stand_in = f"""
stamp="${{FAKE_STAMP:-20261209T121958Z}}"
if [ "$*" = "-u +%Y%m%dT%H%M%SZ" ]; then printf '%s\\n' "$stamp"; exit 0; fi
exec "{shutil.which("date") or "/usr/bin/date"}" "$@"
"""
    environment = stand_in_path(
        tmp_path, {"date": date_stand_in}, {**environment, "REAL_DATE": shutil.which("date")}
    )

    refused = run_bash("deploy/backup.sh", environment=environment, timeout=420)
    assert refused.returncode == 1, refused.stderr
    assert "TRAVELBOOK_BACKUP_TARGET is not set" in refused.stderr
    # The refusal came before the stop: the code could see that this run could
    # never copy anywhere, and no web or worker was stopped for it.
    calls = docker_calls(Path(environment["CALL_LOG"]))
    assert not [line for line in calls if " stop " in line], calls

    sealed = run_bash("deploy/backup.sh", "--no-copy", environment=environment, timeout=420)
    assert sealed.returncode == 0, sealed.stderr
    # The path the script prints takes the form of the shell; the files are
    # asked of the directory of the test.
    printed = sealed.stdout.strip().splitlines()[-1]
    assert printed.endswith("/backups/travelbook-20261209T121958Z-2.tar.enc"), printed
    archive = backups / "travelbook-20261209T121958Z-2.tar.enc"
    assert archive.is_file() and archive.with_name(archive.name + ".sha256").is_file()
    assert prepared.is_file()
    # Both sets got their own name, and the set was sealed and removed.
    names = sorted(path.name for path in backups.glob("*.tar.enc"))
    assert names == [
        "travelbook-20261209T121958Z-2.tar.enc",
        "travelbook-20261209T121958Z.tar.enc",
    ], names
    assert not list(backups.glob(".set-*")), "the sealed set stayed behind"
    calls = docker_calls(Path(environment["CALL_LOG"]))
    assert [line for line in calls if " stop " in line], calls


def test_the_operator_settings_are_read_but_do_not_override_the_caller(tmp_path):
    """Found by the review: a manual backup ignored operator.env and stayed on
    the host without anybody deciding so. The file is read by a manual run the
    way the systemd units read it; what the caller exports wins (M8)."""
    operator = tmp_path / "operator.env"
    operator.write_text(
        "# the settings of one operator\n"
        "TRAVELBOOK_BACKUP_KEEP_DAYS=3\n"
        'TRAVELBOOK_BACKUP_TARGET="/var/backups/off-host"\n'
        "lowercase_name=nothing\n",
        encoding="utf-8",
        newline="\n",
    )
    environment, _calls, _volume = script_environment(
        tmp_path, TRAVELBOOK_OPERATOR_FILE=operator.as_posix()
    )
    program = """
source deploy/common.sh
printf '%s|%s\\n' "$TRAVELBOOK_BACKUP_KEEP_DAYS" "$TRAVELBOOK_BACKUP_TARGET"
"""
    from_file = run_bash("-c", program, environment=environment)
    assert from_file.returncode == 0, from_file.stderr
    assert from_file.stdout == "3|/var/backups/off-host\n", from_file.stdout
    from_caller = run_bash(
        "-c",
        program,
        environment={**environment, "TRAVELBOOK_BACKUP_KEEP_DAYS": "9"},
    )
    assert from_caller.stdout == "9|/var/backups/off-host\n", from_caller.stdout


def test_the_operator_file_takes_only_settings_names_and_plain_values(tmp_path):
    """Found by the second review (S10): a name outside the deployment's
    shape was taken as read, a value with a backquote or a dollar would be
    evaluated by a shell later, and a file writable by others went unnoticed.
    All three are refused now, and every name the file can hold is tried, so
    that a reader that passes one silently can fail (rulings Y10 and L2).
    The mode is asked of the stat stand-in: the file system of a Windows
    development machine has no POSIX modes."""
    operator = tmp_path / "operator.env"
    environment, _calls, _volume = script_environment(
        tmp_path, TRAVELBOOK_OPERATOR_FILE=operator.as_posix()
    )
    # The mode of the operator file is what this test sets, one file at a
    # time; everything else is private to its owner.
    stat_with_modes = f"""
case "$*" in
    *-c\\ %a*)
        case "${{3:-}}" in
            "$OPERATOR_FILE_FOR_STAT") printf '%s\\n' "$OPERATOR_MODE" ;;
            *) printf '600\\n' ;;
        esac ;;
    *) exec "{STAT_OF_THIS_HOST}" "$@" ;;
esac
"""
    environment = stand_in_path(
        tmp_path,
        {"stat": stat_with_modes},
        {**environment, "OPERATOR_FILE_FOR_STAT": operator.as_posix(), "OPERATOR_MODE": "644"},
    )
    program = "source deploy/common.sh; printf '%s\\n' \"${TRAVELBOOK_BACKUP_KEEP_DAYS-UNSET}\"\n"

    def write(lines: str) -> None:
        operator.write_text(lines, encoding="utf-8", newline="\n")

    write("OTHER_NAME=nothing\nlowercase=nothing\nTRAVELBOOK_BACKUP_KEEP_DAYS=3\n")
    kept = run_bash("-c", program, environment=environment)
    assert kept.returncode == 0, kept.stderr
    assert kept.stdout == "3\n"
    # Every name the file can hold is tried (rulings Y10 and L2): a name that
    # only looks like one of the deployment is refused, with the name in the
    # message -- never taken as read, never silently ignored as a comment.
    for refused_line in (
        "TRAVELBOOK_=nothing",
        "TRAVELBOOK_lower=nothing",
        "TRAVELBOOK_Bad-Name=nothing",
        "TRAVELBOOK_BA.D=nothing",
    ):
        write(refused_line + "\n")
        refused = run_bash("-c", program, environment=environment)
        assert refused.returncode == 1, (refused_line, refused.stderr)
        assert "is not a name of this deployment" in refused.stderr
        assert refused_line.split("=")[0] in refused.stderr, refused.stderr
    write("TRAVELBOOK_BACKUP_TARGET=`rm -rf /`\nTRAVELBOOK_BACKUP_KEEP_DAYS=3\n")
    evaluated = run_bash("-c", program, environment=environment)
    assert evaluated.returncode == 1, evaluated.stderr
    assert "backquote or a dollar" in evaluated.stderr
    write("TRAVELBOOK_BACKUP_TARGET=$(nothing)\n")
    substituted = run_bash("-c", program, environment=environment)
    assert substituted.returncode == 1, substituted.stderr
    assert "backquote or a dollar" in substituted.stderr
    writable = run_bash("-c", program, environment={**environment, "OPERATOR_MODE": "666"})
    assert writable.returncode == 1, writable.stderr
    assert "writable by more than its owner" in writable.stderr
    accepted = run_bash("-c", program, environment={**environment, "OPERATOR_MODE": "644"})
    assert "writable by more than its owner" not in accepted.stderr


def test_a_file_of_the_deployment_that_others_can_read_is_refused(tmp_path):
    """Found by the review: the mode of the environment file was never
    checked, and the passphrase file only got a warning. Both are refused
    now (M8). The mode is asked of the stat stand-in: the file system of a
    Windows development machine has no POSIX modes (the production-smoke job
    proves the real one on a Linux runner)."""
    environment, _calls, _volume = script_environment(tmp_path)
    stat_with_mode = f"""
case "$*" in
    *-c\\ %a*)
        if [ "${{STAT_FAIL:-}}" = yes ]; then exit 1; fi
        case "${{3:-}}" in
            "${{STAT_MODE_644_PATH:-}}") printf '644\\n' ;;
            *) printf '600\\n' ;;
        esac ;;
    *) exec "{STAT_OF_THIS_HOST}" "$@" ;;
esac
"""
    environment = stand_in_path(tmp_path, {"stat": stat_with_mode}, environment)
    env_file = environment["TRAVELBOOK_ENV_FILE"]
    phrase = environment["TRAVELBOOK_BACKUP_PASSPHRASE_FILE"]
    refused = run_bash(
        "deploy/backup.sh", "--no-copy", environment={**environment, "STAT_MODE_644_PATH": env_file}
    )
    assert refused.returncode == 1, refused.stderr
    assert "readable by more than its owner" in refused.stderr
    assert env_file in refused.stderr
    loose_phrase = run_bash(
        "deploy/backup.sh", "--no-copy", environment={**environment, "STAT_MODE_644_PATH": phrase}
    )
    assert loose_phrase.returncode == 1, loose_phrase.stderr
    assert "readable by more than its owner" in loose_phrase.stderr
    assert phrase in loose_phrase.stderr
    private = run_bash("deploy/backup.sh", "--no-copy", environment=environment)
    assert "readable by more than its owner" not in private.stderr
    # A host that cannot say the mode is not a reason to refuse the run.
    cannot_say = run_bash(
        "deploy/backup.sh", "--no-copy", environment={**environment, "STAT_FAIL": "yes"}
    )
    assert "readable by more than its owner" not in cannot_say.stderr


def test_the_watchdog_reports_an_unfinished_archive(tmp_path):
    """The archive being written is the one file of a backup outside a set
    directory: a kill -9 can leave it, and the watchdog reports it; a backup
    cut short does not pass as the newest backup (ruling K5)."""
    backups = tmp_path / "backups"
    backups.mkdir(exist_ok=True)
    (backups / "travelbook-20261207T120000Z.tar.enc").write_bytes(os.urandom(2048))
    (backups / "travelbook-20261207T120000Z.tar.enc.sha256").write_bytes(b"0" * 64 + b"\n")
    (backups / "travelbook-20261208T090000Z.tar.enc.tmp").write_bytes(os.urandom(128))
    environment, _log = watchdog_environment(tmp_path)
    result = run_bash("deploy/watchdog.sh", environment=environment)
    assert result.returncode == 1, result.stderr
    problems = [line for line in result.stderr.splitlines() if "PROBLEM" in line]
    assert len(problems) == 1, result.stderr
    assert "travelbook-20261208T090000Z.tar.enc.tmp" in problems[0]
    (backups / "travelbook-20261208T090000Z.tar.enc.tmp").unlink()
    # A truncated newest archive does not pass either: it has a sum, and the
    # name is right, but it holds no archive.
    (backups / "travelbook-20261208T090000Z.tar.enc").write_bytes(os.urandom(64))
    (backups / "travelbook-20261208T090000Z.tar.enc.sha256").write_bytes(b"0" * 64 + b"\n")
    truncated = run_bash("deploy/watchdog.sh", environment=environment)
    assert truncated.returncode == 1, truncated.stderr
    problems = [line for line in truncated.stderr.splitlines() if "PROBLEM" in line]
    assert len(problems) == 1, truncated.stderr
    assert "truncated" in problems[0]


def test_the_watchdog_reports_an_unset_target_and_a_lost_digest(tmp_path):
    """A backup without a target fails by design, and the nightly timer turns
    red: the watchdog names the reason, and a digest file or a pipe that a
    kill -9 left behind is named too (S11)."""
    backups = tmp_path / "backups"
    backups.mkdir(exist_ok=True)
    (backups / ".plain-abcdef01").write_bytes(os.urandom(64))
    environment, _log = watchdog_environment(tmp_path, TRAVELBOOK_BACKUP_TARGET="")
    result = run_bash("deploy/watchdog.sh", environment=environment)
    assert result.returncode == 1, result.stderr
    problems = [line for line in result.stderr.splitlines() if "PROBLEM" in line]
    assert len(problems) == 2, result.stderr
    assert "TRAVELBOOK_BACKUP_TARGET is not set" in problems[0]
    assert ".plain-abcdef01" in problems[1]


# ---- The scripts against Docker, stood in ---------------------------------------
#
# deploy.sh, backup.sh and restore.sh run through their whole run with one
# stand-in for ``docker`` on PATH. It logs every invocation (the tests assert
# the order of the steps from that log), answers the questions of the database
# from files that the test wrote, and runs the program of a container (tar,
# sh, rm) against a local directory in the place of the volume of the private
# files. What stays real: the lock shim, openssl, tar, sha256sum and the sums.
# The environment knobs: PG_RESTORE_RC, LIST_RC, DROP_RC, STOP_RC, UP_RC,
# MIGRATE_CHECK_RC the exit statuses of single commands; COUNTS_FILE the row
# counts the database answers; COUNTS_AFTER the counts after the migrations of
# the image (the third ask); UP_KILL_ONCE an interruption of deploy.sh in the
# middle of starting the stack; NOT_UP the services whose containers did not
# stay up, asked by the report of a failed release (ruling N3).


def msys_path(path: Path) -> str:
    """The path as the scripts of deploy/ and the tools of the shell see it.

    On Windows, tar reads ``C:/...`` as a host on a remote tape drive and the
    MSYS form is ``cygpath -u``; on Linux a POSIX path is already the form,
    and ``cygpath`` does not exist (found by the review: 19 tests answered
    FileNotFoundError on the runner of CI)."""
    if os.name != "nt" or shutil.which("cygpath") is None:
        return path.as_posix()
    result = subprocess.run(
        [bash(), "-c", 'cygpath -u "$1"', "x", str(path)], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def media_stand_in() -> str:
    return r"""
printf '%s\n' "$*" >> "$CALL_LOG"
case "$1" in
    compose)
        case "$*" in
            *" exec "*pg_dump*) head -c 256 /dev/zero ;;
            *" pg_restore "*--list*) exit "${LIST_RC:-0}" ;;
            *" pg_restore "*--dbname\ travelbook\ --exit-on-error*) exit "${LIVE_RESTORE_RC:-0}" ;;
            *" pg_restore "*) exit "${PG_RESTORE_RC:-0}" ;;
            *"SELECT pg_terminate_backend"*) ;;
            *"DROP DATABASE IF EXISTS"*) ;;
            *"CREATE DATABASE"*) ;;
            *"ALTER DATABASE"*) ;;
            *"DROP DATABASE"*) exit "${DROP_RC:-0}" ;;
            *"SELECT table_name"*)
                n=$(( $(cat "$COUNT_CALLS" 2>/dev/null || printf 0) + 1 ))
                printf '%s\n' "$n" > "$COUNT_CALLS"
                if [ "$n" -ge 3 ] && [ -n "${COUNTS_AFTER:-}" ]; then
                    cat "$COUNTS_AFTER"; else cat "$COUNTS_FILE"
                fi
                ;;
            *"SELECT app || '.' || name"*) printf 'accounts.0001_initial\n' ;;
            *" redis-cli FLUSHALL"*) exit "${FLUSHALL_RC:-0}" ;;
            *" stop "*) exit "${STOP_RC:-0}" ;;
            *" exec "*python*) ;;
            *" exec "*celery*) printf -- '-> celery@one: OK\n pong\n' ;;
            *" exec "*psql*)
                # The grants of the application role, handed again after the
                # restore of the dump: their SQL arrives on the standard
                # input, and is recorded for the test that asserts it (S14).
                if [ -n "${GRANTS_LOG:-}" ] && ! printf '%s' "$*" | grep -q -- --command; then
                    tee "$GRANTS_LOG" >/dev/null
                    printf 'grants-captured\n' >> "$CALL_LOG"
                fi ;;
            *" run "*--entrypoint*)
                if [ -n "${UNKNOWN_MIGRATION:-}" ]; then printf '%s\n' "$UNKNOWN_MIGRATION"; fi ;;
            *" run "*migrate*" migrate --check"*) exit "${MIGRATE_CHECK_RC:-0}" ;;
            *" run "*migrate*) ;;
            *"ps --status running"*)
                case "${*: -1}" in web | postgres) printf 'c-%s\n' "${*: -1}" ;; esac ;;
            *" up "*)
                if [ "${UP_KILL_ONCE:-}" = yes ] && [ ! -e "$UP_KILLED" ]; then
                    : > "$UP_KILLED"
                    kill -TERM "$PPID" 2>/dev/null || true
                fi
                exit "${UP_RC:-0}" ;;
            *) ;;
        esac
        ;;
    image) printf '%s\n' "$STANDIN_IMAGE_ID" ;;
    ps)
        # The containers of one service, by the labels of Compose, whatever
        # their state: the report of a failed release asks for them (ruling
        # N3), as the smoke job asks for the live web container.
        service=""
        for a in "$@"; do
            case "$a" in
                *com.docker.compose.service=*) service="${a##*com.docker.compose.service=}" ;;
            esac
        done
        printf 'c-%s\n' "$service" ;;
    inspect)
        # The state of one container, asked by the report of a failed release
        # (ruling N3): NOT_UP names the services that did not stay up, and
        # the one-shot migrate is the one service that always ends. ``$1``
        # is ``inspect`` itself; the format and the container follow it.
        service="${4#c-}"
        in_not_up=false
        case " ${NOT_UP:-} " in *" $service "*) in_not_up=true ;; esac
        case "$2 $3" in
            "--format {{.State.Status}}"*)
                if [ "$service" = migrate ] || [ "$in_not_up" = true ]; then
                    printf 'exited\n'
                else
                    printf 'running\n'
                fi ;;
            "--format {{.State.ExitCode}}"*)
                if [ "$in_not_up" = true ]; then printf '1\n'; else printf '0\n'; fi ;;
            "--format {{if .State.Health}}"*)
                if [ "$in_not_up" = true ]; then
                    printf 'unhealthy\n'
                else
                    printf 'healthy\n'
                fi ;;
            *) printf '%s\n' "$STANDIN_WEB_IMAGE" ;;
        esac ;;
    volume)
        # The trap of a restore asks whether the volume of the private files
        # exists before it cleans it; the stack of the test has it.
        case "$*" in
            *ls*) printf '%s\n' "${PROJECT:-travelbook}_private-media" ;;
        esac ;;
    run)
        while [ "${1:-}" != --entrypoint ]; do shift; done
        entry="$2"; shift 2
        shift # the image
        arguments=()
        for a in "$@"; do arguments+=("${a//\/restore/__VOLUME__}"); done
        "$entry" "${arguments[@]}"
        ;;
esac
exit 0
""".replace("__VOLUME__", "__MSYS_VOLUME__")


def script_environment(tmp_path: Path, **extra) -> tuple[dict, Path, Path]:
    """State, an empty environment file, the passphrase and the paths of the
    stand-in, in the path form of Git Bash. Returns the environment, the log
    of the calls and the directory that stands in for the volume."""
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    (state / "current").write_text(
        "IMAGE=sha256:"
        + "a" * 64
        + "\nIMAGE_ID=sha256:"
        + "a" * 64
        + "\nREVISION=none\nBACKUP=none\nMIGRATIONS=none\n",
        encoding="utf-8",
    )
    phrase = tmp_path / "phrase"
    phrase.write_text("a passphrase made up for one test\n", encoding="utf-8")
    os.chmod(phrase, 0o600)
    # The mode the scripts check is the one of the POSIX emulation: chmod of
    # the shell sets it, the one of Windows does not.
    subprocess.run([bash(), "-c", f'chmod 600 "{phrase.as_posix()}"'], check=True)
    env_file = tmp_path / "travelbook.env"
    env_file.write_text("", encoding="utf-8")
    subprocess.run([bash(), "-c", f'chmod 600 "{env_file.as_posix()}"'], check=True)
    calls = tmp_path / "calls.log"
    volume = tmp_path / "volume"
    volume.mkdir(exist_ok=True)
    counts = tmp_path / "default-counts.txt"
    counts.write_text(BACKUP_COUNTS, encoding="utf-8", newline="\n")
    environment = {
        **os.environ,
        "LC_ALL": "C",
        "TRAVELBOOK_ENV_FILE": msys_path(tmp_path / "travelbook.env"),
        "TRAVELBOOK_STATE_DIR": msys_path(state),
        "TRAVELBOOK_BACKUP_DIR": msys_path(tmp_path / "backups"),
        # The passphrase file is named in ``-pass file:...``: an argument that
        # starts with a dash is not converted for the OpenSSL of Git Bash, so
        # it keeps the form of Windows here.
        "TRAVELBOOK_BACKUP_PASSPHRASE_FILE": phrase.as_posix(),
        "CALL_LOG": calls.as_posix(),
        "COUNT_CALLS": (tmp_path / "count-calls").as_posix(),
        "COUNTS_FILE": counts.as_posix(),
        "STANDIN_VOLUME": msys_path(volume),
        "STANDIN_IMAGE_ID": "sha256:" + "c" * 64,
        "STANDIN_WEB_IMAGE": "sha256:" + "b" * 64,
        **extra,
    }
    body = media_stand_in().replace("__MSYS_VOLUME__", msys_path(volume))
    programs = {
        "docker": body,
        "stat": STAT_OF_POSIX_HOST,
        # The listings the scripts compare carry the format of a Linux host
        # (see SHA256SUM_OF_POSIX_HOST above).
        "sha256sum": SHA256SUM_OF_POSIX_HOST,
        # The scripts of deploy/ run python3 for the authentication of an
        # archive; this machine names the interpreter python only.
        "python3": f'exec "{Path(sys.executable).as_posix()}" "$@"',
    }
    if shutil.which("flock") is None:
        # A host without flock: the scripts refuse to run, the stand-in lets
        # them. Where flock exists (the runner of CI) the real lock is used.
        programs["flock"] = "exit 0"
    return stand_in_path(tmp_path, programs, environment), calls, volume


def make_archive(tmp_path: Path, counts: str) -> tuple[Path, Path]:
    """A packed archive as backup.sh leaves it, with real sums, and the file
    the stand-in answers the row counts from."""
    backups = tmp_path / "backups"
    backups.mkdir(exist_ok=True)
    media = tmp_path / "media"
    (media / "trips").mkdir(parents=True, exist_ok=True)
    (media / "trips" / "a.png").write_bytes(b"the content of one photo " + os.urandom(32))
    work = backups / ".set-make"
    work.mkdir()
    (work / "database.dump").write_bytes(os.urandom(256))
    (work / "migrations.txt").write_bytes(b"accounts.0001_initial\n")
    (work / "tables.txt").write_text(counts, encoding="utf-8", newline="\n")
    (work / "manifest.txt").write_text(
        "created=20261207T120000Z\nimage=sha256:" + "a" * 64 + "\n", encoding="utf-8", newline="\n"
    )
    counts_file = tmp_path / "counts.txt"
    counts_file.write_text(counts, encoding="utf-8", newline="\n")
    phrase = tmp_path / "phrase"
    phrase.write_text("a passphrase made up for one test\n", encoding="utf-8")
    os.chmod(phrase, 0o600)
    subprocess.run([bash(), "-c", f'chmod 600 "{phrase.as_posix()}"'], check=True)
    program = (
        POSIX_PATHS
        + """
source deploy/common.sh
encryption_options
media="$(cd "$1" && pwd)"
work="$(cd "$2" && pwd)"
(cd "$media" && find . -type f -print0 | LC_ALL=C sort -z | \
    xargs -0 -r sha256sum) > "$work/media.sha256"
tar -C "$media" -cf "$work/media.tar" .
(cd "$work" && sha256sum database.dump media.tar migrations.txt \
    tables.txt media.sha256 > SHA256SUMS)
backup_pack "$work"
"""
    )
    result = run_bash(
        "-c",
        program,
        "x",
        media.as_posix(),
        work.as_posix(),
        environment=stand_in_path(
            tmp_path,
            {
                "python3": f'exec "{Path(sys.executable).as_posix()}" "$@"',
                "stat": STAT_OF_POSIX_HOST,
                # The listing of the media carries the format of a Linux host,
                # like every listing the scripts compare (ruling Y8).
                "sha256sum": SHA256SUM_OF_POSIX_HOST,
            },
            {
                **os.environ,
                "LC_ALL": "C",
                "TRAVELBOOK_BACKUP_DIR": msys_path(backups),
                "TRAVELBOOK_BACKUP_PASSPHRASE_FILE": phrase.as_posix(),
            },
        ),
    )
    assert result.returncode == 0, result.stderr
    archive = backups / "travelbook-20261207T120000Z.tar.enc"
    assert archive.is_file() and archive.with_name(archive.name + ".sha256").is_file()
    return archive, counts_file


BACKUP_COUNTS = (
    "accounts_user 3\nauth_permission 9\ndjango_content_type 7\ndjango_migrations 5\ntrips_trip 1\n"
)


def test_the_scripts_address_one_stack_by_name_and_directory(tmp_path):
    """Found by the review: an exported ``COMPOSE_PROJECT_NAME`` sent the
    scripts to another stack while the volume kept its name; the Caddyfile
    mount needs the checkout as the project directory (L1)."""
    environment, _calls, _volume = script_environment(tmp_path)
    docker = r"""for a in "$@"; do printf '%s\n' "$a"; done"""
    environment = stand_in_path(tmp_path, {"docker": docker}, environment)
    program = "source deploy/common.sh\ncompose ps --all --quiet web\n"
    result = run_bash("-c", program, environment=environment)
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert lines[lines.index("--project-name") + 1] == "travelbook"
    # The checkout, in whatever form the shell of the platform prints it: the
    # directory of THIS working copy, wherever the repository is checked out
    # (the runner of CI is not a lane; ruling Y3). Both sides go through the
    # same conversion, for the shell of a Windows machine prints the drive
    # form where the tools of the shell expect the POSIX one.
    printed = Path(lines[lines.index("--project-directory") + 1])
    assert msys_path(printed) == msys_path(ROOT)


def test_a_database_error_is_not_swallowed_when_the_migrations_are_read(tmp_path):
    """Found by the review: ``2>/dev/null || true`` emptied migrations.txt and
    silently switched the migration guards off. A database without the table
    of the migrations is the one special case; every other error is refused."""
    environment, _calls, _volume = script_environment(tmp_path)
    program = """
source deploy/common.sh
docker() {
    case "$*" in
        *"SELECT app || '.' || name"*)
            case "${PSQL_STORY:-ok}" in
                missing)
                    printf 'psql: ERROR:  relation "django_migrations" does not exist\n' >&2
                    exit 1 ;;
                broken)
                    printf 'psql: could not connect to server\n' >&2
                    exit 1 ;;
                *) printf 'accounts.0001_initial\\n' ;;
            esac ;;
    esac
    return 0
}
if applied="$(applied_migrations)"; then printf 'read: %s\\n' "$applied"; else
    printf 'refused\\n'
fi
"""
    read = run_bash("-c", program, environment=environment)
    assert read.returncode == 0, read.stderr
    assert "read: accounts.0001_initial" in read.stdout
    missing = run_bash("-c", program, environment={**environment, "PSQL_STORY": "missing"})
    assert missing.returncode == 0, missing.stderr
    assert "read:" in missing.stdout and "accounts" not in missing.stdout
    broken = run_bash("-c", program, environment={**environment, "PSQL_STORY": "broken"})
    assert broken.returncode == 0
    assert "refused" in broken.stdout
    assert "could not connect" in broken.stderr


def test_a_set_without_the_migrations_or_the_counts_is_refused(tmp_path):
    """An empty migrations.txt or tables.txt cannot be checked by a restore
    or a rollback later: sealing and verifying refuse it (review, M10)."""
    backups = tmp_path / "backups"
    backups.mkdir()
    environment, _calls, _volume = script_environment(tmp_path)
    program = """
source deploy/common.sh
encryption_options
work="$(cd "$1" && pwd)"
seal_backup "$work" sha256:"$3" && echo sealed
"""
    work = backups / ".set-empty"
    work.mkdir()
    (work / "database.dump").write_bytes(os.urandom(64))
    (work / "migrations.txt").write_bytes(b"")
    (work / "tables.txt").write_bytes(b"accounts_user 3\n")
    result = run_bash("-c", program, "x", work.as_posix(), "y", "c" * 64, environment=environment)
    assert result.returncode == 1, result.stderr
    assert "records no applied migration" in result.stderr
    (work / "migrations.txt").write_bytes(b"accounts.0001_initial\n")
    (work / "tables.txt").write_bytes(b"")
    again = run_bash("-c", program, "x", work.as_posix(), "y", "c" * 64, environment=environment)
    assert again.returncode == 1, again.stderr
    assert "records no table" in again.stderr


def test_the_live_comparison_excludes_the_bookkeeping_tables(tmp_path):
    """Ruling K3: after the migrations, the tables of Django's bookkeeping may
    have grown, and every domain table of the backup must still be there with
    at least its rows."""
    recorded = tmp_path / "recorded.txt"
    recorded.write_text(BACKUP_COUNTS, encoding="utf-8", newline="\n")
    program = 'source deploy/common.sh\nlost_tables "$1" "$LIVE"\n'
    environment = {**os.environ, "LC_ALL": "C"}
    grown = run_bash(
        "-c",
        program,
        "x",
        recorded.as_posix(),
        environment={
            **environment,
            "LIVE": "accounts_user 4\nauth_permission 11\ndjango_content_type 7\n"
            "django_migrations 6\ntrips_trip 2\n",
        },
    )
    assert grown.returncode == 0 and grown.stdout == "", grown.stdout
    lost_rows = run_bash(
        "-c",
        program,
        "x",
        recorded.as_posix(),
        environment={
            **environment,
            "LIVE": "accounts_user 3\nauth_permission 9\ndjango_content_type 7\n"
            "django_migrations 6\ntrips_trip 0\n",
        },
    )
    assert lost_rows.returncode == 0
    assert "trips_trip lost rows: 0 of 1" in lost_rows.stdout
    gone = run_bash(
        "-c",
        program,
        "x",
        recorded.as_posix(),
        environment={
            **environment,
            "LIVE": "accounts_user 3\nauth_permission 9\ndjango_content_type 7\n"
            "django_migrations 6\n",
        },
    )
    assert gone.returncode == 0
    assert "trips_trip is missing" in gone.stdout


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
    # A backup of today, large enough to pass the size the watchdog asks of an
    # archive and with its sum next to it, so that the tests of the restarts
    # and of the disk are not also reports about backups (the leftover test
    # makes its own).
    (backups / "travelbook-20261207T120000Z.tar.enc").write_bytes(os.urandom(2048))
    (backups / "travelbook-20261207T120000Z.tar.enc.sha256").write_bytes(b"0" * 64 + b"\n")
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    (state / "current").write_text("IMAGE=sha256:" + "0" * 64 + "\n", encoding="utf-8")
    env_file = tmp_path / "travelbook.env"
    env_file.write_text("", encoding="utf-8")
    subprocess.run([bash(), "-c", f'chmod 600 "{env_file.as_posix()}"'], check=True)
    log = tmp_path / "docker.log"
    environment = {
        **os.environ,
        "LC_ALL": "C",
        "TRAVELBOOK_ENV_FILE": env_file.as_posix(),
        "TRAVELBOOK_STATE_DIR": state.as_posix(),
        "TRAVELBOOK_BACKUP_DIR": backups.as_posix(),
        "TRAVELBOOK_BACKUP_TARGET": (tmp_path / "off-host").as_posix(),
        "DOCKER_LOG": log.as_posix(),
        **extra,
    }
    with_flock = {"flock": 'exit "${FLOCK_RC:-0}"'} if shutil.which("flock") is None else {}
    stand_ins = {"docker": DOCKER_WATCHDOG, "stat": STAT_OF_POSIX_HOST}
    return (
        stand_in_path(tmp_path, {**stand_ins, **with_flock, **(programs or {})}, environment),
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
    environment, log = watchdog_environment(
        tmp_path, RUNNING_SERVICES="worker postgres redis caddy"
    )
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


@pytest.mark.skipif(
    shutil.which("flock") is None,
    reason="flock is not installed here; the production-smoke job of CI proves the lock",
)
def test_a_second_run_against_a_held_lock_refuses_with_the_holder():
    """The holder writes its pid into the lock file; the refused run names it
    instead of hanging with no word of why (ruling S1)."""
    base = Path(tempfile.mkdtemp(prefix="travelbook-lock-"))
    try:
        holder = subprocess.Popen(
            [bash(), "-c", "source deploy/common.sh; state_init; acquire_lock; sleep 60"],
            cwd=ROOT,
            env={**os.environ, "TRAVELBOOK_STATE_DIR": msys_path(base / "state")},
        )
        time.sleep(1)  # the holder has the lock before the second run starts
        second = run_bash(
            "-c",
            "source deploy/common.sh; state_init; acquire_lock",
            environment={**os.environ, "TRAVELBOOK_STATE_DIR": msys_path(base / "state")},
        )
        assert second.returncode == 1, second.stderr
        assert "holds the lock" in second.stderr
        assert str(holder.pid) in second.stderr, second.stderr
    finally:
        holder.terminate()
        holder.wait()


@pytest.mark.skipif(
    shutil.which("flock") is None,
    reason="flock is not installed here; the production-smoke job of CI proves the lock",
)
def test_a_release_runs_to_the_end_while_it_holds_the_lock(tmp_path):
    """Found by the second review: deploy.sh spawned backup.sh, which opened
    the lock file again and waited for ever on the parent's lock, while the
    parent waited for the child. The capture runs in the caller's process
    now, and the release ends -- the timeout of the harness bounds this
    test."""
    environment, _calls = deploy_environment(
        tmp_path,
        COUNTS_FILE=(tmp_path / "counts.txt").as_posix(),
    )
    (tmp_path / "counts.txt").write_text(BACKUP_COUNTS, encoding="utf-8", newline="\n")
    result = run_bash(
        "deploy/deploy.sh", "sha256:" + "d" * 64, "--skip-https-check", environment=environment
    )
    assert result.returncode == 0, result.stderr
    assert "release done" in result.stderr


@pytest.mark.skipif(
    shutil.which("flock") is None,
    reason="flock is not installed here; the production-smoke job of CI proves the lock",
)
def test_a_restore_with_its_safety_backup_runs_to_the_end_under_the_lock(tmp_path):
    """The restore's safety capture and its final seal run in the caller's
    process (ruling S1); without --skip-safety-backup, as the runbook runs
    it."""
    archive, counts = make_archive(tmp_path, BACKUP_COUNTS)
    environment, _calls, _volume = script_environment(tmp_path, COUNTS_FILE=counts.as_posix())
    result = run_bash(
        "deploy/restore.sh",
        msys_path(archive),
        "--yes",
        "--skip-https-check",
        environment=environment,
        timeout=420,
    )
    assert result.returncode == 0, result.stderr
    assert "restore done" in result.stderr


def test_a_restore_hands_the_role_of_the_application_its_grants_back(tmp_path):
    """Ruling S14: pg_restore brings the tables back as the owner's, and the
    grants to travelbook_app ride in the dump only when the backup was made
    after the role existed. After the restore of the dump, the owner hands
    the grants again -- so a backup from before the role restores into a
    database the application can read. The stand-in for docker records the
    SQL of the one psql call that arrives on the standard input."""
    archive, counts = make_archive(tmp_path, BACKUP_COUNTS)
    environment, calls, _volume = script_environment(tmp_path, COUNTS_FILE=counts.as_posix())
    grants_log = tmp_path / "grants.sql"
    environment["GRANTS_LOG"] = grants_log.as_posix()
    result = run_bash(
        "deploy/restore.sh",
        msys_path(archive),
        "--yes",
        "--skip-https-check",
        environment=environment,
        timeout=420,
    )
    assert result.returncode == 0, result.stderr
    sql = grants_log.read_text(encoding="utf-8")
    assert (
        "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO travelbook_app"
        in sql
    )
    assert "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO travelbook_app" in sql
    # The role is asked for, not assumed: a cluster from before the role gets
    # no grants, and no failure.
    assert "WHERE EXISTS (SELECT FROM pg_roles WHERE rolname = 'travelbook_app')" in sql
    # What is true about the default privileges (ruling L6): they are NOT
    # fabricated here. They belong to the init script of the owner, and a dump
    # made after it ran carries them (pg_dump writes the default privileges of
    # the database) -- so the tables that migrations add after the restore are
    # covered. A cluster from before the role gets the grants on the tables
    # and sequences of the moment, and nothing more.
    assert "ALTER DEFAULT PRIVILEGES" not in sql
    # After the restore of the dump, before the counts are compared again.
    log = docker_calls(calls)
    restored_at = next(
        i for i, line in enumerate(log) if "pg_restore" in line and "--exit-on-error" in line
    )
    grants_at = log.index("grants-captured")
    counted_at = next(
        i for i, line in enumerate(log) if "SELECT table_name" in line and i > grants_at
    )
    assert restored_at < grants_at < counted_at


# A stand-in for ``sh`` that lets the run go through and fails one selected
# container script: the extract of the media archive (EXTRACT_RC) or the
# exchange of the directories (SWAP_RC). The extract makes the directory of
# the incoming files before it fails, so the run holds what a kill -9 in the
# middle would have left behind.
SH_STAND_IN = r"""
case "$2" in
    *-xf\ -*)
        # The read back of media.tar in the verification is a tar too; only
        # the extract carries the name of the incoming directory as an
        # argument.
        if [ "${EXTRACT_RC:-0}" != 0 ] && [ $# -ge 4 ]; then
            mkdir -p "${STANDIN_VOLUME:?}/${4:-}"
            printf x > "${STANDIN_VOLUME:?}/${4:-}/partial.png"
            exit "${EXTRACT_RC}"
        fi
        exec "$REAL_SH" "$@" ;;
    *mkdir*displaced*)
        if [ "${SWAP_RC:-0}" != 0 ]; then exit "${SWAP_RC}"; fi
        exec "$REAL_SH" "$@" ;;
    *) exec "$REAL_SH" "$@" ;;
esac
"""


def restore_environment_with_sh(tmp_path: Path, **extra) -> tuple[dict, Path, Path]:
    environment, calls, volume = script_environment(tmp_path, **extra)
    environment["REAL_SH"] = Path(shutil.which("sh")).as_posix()
    environment = stand_in_path(tmp_path, {"sh": SH_STAND_IN}, environment)
    return environment, calls, volume


@pytest.mark.skipif(shutil.which("sh") is None, reason="sh is not installed here")
def test_a_restore_that_cannot_bring_the_files_in_leaves_nothing_in_the_volume(tmp_path):
    """Ruling S15: the extract of the media archive failed, and the directory
    of the incoming files stayed in the volume -- where it blocks every
    further restore. The trap removes it: the run marks the directory as
    brought in BEFORE the extract, so a run killed in the middle is cleaned
    up too."""
    archive, counts = make_archive(tmp_path, BACKUP_COUNTS)
    environment, _calls, volume = restore_environment_with_sh(
        tmp_path, COUNTS_FILE=counts.as_posix(), EXTRACT_RC="7"
    )
    result = run_bash(
        "deploy/restore.sh",
        msys_path(archive),
        "--yes",
        "--skip-https-check",
        environment=environment,
        timeout=420,
    )
    assert result.returncode != 0
    assert "could not be brought in unchanged" in result.stderr
    left = [path.name for path in volume.iterdir() if path.name.startswith(".incoming-")]
    assert left == [], left


@pytest.mark.skipif(shutil.which("sh") is None, reason="sh is not installed here")
def test_a_failed_exchange_of_the_files_says_what_is_left_to_do(tmp_path):
    """Ruling S15: after the database of the backup is in, a failed exchange
    of the files leaves three things to account for -- the displaced
    database, the displaced files, and the files of the backup that are
    still in their incoming directory. The message names all three and what
    the next step is."""
    archive, counts = make_archive(tmp_path, BACKUP_COUNTS)
    environment, _calls, _volume = restore_environment_with_sh(
        tmp_path, COUNTS_FILE=counts.as_posix(), SWAP_RC="5"
    )
    result = run_bash(
        "deploy/restore.sh",
        msys_path(archive),
        "--yes",
        "--skip-https-check",
        environment=environment,
        timeout=420,
    )
    assert result.returncode != 0
    assert "could not be exchanged" in result.stderr
    assert "travelbook_displaced_" in result.stderr
    assert ".displaced-" in result.stderr
    assert "still in /restore/.incoming-" in result.stderr
    # The exchange did not run: the message says so, instead of naming a
    # displaced directory that does not exist (ruling L3).
    assert "the exchange of the files did not run" in result.stderr
    assert "To go back, or to finish by hand: docs/runbook.md, Restore." in result.stderr


@pytest.mark.skipif(shutil.which("sh") is None, reason="sh is not installed here")
def test_a_failure_after_the_exchange_says_the_files_of_the_backup_are_live(tmp_path):
    """Ruling S15: a failure after the files were swapped is a different
    state, and the message says so -- the files of the backup are live at the
    root of the volume, and only the displaced ones are kept apart. The two
    states are tracked apart (``media_swapped``), not in one phase. The
    failure here is the stack that does not come up on the restored state."""
    archive, counts = make_archive(tmp_path, BACKUP_COUNTS)
    environment, _calls, _volume = restore_environment_with_sh(
        tmp_path, COUNTS_FILE=counts.as_posix(), UP_RC="1"
    )
    result = run_bash(
        "deploy/restore.sh",
        msys_path(archive),
        "--yes",
        "--skip-https-check",
        environment=environment,
        timeout=420,
    )
    assert result.returncode != 0
    assert "does not answer on the restored state" in result.stderr
    assert "live at the root" in result.stderr
    assert "still in /restore/.incoming-" not in result.stderr
    # The files were exchanged: the message names the displaced directory and
    # does not speak of an exchange that never ran (ruling L3).
    assert "the exchange of the files did not run" not in result.stderr
    assert "To go back, or to finish by hand: docs/runbook.md, Restore." in result.stderr


@pytest.mark.skipif(shutil.which("sh") is None, reason="sh is not installed here")
def test_a_restore_that_serves_with_an_unsealed_backup_says_so(tmp_path):
    """The missing test of the first review (H7, ruling S15): when the whole
    restore is done and serving, and only the seal of the safety backup
    fails, the run must not be described as unfinished -- the message may
    speak of neither an incomplete restore nor of removing anything, and it
    may not claim that nothing is started, for the stack serves. The set
    stays where it is, for a later ``--finalize``."""
    archive, counts = make_archive(tmp_path, BACKUP_COUNTS)
    environment, _calls, _volume = restore_environment_with_sh(
        tmp_path, COUNTS_FILE=counts.as_posix()
    )
    environment = stand_in_path(
        tmp_path,
        {
            # The seal of the safety backup is the one append-mac of the run:
            # the verify of the archive itself went through long before.
            "python3": f'case "$*" in *append-mac*) exit 1 ;; *) '
            f'exec "{Path(sys.executable).as_posix()}" "$@" ;; esac\n'
        },
        environment,
    )
    result = run_bash(
        "deploy/restore.sh",
        msys_path(archive),
        "--yes",
        "--skip-https-check",
        environment=environment,
        timeout=420,
    )
    assert result.returncode != 0
    assert "restore done" in result.stderr
    assert "could not be sealed" in result.stderr
    assert "incomplete" not in result.stderr
    assert "remove" not in result.stderr
    assert "Nothing is started" not in result.stderr
    assert "the stack serves" in result.stderr
    # The unsealed set is kept, and its way out is named.
    kept = list((tmp_path / "backups").glob(".set-*"))
    assert kept, "the captured set was not kept"
    assert "--finalize" in result.stderr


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
# volume of the private files and nothing else of the deployment. The root of
# the container is read-only and /tmp is its scratch, in BOTH modes (ruling
# S16): a program that writes anywhere else can only write into the volume.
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
    "--read-only",
    "--tmpfs",
    "/tmp",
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
    arguments = container_arguments("ro")
    assert arguments == [
        *WITHOUT_THE_MODE[:-1],
        "type=volume,source=travelbook_private-media,target=/restore,readonly",
        "--entrypoint",
        "sh",
        "sha256:abc",
        "-c",
        "true",
        "sh",
    ]
    assert "--read-only" in arguments and "--tmpfs" in arguments


def test_a_container_that_brings_files_in_may_write_to_the_volume_only():
    arguments = container_arguments("rw")
    assert arguments == [*WITHOUT_THE_MODE, "--entrypoint", "sh", "sha256:abc", "-c", "true", "sh"]
    # The root stays read-only in this mode as well; only the volume is
    # writable (ruling S16).
    assert "--read-only" in arguments and "--tmpfs" in arguments
    assert "type=volume,source=travelbook_private-media,target=/restore,readonly" not in arguments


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


def test_the_hygiene_scan_reads_the_files_of_the_deployment():
    """Found by the review: the template of the production environment and the
    Caddyfile were not in the roots of the scanner (review, L5)."""
    for name in (".env.production.example", "Caddyfile"):
        assert name in check_engineering_kit.SCAN_ROOTS, name
        assert name in check_engineering_kit.TEXT_NAMES, name
    # What the scanner finds there is a blank value: named credentials, no
    # values.
    assert findings(TEMPLATE, "DJANGO_SECRET_KEY=\nPOSTGRES_APP_PASSWORD=\n") == []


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
    assert "\treverse_proxy web:8000" in text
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


def test_the_proxy_caps_a_body_per_route_and_bounds_the_time():
    """Ruling K7 and the second review (S4): the two caps are mutually
    exclusive matchers -- a plain second request_body capped EVERY request --
    and the upload matcher covers both upload routes, the assets of the API
    and the form of the trip page. Too large is 413 before Django. The time
    is bounded on both sides of the proxy."""
    text = text_of(CADDYFILE)
    routes = "^/api/v1/trips/[^/]+/assets/?$|^/trips/[^/]+/?$"
    assert f"\t@upload {{\n\t\tmethod POST\n\t\tpath_regexp {routes}\n\t}}" in text
    assert (
        f"\t@not_upload {{\n\t\tnot {{\n\t\t\tmethod POST\n\t\t\tpath_regexp {routes}\n\t\t}}\n\t}}"
    ) in text
    assert "\trequest_body @upload {\n\t\tmax_size {$TRAVELBOOK_UPLOAD_MAX_BYTES}\n\t}" in text
    assert "\trequest_body @not_upload {\n\t\tmax_size 1MiB\n\t}" in text
    # No cap without a matcher: the catch-all of the first review capped
    # every request at the small size.
    assert not re.search(r"^\trequest_body \{$", text, re.MULTILINE)
    for needed in (
        "read_body 15m",
        "read_header 30s",
        "write 30m",
        "idle 10m",
        "dial_timeout 10s",
        "response_header_timeout 120s",
    ):
        assert needed in text, needed
    # One number for one request: the proxy gives a body exactly the time
    # gunicorn's --timeout gives the request, 900 s (ruling L7).
    assert "read_body 1h" not in text
    # The answers of the proxy itself (502, 504) carry the security headers
    # the application would have set (? sets only what is missing).
    assert 'header ?Strict-Transport-Security "max-age=31536000; includeSubDomains"' in text
    assert 'header ?X-Content-Type-Options "nosniff"' in text
    assert 'header ?X-Frame-Options "DENY"' in text
    # Django answers its default Referrer-Policy (same-origin) itself; the
    # proxy's own answers carry the same one (ruling S16).
    assert 'header ?Referrer-Policy "same-origin"' in text


def test_the_upload_cap_is_one_constant_the_environment_file_sets(tmp_path):
    """Found by the second review: 4096 MiB was against the limits of main,
    whose upload takes at most 10 photos of 20 MiB per request. One upload is
    200 MiB plus the multipart frame of ten files: 256 MiB, one constant in
    the template and in the default of the compose file (S4). The scripts of
    deploy/ export NOTHING (ruling Y4): an export of the shell beats the
    environment file in Compose's interpolation, and a cap lowered in the
    file for one run -- the smoke's 12 MiB -- would silently stay at 256 MiB."""
    environment, _calls, _volume = script_environment(tmp_path)
    plain = run_bash(
        "-c",
        "source deploy/common.sh; printf '%s\\n' \"${TRAVELBOOK_UPLOAD_MAX_BYTES-UNSET}\"",
        environment=environment,
    )
    assert plain.returncode == 0, plain.stderr
    assert plain.stdout.strip() == "UNSET"
    # What the caller exports on purpose is still the caller's.
    from_caller = run_bash(
        "-c",
        "source deploy/common.sh; printf '%s\\n' \"$TRAVELBOOK_UPLOAD_MAX_BYTES\"",
        environment={**environment, "TRAVELBOOK_UPLOAD_MAX_BYTES": "12MiB"},
    )
    assert from_caller.returncode == 0, from_caller.stderr
    assert from_caller.stdout.strip() == "12MiB"
    set_values, _left_out = template()
    assert set_values["TRAVELBOOK_UPLOAD_MAX_BYTES"] == "256MiB"
    compose_text = text_of(PRODUCTION)
    assert "${TRAVELBOOK_UPLOAD_MAX_BYTES:-256MiB}" in compose_text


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
    text = yaml.safe_dump(job)
    # No secret of the workflow reaches the job: the two secrets of the stack
    # are made in the job itself. Found by the review: the guard held a
    # literal backspace byte instead of ``\b`` and matched nothing, so the
    # negative check below pins the pattern to what it must find.
    assert re.search(r"\bsecrets\.[A-Z]", text) is None
    assert re.search(r"\bsecrets\.[A-Z]", "uses: ${{ secrets.GITHUB_TOKEN }}")
    assert job["steps"][0]["uses"].startswith("actions/checkout@")
    for needed in (
        "deploy/deploy.sh",
        "deploy/backup.sh",
        "deploy/restore.sh",
        "deploy/rollback.sh",
        "deploy/watchdog.sh",
        "smoke_state.py",
    ):
        assert needed in text, needed
    # The limits of the role of the application, asserted in the web
    # container (ADR-0054, ruling K6): asked against the raw workflow, whose
    # long lines the YAML dump would fold.
    raw = text_of(CI)
    assert "FROM pg_roles WHERE rolname = current_user" in raw
    assert "DISABLE TRIGGER ALL" in raw


def test_both_ci_jobs_assert_the_entry_point_is_alone_in_the_image():
    """Found by the second review: only the .dockerignore kept the scripts of
    the host out of the image, and no job of CI asserted the result (S12).
    Both jobs that build or run the image assert that /app/deploy holds the
    entry point alone, where Docker is real. The scripts of the steps are
    read as they are written: the YAML dump would escape the quotes."""
    document = read_yaml(CI)
    docker_step = next(
        step
        for step in document["jobs"]["docker"]["steps"]
        if step.get("name") == "The image holds only what the allowlist names (.dockerignore)"
    )
    smoke_step = next(
        step
        for step in document["jobs"]["production-smoke"]["steps"]
        if step.get("name") == "The image took no environment file in"
    )
    for name, run in (("docker", docker_step["run"]), ("production-smoke", smoke_step["run"])):
        assert 'ls -A /app/deploy)" = "entrypoint.sh"' in run, name
    # The mechanism behind the assertion: everything directly under deploy/
    # is excluded again, and the entry point alone is taken back.
    dockerignore = text_of(".dockerignore")
    assert "deploy/*" in dockerignore
    assert "!deploy/entrypoint.sh" in dockerignore


def test_the_smoke_watchdog_step_holds_the_lock_deterministically():
    """Ruling S16: the step of the smoke job polled the stack for web going
    down and raced the capture -- between "web is stopped" and the watchdog's
    turn the capture could already be over and the lock free, and the
    watchdog would act on a healthy stack. The step takes the lock itself
    (the same file, the same flock), lets the watchdog refuse against it,
    and releases it before the backup of the rehearsal runs."""
    step = next(
        step
        for step in read_yaml(CI)["jobs"]["production-smoke"]["steps"]
        if "watchdog holds itself back" in step.get("name", "")
    )
    run = step["run"]
    assert run.index("flock --nonblock 9") < run.index("deploy/watchdog.sh")
    assert "printf '%s\\n' \"$$\" >&9" in run
    assert "exec 9>&-" in run
    # No polling of a stop a capture may already have ended.
    assert "for _ in $(seq 1 60)" not in run
    assert "sleep 1" not in run


def test_every_smoke_step_defines_the_image_before_its_compose_calls():
    """Ruling V2 (the sixth round, run 48395233814): the step ``The watchdog
    holds itself back while a run holds the lock`` called
    ``docker compose … ps`` with ``TRAVELBOOK_IMAGE`` unset in its own shell
    -- an earlier step had exported it, and a step's exports do not reach
    the next step -- while compose.production.yaml interpolates
    ``${TRAVELBOOK_IMAGE:?…}`` for EVERY command. The step died on the
    interpolation before ``ps`` ever looked at web. In the style of the
    runbook's test for a command that cannot run (Y7): every step of the
    smoke job must hold the variable in its OWN shell before its first
    compose call -- an ``export`` at the top, or the value prefixed on the
    call itself. The scripts of deploy/ need nothing here: they keep a
    default of their own (deploy/common.sh)."""
    invocation = re.compile(r'"\$\{(?:compose|stack)\[@\]\}"|^\s*docker compose\b')
    for step in read_yaml(CI)["jobs"]["production-smoke"]["steps"]:
        defined = False
        for line in step.get("run", "").splitlines():
            if re.match(r"\s*(?:export\s+)?TRAVELBOOK_IMAGE=", line):
                defined = True
            if invocation.search(line) and not defined:
                pytest.fail(
                    f"the step '{step.get('name', '?')}' calls compose without"
                    f" TRAVELBOOK_IMAGE in its own shell: {line}"
                )


def test_the_stat_stand_in_uses_the_stat_of_this_host():
    """Ruling S16: the stand-ins for ``stat`` handed everything else to a
    path only some hosts have; the stat of THIS host is what ``shutil.which``
    finds -- Git Bash and the runner of CI name it differently."""
    stat_path = shutil.which("stat") or "/usr/bin/stat"
    assert stat_path in STAT_OF_POSIX_HOST


def test_the_smoke_job_checks_the_deployment_strictly():
    """Found by the review: the ``docker`` job ran the deployment checklist
    with ``|| true`` and the smoke job never ran it at all. The checklist
    runs strictly in the running production container: at the default level
    it must succeed, and the complete set of the ids over ALL namespaces must
    be exactly W021 (found by the second review: the grep of the ids saw the
    security namespace only, so a warning of any other namespace would have
    slipped through); the one warning that stays (W021, the HSTS preload
    list) is justified by name in ADR-0054."""
    whole = text_of(CI)
    assert "check --deploy || true" not in whole
    step = next(
        step
        for step in read_yaml(CI)["jobs"]["production-smoke"]["steps"]
        if "check --deploy" in step.get("run", "")
    )
    run = step["run"]
    # The first run is at the default level: it must exit 0, or the step fails.
    assert "python manage.py check --deploy 2>&1" in run
    assert "--fail-level" not in run
    # The ids are read over every namespace, and exactly W021 may remain.
    assert "grep -oE '[a-zA-Z_]+\\.[EWF][0-9]{3}'" in run
    assert 'test "$ids" = "security.W021"' in run
    docker_job = yaml.safe_dump(read_yaml(CI)["jobs"]["docker"])
    assert "check --deploy" not in docker_job


def test_the_smoke_upload_proves_the_cap_of_both_upload_routes():
    """Ruling S4: a 2 MB POST on BOTH upload routes is the proof that the
    small cap of the other routes did not swallow them -- a body of 1 MB
    would pass a form that the ``@upload`` matcher missed as well, and the
    step would prove nothing about the trip page. The request of the API
    carries two files of 1 MB, the form of the trip page one of 2 MB. What
    the application answers is pinned exactly (ruling Y11): a body past the
    proxy must not pass on "not 413" alone, which a 502 of the proxy would
    satisfy. On this base the endpoints do not exist yet, and the
    application answers the API 404 and the page form 403 -- the refusal of
    the CSRF middleware for an anonymous POST without a token, verified with
    the test client; the rebase onto main pins the codes of the real
    endpoints the same way."""
    step = next(
        step
        for step in read_yaml(CI)["jobs"]["production-smoke"]["steps"]
        if step.get("name") == "The proxy refuses a body that is too big and admits a small upload"
    )
    run = step["run"]
    assert 'head -c 2000000 /dev/zero > "$RUNNER_TEMP/photo-3"' in run
    assert '-F "photo=@$RUNNER_TEMP/photo-3" "https://$SITE/trips/$trip/"' in run
    assert 'test "$api_answer" = 404' in run
    assert 'test "$form_answer" = 403' in run
    assert 'test "$api_answer" != 413' not in run
    assert 'test "$form_answer" != 413' not in run


def test_the_smoke_environment_step_renders_a_working_environment_file(tmp_path):
    """Found by the second review: two comment lines stood inside the ``sed
    \\`` continuation of this step; the continuation ended there and the rest
    of the sed ran as a command of its own, which turned the run of CI red
    (S3). The test renders the script of the step as the workflow names it
    and runs it against the real template."""
    step = next(
        step
        for step in read_yaml(CI)["jobs"]["production-smoke"]["steps"]
        if step.get("name") == "Environment file with synthetic values, made from the template"
    )
    environment = {
        **os.environ,
        "SITE": "travelbook.localhost",
        "TRAVELBOOK_ENV_FILE": (tmp_path / "travelbook.env").as_posix(),
        "TRAVELBOOK_STATE_DIR": (tmp_path / "state").as_posix(),
        "TRAVELBOOK_BACKUP_DIR": (tmp_path / "backups").as_posix(),
        "TRAVELBOOK_BACKUP_TARGET": (tmp_path / "off-host").as_posix(),
        "TRAVELBOOK_BACKUP_PASSPHRASE_FILE": (tmp_path / "phrase").as_posix(),
        "DJANGO_SECRET_KEY": secrets.token_urlsafe(48),
        "POSTGRES_PASSWORD": secrets.token_urlsafe(24),
        "POSTGRES_APP_PASSWORD": secrets.token_urlsafe(24),
        "RUNNER_TEMP": tmp_path.as_posix(),
    }
    result = run_bash("-c", step["run"], environment=environment)
    assert result.returncode == 0, result.stderr
    rendered = (tmp_path / "travelbook.env").read_text(encoding="utf-8")
    assert "TRAVELBOOK_DOMAIN=travelbook.localhost" in rendered
    assert re.search(r"^POSTGRES_APP_PASSWORD=.+$", rendered, re.MULTILINE)
    assert re.search(r"^POSTGRES_PASSWORD=.+$", rendered, re.MULTILINE)
    assert "TRAVELBOOK_UPLOAD_MAX_BYTES=12MiB" in rendered
    assert (tmp_path / "phrase").read_text(encoding="utf-8").startswith("a passphrase")


# ---- The runbook --------------------------------------------------------------


def test_the_runbook_names_every_operation_and_its_scripts():
    text = text_of("docs/runbook.md")
    for heading in ("## Prerequisites", "## Deploy", "## Verify", "## Back up"):
        assert heading in text, heading
    for heading in ("## Restore", "## Roll back", "## What is not verified here"):
        assert heading in text, heading
    for script in deployment_scripts():
        assert script.name in text, script.name
    # The commands of the server run as root: the restore and the rollback of
    # the recovery sequence name sudo (found by the review, L5).
    for command in (
        "sudo bash deploy/restore.sh",
        "sudo bash deploy/backup.sh",
        "sudo bash deploy/rollback.sh",
    ):
        assert command in text, command
    # The exit codes of the scripts are written down (the line wraps).
    assert "exits 0 when it succeeded" in text
    assert re.search(r"2 when the\s+arguments are wrong", text)
    # The reconciler of the durable jobs is named after its decision, not
    # after the older one about the database being authoritative.
    assert "ADR-0034" in text


def test_the_runbooks_recovery_names_the_image_and_roots_known_hosts():
    """Ruling S15: the recovery commands ran a container of an image named as
    a placeholder, and pinned the host key of the backup target into the
    known_hosts of whoever ran the command -- while the copy runs as root.
    The commands name `$TRAVELBOOK_IMAGE` and root's known_hosts, and the
    cleanup names the incoming directories too."""
    text = text_of("docs/runbook.md")
    assert "<the image of the current release, by digest>" not in text
    assert "TRAVELBOOK_IMAGE" in text
    assert "/var/lib/travelbook/current" in text
    assert ">> ~/.ssh/known_hosts" not in text
    assert "/root/.ssh/known_hosts" in text
    # The recovery sequence deletes both directories an interrupted restore
    # may leave, and names the waiver of the safety backup.
    assert ".incoming-" in text
    assert "--skip-safety-backup" in text
    # A restore that serves with an unsealed backup: the seal is run again,
    # not given up.
    assert "deploy/backup.sh --finalize" in text
    assert "--appendonly yes" in text


def test_the_runbooks_commands_define_what_they_use():
    """Ruling Y7 (M3): two commands of the runbook could not run -- they
    asked ``docker compose`` for compose.production.yaml, whose interpolation
    requires TRAVELBOOK_IMAGE, defined nowhere before them, and the by-hand
    way used the variable before any definition. A reader pastes a command of
    this document into a shell, so every fenced shell block must define the
    variable before a ``docker compose`` line or a use of it. The test reads
    the blocks as they are written and fails on a command that cannot run."""
    blocks = re.findall(r"```sh\n(.*?)```", text_of("docs/runbook.md"), re.DOTALL)
    assert len(blocks) >= 5, blocks
    for block in blocks:
        defined = False
        for line in block.splitlines():
            if re.match(r"\s*TRAVELBOOK_IMAGE=", line):
                defined = True
            if "docker compose" in line and not defined:
                pytest.fail(
                    f"a docker compose command without TRAVELBOOK_IMAGE defined first: {line}"
                )
            if re.search(r"\$\{?TRAVELBOOK_IMAGE\}?", line) and not defined:
                pytest.fail(f"a use of TRAVELBOOK_IMAGE before its definition: {line}")

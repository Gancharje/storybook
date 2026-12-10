"""The configuration interface and its validation (spec/06, spec/00, spec/07)."""

import os
import stat
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.conf import settings
from django.test import override_settings

from tests.process import last_line, run_process
from travelbook.core import config
from travelbook.settings import production as production_settings

REPO = Path(__file__).resolve().parents[1]

# Names that spec/06 declares a stable interface (``DATABASE_URL`` and
# ``REDIS_URL`` arrive as ``DATABASES`` and ``REDIS_URL``).
STABLE_NAMES = (
    "DATABASES",
    "REDIS_URL",
    "SECRET_KEY",  # DJANGO_SECRET_KEY
    "DEBUG",  # DJANGO_DEBUG
    "ALLOWED_HOSTS",
    "MEDIA_ROOT_PRIVATE",
    "RUNWARE_API_KEY",
    "LLM_MODE",
    "RUNWARE_MODEL_L1",
    "RUNWARE_MODEL_L2",
    "RUNWARE_MODEL_L3",
    "RUNWARE_MODEL_L4",
    "RUNWARE_MODEL_L5",
    "MODEL_CONFIG_PATH",
    "PROJECT_BUDGET_USD",
    "MAX_LLM_CALLS",
    "MAX_PROJECT_TOKENS",
    "MAX_LLM_ATTEMPTS",
    "MAX_VISION_CONCURRENCY",
    "MAX_TEXT_CONCURRENCY",
    "MAX_PHOTOS",
    "MAX_IMAGE_BYTES",
    "MAX_IMAGE_PIXELS",
    "MAX_STORY_CHARS",
    "MAX_STORY_SUBMISSIONS",
    "MAX_SYSTEM_STEPS",
    "MAX_INITIAL_FUNNELS",
    "L3_INPUT_BYTES",
    "MAX_EXTRA_BRANCHES",
    "MAX_BRANCH_DEPTH",
    "MAX_EXTRA_STEPS",
    "MAX_CLARIFICATIONS",
    "MAX_BOOK_PAGES",
    "ART_PROVIDER",
    "RUNWARE_ART_SIMPLE_MODEL",
    "RUNWARE_ART_COMPLEX_MODEL",
    "RUNWARE_BASE_URL",
    "DEV_TOTAL_BUDGET_USD",
    "DEV_STAGE_BUDGETS_PATH",
    "MAX_ART_ATTEMPTS",
    "MAX_ART_CONCURRENCY",
    "TRAVELBOOK_FONT_ROOT",
)


ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"


def filler(length: int) -> str:
    """An artificial value with enough different characters; nothing here is a real credential."""
    return (ALPHABET * 3)[:length]


# A stand-in for the provider credential in tests: constant, uniform, not a key.
STAND_IN_CREDENTIAL = "x" * 32

PROXY_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")


def with_insecure_marker(index: int) -> str:
    """A value that carries one of the markers the validation rejects."""
    return config._INSECURE_KEY_MARKERS[index] + filler(50)


@pytest.mark.parametrize("name", STABLE_NAMES)
def test_stable_configuration_names_exist(name):
    assert hasattr(settings, name), name


def test_defaults_are_offline_and_within_the_owner_approved_caps():
    assert settings.LLM_MODE == "offline"
    assert settings.ART_PROVIDER == "local"
    assert settings.PROJECT_BUDGET_USD is None
    assert settings.MAX_PHOTOS == 200
    assert settings.MAX_IMAGE_BYTES == 20971520
    assert settings.MAX_IMAGE_PIXELS == 50000000
    assert settings.MAX_STORY_CHARS == 12000
    assert settings.MAX_SYSTEM_STEPS == 40
    assert settings.MAX_INITIAL_FUNNELS == 8
    assert settings.MAX_EXTRA_BRANCHES == 2
    assert settings.MAX_BRANCH_DEPTH == 2
    assert settings.MAX_EXTRA_STEPS == 10
    assert settings.MAX_CLARIFICATIONS == 2
    assert settings.MAX_BOOK_PAGES == 80
    assert settings.MAX_LLM_ATTEMPTS == 2
    assert settings.MAX_ART_ATTEMPTS == 2
    assert (settings.MAX_VISION_CONCURRENCY, settings.MAX_TEXT_CONCURRENCY) == (2, 2)
    assert settings.MAX_ART_CONCURRENCY == 2
    assert settings.RUNWARE_BASE_URL == "https://api.runware.ai/v1"
    # Lane B — PR-09: the budget of one call of L2, the reserve its answer
    # keeps, and the chunks its corpus may be split into. The reserve is the
    # bound the answer of one call is sized to: one call may carry the whole
    # corpus of 200 photos, so the reserve is the largest answer's, not a
    # chunk of thirty's (``OUTPUT_TOKENS["l2"]`` of the gateway, and the
    # reason there).
    assert settings.L2_INPUT_TOKENS == 200_000
    assert settings.L2_OUTPUT_TOKENS == 16_000
    assert settings.L2_MAX_CHUNKS == 20
    # The seconds one call of the gateway may take: the deployment's to set
    # (the live run of 2026-12-10 needed a diagnostic timeout), the defaults
    # the measured numbers (spec/00).
    assert settings.RUNWARE_TEXT_TIMEOUT_SECONDS == 60
    assert settings.RUNWARE_VISION_TIMEOUT_SECONDS == 90
    # A person's own machine and a test run: anyone may sign up, with a checked passphrase.
    assert settings.SIGNUP_MODE == "open"
    assert settings.INVITE_VALID_DAYS == 14
    assert len(settings.AUTH_PASSWORD_VALIDATORS) == 4
    assert settings.SESSION_COOKIE_HTTPONLY is True
    assert settings.DATABASES["default"]["ENGINE"] == "django.db.backends.postgresql"


def test_a_test_run_gives_a_database_connection_more_time_than_a_server():
    """A slow development machine answers a new connection after seconds (see
    docs/evidence/pr-02/README.md); a thread or the removal of the test database
    must not fail for that. What a server does with the bound is tested with
    values of its own (tests/test_health.py)."""
    assert settings.DATABASES["default"]["OPTIONS"]["connect_timeout"] >= 30


def valid(**overrides):
    """A configuration that passes every rule; ``overrides`` break one rule."""
    values = {
        "DEBUG": False,
        "SECRET_KEY": filler(60),
        "ALLOWED_HOSTS": ["travelbook.example"],
        "LLM_MODE": "offline",
        "ART_PROVIDER": "local",
        "RUNWARE_ART_SIMPLE_MODEL": "runware:400@4",
        "RUNWARE_ART_COMPLEX_MODEL": "alibaba:qwen-image@2.1-turbo",
        "RUNWARE_MODEL_L1": "google:gemma@4-31b",
        "RUNWARE_MODEL_L2": "deepseek:v4@flash",
        "RUNWARE_MODEL_L3": "deepseek:v4@flash",
        "RUNWARE_MODEL_L4": "deepseek:v4@flash",
        "RUNWARE_MODEL_L5": "deepseek:v4@flash",
        "RUNWARE_BASE_URL": "https://api.runware.ai/v1",
        "PROJECT_BUDGET_USD": None,
        "DEV_TOTAL_BUDGET_USD": None,
        "MEDIA_ROOT_PRIVATE": Path("/srv/private-media"),
        "STATIC_ROOT": Path("/srv/static"),
        "SIGNUP_MODE": "invite",
        "AUTH_PASSWORD_VALIDATORS": [{"NAME": "one-validator"}],
        "INVITE_VALID_DAYS": 14,
        # Of a production profile: not asked for unless the profile is production.
        "CSRF_COOKIE_SECURE": True,
        "SESSION_COOKIE_HTTPONLY": True,
        "MAX_PHOTOS": 200,
        "MAX_BOOK_PAGES": 80,
    }
    for name in config._POSITIVE_CAPS:
        values[name] = 2
    values["MAX_LLM_CALLS"] = None
    values["MAX_PROJECT_TOKENS"] = None
    values.update(overrides)
    return SimpleNamespace(**values)


def rule(needle: str, **overrides) -> None:
    problems = config.validate_settings(valid())
    assert problems == [], problems  # the untouched configuration is valid
    problems = config.validate_settings(valid(**overrides))
    assert len(problems) == 1, problems
    assert problems[0].startswith(needle), problems[0]


def test_valid_configuration_has_no_problems():
    assert config.validate_settings(valid()) == []


@pytest.mark.parametrize(
    ("needle", "overrides"),
    [
        ("DJANGO_SECRET_KEY", {"SECRET_KEY": ""}),
        ("DJANGO_SECRET_KEY", {"SECRET_KEY": "short"}),
        ("DJANGO_SECRET_KEY", {"SECRET_KEY": with_insecure_marker(0)}),
        ("DJANGO_SECRET_KEY", {"SECRET_KEY": with_insecure_marker(3)}),
        # The key the local profile generates must never serve a deployment.
        ("DJANGO_SECRET_KEY", {"SECRET_KEY": with_insecure_marker(4)}),
        ("DJANGO_SECRET_KEY", {"SECRET_KEY": "k" * 60}),  # a pattern, not a secret
        ("ALLOWED_HOSTS", {"ALLOWED_HOSTS": []}),
        ("ALLOWED_HOSTS", {"ALLOWED_HOSTS": ["*"]}),
        ("ALLOWED_HOSTS", {"ALLOWED_HOSTS": ["*.example.com"]}),
        ("ALLOWED_HOSTS", {"ALLOWED_HOSTS": [".example.com"]}),
        # Django compares the host without its port: such an entry never matches.
        ("ALLOWED_HOSTS", {"ALLOWED_HOSTS": ["book.example:8443"]}),
        ("ALLOWED_HOSTS", {"ALLOWED_HOSTS": ["2001:db8::1"]}),  # must be [2001:db8::1]
        ("LLM_MODE", {"LLM_MODE": "cheap"}),
        ("ART_PROVIDER", {"ART_PROVIDER": "openai"}),
        ("RUNWARE_BASE_URL", {"RUNWARE_BASE_URL": "http://api.runware.ai/v1"}),
        # A paid mode outside the deployment must name the development authorisation.
        (
            "DEV_TOTAL_BUDGET_USD",
            {
                "LLM_MODE": "live",
                "RUNWARE_API_KEY": STAND_IN_CREDENTIAL,
                "PROJECT_BUDGET_USD": Decimal("1"),
                "MODEL_CONFIG_PATH": Path(__file__),
            },
        ),
        (
            "PROJECT_BUDGET_USD",
            {
                "LLM_MODE": "live",
                "RUNWARE_API_KEY": STAND_IN_CREDENTIAL,
                "DEV_TOTAL_BUDGET_USD": Decimal("5"),
                "MODEL_CONFIG_PATH": Path(__file__),
            },
        ),
        (
            "MODEL_CONFIG_PATH",
            {
                "ART_PROVIDER": "runware",
                "RUNWARE_API_KEY": STAND_IN_CREDENTIAL,
                "PROJECT_BUDGET_USD": Decimal("1"),
                "DEV_TOTAL_BUDGET_USD": Decimal("5"),
            },
        ),
        (
            "RUNWARE_MODEL_L3",
            {
                "LLM_MODE": "live",
                "RUNWARE_API_KEY": STAND_IN_CREDENTIAL,
                "PROJECT_BUDGET_USD": Decimal("1"),
                "DEV_TOTAL_BUDGET_USD": Decimal("5"),
                "MODEL_CONFIG_PATH": Path(__file__),
                "RUNWARE_MODEL_L3": "",
            },
        ),
        ("PROJECT_BUDGET_USD", {"PROJECT_BUDGET_USD": Decimal("-0.01")}),
        (
            "PROJECT_BUDGET_USD",
            {"PROJECT_BUDGET_USD": Decimal("6"), "DEV_TOTAL_BUDGET_USD": Decimal("5")},
        ),
        # The development authorization of record is 5 USD (ADR-0008): a larger
        # figure is refused at start-up.
        ("DEV_TOTAL_BUDGET_USD", {"DEV_TOTAL_BUDGET_USD": Decimal("5.01")}),
        # Not a number: the value would defeat every cap.
        ("PROJECT_BUDGET_USD", {"PROJECT_BUDGET_USD": Decimal("NaN")}),
        ("PROJECT_BUDGET_USD", {"PROJECT_BUDGET_USD": Decimal("sNaN")}),
        ("PROJECT_BUDGET_USD", {"PROJECT_BUDGET_USD": Decimal("Infinity")}),
        # Finite as a decimal, absurd as a budget.
        ("PROJECT_BUDGET_USD", {"PROJECT_BUDGET_USD": Decimal("1E+400")}),
        ("DEV_TOTAL_BUDGET_USD", {"DEV_TOTAL_BUDGET_USD": Decimal("-Infinity")}),
        ("DEV_TOTAL_BUDGET_USD", {"DEV_TOTAL_BUDGET_USD": "5"}),
        ("MAX_PHOTOS", {"MAX_PHOTOS": 201}),
        ("MAX_PHOTOS", {"MAX_PHOTOS": 0}),
        ("MAX_PHOTOS", {"MAX_PHOTOS": True}),
        ("MAX_BOOK_PAGES", {"MAX_BOOK_PAGES": 81}),
        ("MAX_BOOK_PAGES", {"MAX_BOOK_PAGES": 1}),
        ("MAX_LLM_ATTEMPTS", {"MAX_LLM_ATTEMPTS": 0}),
        ("MAX_SYSTEM_STEPS", {"MAX_SYSTEM_STEPS": 0}),
        ("MEDIA_ROOT_PRIVATE", {"MEDIA_ROOT_PRIVATE": Path("relative/media")}),
        ("MEDIA_ROOT_PRIVATE", {"MEDIA_ROOT_PRIVATE": Path("/srv/static/media")}),
        (
            "CSRF_TRUSTED_ORIGINS",
            {
                "SETTINGS_PROFILE": "production",
                "CSRF_TRUSTED_ORIGINS": ["http://x.example"],
                "SECURE_PROXY_SSL_HEADER": PROXY_HEADER,
                "SESSION_COOKIE_SECURE": True,
            },
        ),
        (
            "SECURE_PROXY_SSL_HEADER",
            {"SETTINGS_PROFILE": "production", "SESSION_COOKIE_SECURE": True},
        ),
        (
            "SESSION_COOKIE_SECURE",
            {"SETTINGS_PROFILE": "production", "SECURE_PROXY_SSL_HEADER": PROXY_HEADER},
        ),
        (
            "DEBUG",
            {
                "SETTINGS_PROFILE": "production",
                "DEBUG": True,
                "SECURE_PROXY_SSL_HEADER": PROXY_HEADER,
                "SESSION_COOKIE_SECURE": True,
            },
        ),
        # Accounts: how an account may be made, and never without a checked passphrase.
        ("SIGNUP_MODE", {"SIGNUP_MODE": "public"}),
        (
            "SIGNUP_MODE",
            {
                "SETTINGS_PROFILE": "production",
                "SIGNUP_MODE": "open",
                "SECURE_PROXY_SSL_HEADER": PROXY_HEADER,
                "SESSION_COOKIE_SECURE": True,
            },
        ),
        ("AUTH_PASSWORD_VALIDATORS", {"AUTH_PASSWORD_VALIDATORS": []}),
        ("INVITE_VALID_DAYS", {"INVITE_VALID_DAYS": 0}),
        # Production: both cookies over TLS only, and the session cookie out of
        # reach of every script.
        (
            "CSRF_COOKIE_SECURE",
            {
                "SETTINGS_PROFILE": "production",
                "SECURE_PROXY_SSL_HEADER": PROXY_HEADER,
                "SESSION_COOKIE_SECURE": True,
                "CSRF_COOKIE_SECURE": False,
            },
        ),
        (
            "SESSION_COOKIE_HTTPONLY",
            {
                "SETTINGS_PROFILE": "production",
                "SECURE_PROXY_SSL_HEADER": PROXY_HEADER,
                "SESSION_COOKIE_SECURE": True,
                "SESSION_COOKIE_HTTPONLY": False,
            },
        ),
        # A cap that is not an integer at all is named as such, not as a
        # number below one.
        ("MAX_PROJECT_TOKENS: must be an integer", {"MAX_PROJECT_TOKENS": "many"}),
        ("MAX_PROJECT_TOKENS: must be an integer", {"MAX_PROJECT_TOKENS": True}),
        # The context budget of one call of L4: nothing to hold the input
        # with is a deployment refused before it starts (A11, PR-13).
        ("L4_INPUT_TOKENS", {"L4_INPUT_TOKENS": 0}),
        # The budget of one call of L2, the reserve its answer keeps and the
        # chunks its corpus may be split into (PR-09).
        ("L2_INPUT_TOKENS", {"L2_INPUT_TOKENS": 0}),
        ("L2_INPUT_TOKENS", {"L2_INPUT_TOKENS": True}),
        ("L2_OUTPUT_TOKENS", {"L2_OUTPUT_TOKENS": 0}),
        ("L2_OUTPUT_TOKENS", {"L2_OUTPUT_TOKENS": "many"}),
        ("L2_MAX_CHUNKS", {"L2_MAX_CHUNKS": 0}),
        # The reserve is taken out of the budget of the same call.
        ("L2_OUTPUT_TOKENS: larger than L2_INPUT_TOKENS", {"L2_OUTPUT_TOKENS": 200_001}),
    ],
)
def test_each_rule_rejects_one_broken_value(needle, overrides):
    rule(needle, **overrides)


def test_the_budget_of_one_call_is_a_positive_cap():
    rule("L3_INPUT_BYTES", **{"L3_INPUT_BYTES": 0})


@pytest.mark.parametrize(("mode", "value"), [("LLM_MODE", "live"), ("ART_PROVIDER", "runware")])
def test_a_paid_mode_requires_a_key_a_budget_and_a_model_configuration(mode, value):
    problems = config.validate_settings(valid(**{mode: value}))
    assert [problem.split(":")[0] for problem in problems] == [
        "RUNWARE_API_KEY",
        "PROJECT_BUDGET_USD",
        "DEV_TOTAL_BUDGET_USD",
        "MODEL_CONFIG_PATH",
    ]


@pytest.mark.parametrize("value", ["", "   ", "\t"])
def test_a_whitespace_model_setting_is_no_model(value):
    """A setting of blanks is a setting of nothing: the live mode is refused
    as without a model, the same blank the analysis reads."""
    problems = config.validate_settings(valid(LLM_MODE="live", RUNWARE_MODEL_L1=value))
    assert "RUNWARE_MODEL_L1: required when LLM_MODE is live" in problems, problems
    assert config.validate_settings(valid(RUNWARE_MODEL_L1=value)) == []


def test_an_art_model_is_required_for_the_paid_art_provider(tmp_path):
    model_config = tmp_path / "models.json"
    model_config.write_text("{}", encoding="utf-8")
    problems = config.validate_settings(
        valid(
            ART_PROVIDER="runware",
            RUNWARE_API_KEY=STAND_IN_CREDENTIAL,
            PROJECT_BUDGET_USD=Decimal("1"),
            DEV_TOTAL_BUDGET_USD=Decimal("5"),
            MODEL_CONFIG_PATH=model_config,
            RUNWARE_ART_COMPLEX_MODEL="",
        )
    )
    assert [problem.split(":")[0] for problem in problems] == ["RUNWARE_ART_COMPLEX_MODEL"]


def test_debug_mode_allows_localhosts_and_a_shorter_key():
    namespace = valid(
        DEBUG=True, ALLOWED_HOSTS=[], SECRET_KEY=filler(32), MAX_PHOTOS=25, MAX_BOOK_PAGES=12
    )
    assert config.validate_settings(namespace) == []


def test_caps_may_go_down_but_never_above_the_owner_approved_values():
    assert config.validate_settings(valid(MAX_PHOTOS=1, MAX_BOOK_PAGES=2)) == []


def test_the_development_authorization_is_the_record_and_never_above_it():
    """(the spend cap of the spec, 06:22 and 08:17) The development
    authorization of record is 5 USD (ADR-0008): the boundary itself stands,
    a larger figure is refused at start-up and names the record."""
    assert config.validate_settings(valid(DEV_TOTAL_BUDGET_USD=Decimal("5.00"))) == []
    assert config.validate_settings(valid(DEV_TOTAL_BUDGET_USD=Decimal("4.99"))) == []
    problems = config.validate_settings(valid(DEV_TOTAL_BUDGET_USD=Decimal("5.01")))
    assert len(problems) == 1
    assert problems[0].startswith("DEV_TOTAL_BUDGET_USD:")
    assert "authorization of record" in problems[0] and "5.00 USD" in problems[0]


def test_live_mode_with_everything_present_is_accepted(tmp_path):
    model_config = tmp_path / "models.json"
    model_config.write_text("{}", encoding="utf-8")
    namespace = valid(
        LLM_MODE="live",
        ART_PROVIDER="runware",
        RUNWARE_API_KEY=STAND_IN_CREDENTIAL,
        PROJECT_BUDGET_USD=Decimal("0.25"),
        DEV_TOTAL_BUDGET_USD=Decimal("5.00"),
        MODEL_CONFIG_PATH=model_config,
    )
    assert config.validate_settings(namespace) == []


def test_a_production_profile_passes_with_tls_settings():
    namespace = valid(
        SETTINGS_PROFILE="production",
        ALLOWED_HOSTS=["book.example", "127.0.0.1", "[::1]"],
        CSRF_TRUSTED_ORIGINS=["https://book.example"],
        SECURE_PROXY_SSL_HEADER=PROXY_HEADER,
        SESSION_COOKIE_SECURE=True,
    )
    assert config.validate_settings(namespace) == []


def test_a_paid_production_deployment_needs_no_development_authorisation():
    """On the server the project budget is the only cap; the development
    authorisation belongs to development."""
    namespace = valid(
        SETTINGS_PROFILE="production",
        CSRF_TRUSTED_ORIGINS=["https://book.example"],
        SECURE_PROXY_SSL_HEADER=PROXY_HEADER,
        SESSION_COOKIE_SECURE=True,
        LLM_MODE="live",
        ART_PROVIDER="runware",
        RUNWARE_API_KEY=STAND_IN_CREDENTIAL,
        PROJECT_BUDGET_USD=Decimal("1"),
        MODEL_CONFIG_PATH=Path(__file__),
    )
    assert config.validate_settings(namespace) == []


def test_http_origins_are_accepted_when_the_tls_redirect_is_off():
    namespace = valid(
        SETTINGS_PROFILE="production",
        SECURE_SSL_REDIRECT=False,
        CSRF_TRUSTED_ORIGINS=["http://localhost:8000"],
        SECURE_PROXY_SSL_HEADER=PROXY_HEADER,
        SESSION_COOKIE_SECURE=True,
    )
    assert config.validate_settings(namespace) == []


# --- The profiles as real processes -------------------------------------------

PRODUCTION_COMPLETE = {
    "DJANGO_SECRET_KEY": filler(60),
    "ALLOWED_HOSTS": "book.example",
}


def check(settings_module: str, env: dict[str, str]):
    return run_process(settings_module, env, "manage.py", "check")


def test_production_refuses_to_start_without_a_signing_key():
    result = check(
        "travelbook.settings.production", {"DJANGO_SECRET_KEY": "", "ALLOWED_HOSTS": "book.example"}
    )
    assert result.returncode != 0
    # Either Django itself or the project validation refuses the empty value.
    assert "SECRET_KEY" in result.stderr


def test_production_refuses_to_start_without_allowed_hosts():
    result = check(
        "travelbook.settings.production", {"DJANGO_SECRET_KEY": filler(60), "ALLOWED_HOSTS": ""}
    )
    assert result.returncode != 0
    assert "ALLOWED_HOSTS" in result.stderr


def test_production_starts_with_a_complete_configuration(tmp_path):
    result = check(
        "travelbook.settings.production",
        {**PRODUCTION_COMPLETE, "MEDIA_ROOT_PRIVATE": str(tmp_path / "private")},
    )
    assert result.returncode == 0, result.stderr


def test_the_production_profile_keeps_the_invitation_gate_whatever_the_environment_says(tmp_path):
    """``SIGNUP_MODE`` is fixed in the production profile and read from nowhere
    (ADR-0027): the variable is not an input of that profile."""
    result = run_process(
        "travelbook.settings.production",
        {
            **PRODUCTION_COMPLETE,
            "SIGNUP_MODE": "open",
            "MEDIA_ROOT_PRIVATE": str(tmp_path / "private"),
        },
        "-c",
        "import travelbook.settings.production as m; print(m.SIGNUP_MODE)",
    )
    assert result.returncode == 0, result.stderr
    assert last_line(result) == "invite"


def test_the_development_profile_reads_the_mode_from_the_environment(tmp_path):
    """Where a person works on their own machine, the variable is read. The
    process is pointed away from the developer's own files: at an ``.env``
    file that does not exist, and at a key file in the temporary directory."""
    result = run_process(
        "travelbook.settings.local",
        {
            "SIGNUP_MODE": "invite",
            "INVITE_VALID_DAYS": "3",
            "TRAVELBOOK_ENV_FILE": str(tmp_path / "none.env"),
            "TRAVELBOOK_LOCAL_KEY_FILE": str(tmp_path / "key"),
        },
        "-c",
        "import travelbook.settings.local as m; print(m.SIGNUP_MODE, m.INVITE_VALID_DAYS)",
    )
    assert result.returncode == 0, result.stderr
    assert last_line(result) == "invite 3"


def test_live_mode_refuses_to_start_without_a_budget():
    result = check(
        "travelbook.settings.production",
        {**PRODUCTION_COMPLETE, "LLM_MODE": "live", "RUNWARE_API_KEY": STAND_IN_CREDENTIAL},
    )
    assert result.returncode != 0
    assert "PROJECT_BUDGET_USD" in result.stderr


def test_live_mode_refuses_to_start_without_the_model_snapshot(tmp_path):
    """The dated snapshot of the models is a file of the repository, read at
    start-up. A process pointed away from it does not start in live mode."""
    result = check(
        "travelbook.settings.production",
        {
            **PRODUCTION_COMPLETE,
            "LLM_MODE": "live",
            "RUNWARE_API_KEY": STAND_IN_CREDENTIAL,
            "PROJECT_BUDGET_USD": "5.00",
            "MODEL_CONFIG_PATH": str(tmp_path / "none.json"),
        },
    )
    assert result.returncode != 0
    assert "MODEL_CONFIG_PATH" in result.stderr


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("PROJECT_BUDGET_USD", "abc", "must be a decimal amount"),
        ("PROJECT_BUDGET_USD", "Infinity", "must be a finite amount"),
        ("PROJECT_BUDGET_USD", "NaN", "must be a finite amount"),
        ("PROJECT_BUDGET_USD", "1e400", "must be a plain decimal amount"),
        ("DEV_TOTAL_BUDGET_USD", "1,5", "must be a decimal amount"),
        ("MAX_LLM_CALLS", "1.5", "must be an integer"),
        ("MAX_PROJECT_TOKENS", "many", "must be an integer"),
    ],
)
def test_a_malformed_number_stops_the_process_with_a_readable_message(name, value, message):
    result = run_process(
        "travelbook.settings.base", {name: value}, "-c", "import travelbook.settings.base"
    )
    assert result.returncode != 0
    assert name in result.stderr and message in result.stderr


def test_a_bad_budget_of_l2_stops_the_start_up(tmp_path):
    """The token budgets of L2 are validated when Django starts, in every
    process (PR-09): a bad value is refused before the first job reads it, not
    as the failure of that job."""
    result = check(
        "travelbook.settings.production",
        {
            **PRODUCTION_COMPLETE,
            "L2_OUTPUT_TOKENS": "0",
            "MEDIA_ROOT_PRIVATE": str(tmp_path / "private"),
        },
    )
    assert result.returncode != 0
    assert "L2_OUTPUT_TOKENS" in result.stderr


def test_a_budget_of_l2_that_holds_no_call_stops_the_start_up(tmp_path):
    """``L2_INPUT_TOKENS - L2_OUTPUT_TOKENS`` must hold the system message and
    the contract of one call, and holding exactly them is not enough (what
    the plan refuses at run time, the start-up refuses too): the process
    refuses to start naming both settings (PR-09). The values pass the check
    of the settings themselves, which refuses only a reserve above the
    budget."""
    from travelbook.knowledge.apps import tokens_before_any_photo

    needed = tokens_before_any_photo()
    result = check(
        "travelbook.settings.production",
        {
            **PRODUCTION_COMPLETE,
            "L2_INPUT_TOKENS": str(needed + 16),
            "L2_OUTPUT_TOKENS": "16",
            "MEDIA_ROOT_PRIVATE": str(tmp_path / "private"),
        },
    )
    assert result.returncode != 0
    assert "L2_INPUT_TOKENS" in result.stderr and "L2_OUTPUT_TOKENS" in result.stderr


def test_a_relative_path_is_taken_from_the_project_root(tmp_path):
    """A relative path in the environment resolves against the project root,
    whatever the working directory of the process is."""
    assert settings.MODEL_CONFIG_PATH == REPO / "config" / "runware_models.json"
    assert settings.TRAVELBOOK_FONT_ROOT == REPO / ".fonts"
    result = run_process(
        "travelbook.settings.test",
        # The project is importable through PYTHONPATH; the working directory is elsewhere.
        {"MODEL_CONFIG_PATH": "models/x.json", "PYTHONPATH": str(REPO)},
        "-c",
        "import travelbook.settings.test as m; print(m.MODEL_CONFIG_PATH)",
        cwd=tmp_path,
    )
    assert Path(last_line(result)) == REPO / "models" / "x.json"


def test_an_env_file_is_read_by_the_local_profile_only(tmp_path):
    """A leftover .env must not switch production to a paid mode; locally it
    is a convenience, and a real variable still wins over it."""
    env_file = tmp_path / "settings.env"
    env_file.write_text("MAX_PHOTOS=7\nLLM_MODE=live\n", encoding="utf-8")

    read = run_process(
        "travelbook.settings.local",
        {"TRAVELBOOK_ENV_FILE": str(env_file)},
        "-c",
        "import travelbook.settings.local as m; print(m.MAX_PHOTOS, m.LLM_MODE)",
    )
    assert last_line(read) == "7 live"

    wins = run_process(
        "travelbook.settings.local",
        {"TRAVELBOOK_ENV_FILE": str(env_file), "MAX_PHOTOS": "9"},
        "-c",
        "import travelbook.settings.local as m; print(m.MAX_PHOTOS)",
    )
    assert last_line(wins) == "9"

    ignored = run_process(
        "travelbook.settings.production",
        {**PRODUCTION_COMPLETE, "TRAVELBOOK_ENV_FILE": str(env_file)},
        "-c",
        "import travelbook.settings.production as m; print(m.MAX_PHOTOS, m.LLM_MODE)",
    )
    assert last_line(ignored) == "200 offline"


def test_probes_are_not_redirected_while_pages_are(client, db, private_media):
    """Production redirects plain HTTP, except for the two probes."""
    private_media.mkdir()
    with override_settings(
        SECURE_SSL_REDIRECT=True,
        SECURE_REDIRECT_EXEMPT=production_settings.SECURE_REDIRECT_EXEMPT,
    ):
        for path in ("/healthz", "/healthz/", "/readyz", "/readyz/"):
            assert client.get(path).status_code == 200
        # Any other path is sent to HTTPS.
        page = client.get("/")
        assert page.status_code == 301
        assert page.url == "https://testserver/"


def test_the_production_profile_ships_the_exemption_and_the_redirect():
    assert production_settings.SECURE_SSL_REDIRECT is True
    assert sorted(production_settings.SECURE_REDIRECT_EXEMPT) == ["^healthz/?$", "^readyz/?$"]


def test_the_local_profile_keeps_one_generated_key(tmp_path):
    """Without a configured key, the local profile generates one and reuses it."""
    snippet = (
        "import travelbook.settings.local as m; s = m.SECRET_KEY;"
        " print(s.startswith('local-only-') and len(s) >= 50)"
    )
    first_file = tmp_path / "a" / "key"
    second_file = tmp_path / "b" / "key"
    keys = set()
    for key_file in (first_file, first_file, second_file):
        result = run_process(
            "travelbook.settings.local",
            {"DJANGO_SECRET_KEY": "", "TRAVELBOOK_LOCAL_KEY_FILE": str(key_file)},
            "-c",
            snippet,
        )
        assert last_line(result) == "True"
        keys.add(key_file.read_text(encoding="utf-8"))
    assert len(keys) == 2  # the same file gives the same key, another file another key


def test_a_configured_key_is_used_as_is_by_the_local_profile(tmp_path):
    key_file = tmp_path / "key"
    result = run_process(
        "travelbook.settings.local",
        {"DJANGO_SECRET_KEY": filler(64), "TRAVELBOOK_LOCAL_KEY_FILE": str(key_file)},
        "-c",
        "import travelbook.settings.local as m; print(len(m.SECRET_KEY))",
    )
    assert last_line(result) == "64"
    assert not key_file.exists()


@pytest.mark.skipif(os.name != "posix", reason="file modes are a POSIX property")
def test_the_generated_key_file_is_readable_by_the_owner_only(tmp_path):
    key_file = tmp_path / "key"
    run_process(
        "travelbook.settings.local",
        {"DJANGO_SECRET_KEY": "", "TRAVELBOOK_LOCAL_KEY_FILE": str(key_file)},
        "-c",
        "import travelbook.settings.local",
    )
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600


# --- Which profile a process gets when it was not told -------------------------


def test_a_server_or_worker_process_never_falls_back_to_the_development_profile():
    """The WSGI and Celery entry points default to the production settings, which
    refuse to start without a signing key; a process that was not configured
    must not run with debug on."""
    server = run_process(None, {}, "-c", "import travelbook.wsgi")
    assert server.returncode != 0
    assert "SECRET_KEY" in server.stderr

    worker = last_line(
        run_process(
            None,
            {},
            "-c",
            "import travelbook.celery, os; print(os.environ['DJANGO_SETTINGS_MODULE'])",
        )
    )
    assert worker == "travelbook.settings.production"


def test_the_command_line_defaults_to_the_local_profile(tmp_path):
    # Only the local profile reads an environment file: a value that it alone
    # can reject proves which profile the command line chose.
    env_file = tmp_path / "settings.env"
    env_file.write_text("MAX_LLM_CALLS=1.5\n", encoding="utf-8")
    result = run_process(None, {"TRAVELBOOK_ENV_FILE": str(env_file)}, "manage.py", "check")
    assert result.returncode != 0
    assert "MAX_LLM_CALLS" in result.stderr and "must be an integer" in result.stderr

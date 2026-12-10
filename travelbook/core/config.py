"""Validation of the runtime configuration.

Runs once when Django starts (``travelbook.apps``), in every process: web,
worker and management commands. A wrong or unsafe configuration fails fast
with a readable message instead of failing on the first request or, worse,
on the first paid call.

Rules follow spec/00 (owner-approved caps), spec/06 (configuration and
security) and spec/07 (live calls need explicit authorization).
"""

import os
from decimal import Decimal
from pathlib import Path

# Owner-approved MVP caps: configurable downward for tests, never upward.
PHOTO_CAP = 200
BOOK_PAGE_CAP = 80

# The development authorization of record (ADR-0008, the ledger file; spec/08:
# unchanged and shared across local and deployed tests): ``DEV_TOTAL_BUDGET_USD``
# may name it or less, never more -- a larger figure is refused at start-up.
AUTHORIZED_DEV_TOTAL_USD = Decimal("5.00")

LLM_MODES = ("offline", "live")
ART_PROVIDERS = ("local", "runware")
# How an account is made: by anyone, or only with an invitation.
SIGNUP_MODES = ("open", "invite")

# Caps that must be positive integers. ``None`` means "not configured".
_POSITIVE_CAPS = (
    "MAX_LLM_CALLS",
    "MAX_PROJECT_TOKENS",
    "MAX_LLM_ATTEMPTS",
    "MAX_VISION_CONCURRENCY",
    "MAX_TEXT_CONCURRENCY",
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
    "MAX_ART_ATTEMPTS",
    "MAX_ART_CONCURRENCY",
    # The context budget of one call of L4 (PR-13), in estimated tokens.
    "L4_INPUT_TOKENS",
    # Jobs (PR-05): a lease, the attempts of a job, its waits — whole seconds.
    "JOBS_LEASE_SECONDS",
    "JOBS_MAX_ATTEMPTS",
    "JOBS_RETRY_BASE_SECONDS",
    "JOBS_RETRY_MAX_SECONDS",
    "JOBS_RESEND_AFTER",
    # Lane B — PR-09: the budget of one call of L2, the reserve its answer
    # keeps, and the chunks its corpus may be split into.
    "L2_INPUT_TOKENS",
    "L2_OUTPUT_TOKENS",
    "L2_MAX_CHUNKS",
)

# Markers of a key that was never meant for a real deployment: what Django's
# start project generates, what examples show, and what the local profile writes.
_INSECURE_KEY_MARKERS = ("django-insecure-", "changeme", "example", "placeholder", "local-only-")
# A key with fewer different characters is a pattern, not a secret.
_MINIMUM_DIFFERENT_CHARACTERS = 16
# The cap of the development authorisation applies to every paid mode that is
# not the deployment itself.
_PRODUCTION_PROFILE = "production"

_STATIC_DIRS = ("STATIC_ROOT",)


def _is_relative_to(path: Path, other: Path) -> bool:
    try:
        path.resolve().relative_to(other.resolve())
        return True
    except (ValueError, OSError):
        return False


def _is_well_formed_host(host: str) -> bool:
    """No port and no bare IPv6: Django compares the host name without its port.

    An entry with a port can never match a request; an IPv6 address must be
    bracketed, as in ``[::1]``, or Django cannot split host and port.
    """
    return "]" in host if host.startswith("[") else ":" not in host


def _is_whole(value) -> bool:
    """A whole number, and not the boolean that is one in disguise."""
    return isinstance(value, int) and not isinstance(value, bool)


def validate_settings(settings) -> list[str]:
    """Return one human-readable line per problem; empty when usable."""
    problems = []
    debug = bool(getattr(settings, "DEBUG", False))

    # Secret key: required everywhere; strict outside debug mode.
    key = str(getattr(settings, "SECRET_KEY", "") or "")
    if not key:
        problems.append("DJANGO_SECRET_KEY: required (set the environment variable)")
    elif len(key) < 32:
        problems.append("DJANGO_SECRET_KEY: shorter than 32 characters")
    elif not debug:
        if len(key) < 50 or any(marker in key.lower() for marker in _INSECURE_KEY_MARKERS):
            problems.append("DJANGO_SECRET_KEY: too short or a known placeholder for production")
        elif len(set(key)) < _MINIMUM_DIFFERENT_CHARACTERS:
            problems.append(
                "DJANGO_SECRET_KEY: fewer than "
                f"{_MINIMUM_DIFFERENT_CHARACTERS} different characters, a pattern and not a secret"
            )

    # Hosts: exact values only outside debug mode. A leading dot or an
    # asterisk would accept any subdomain, which the specification forbids.
    hosts = list(getattr(settings, "ALLOWED_HOSTS", []) or [])
    if any(not _is_well_formed_host(str(host)) for host in hosts):
        problems.append(
            "ALLOWED_HOSTS: no port numbers and no bare IPv6 addresses "
            "(write [2001:db8::1] for an address)"
        )
    if not debug:
        if not hosts:
            problems.append("ALLOWED_HOSTS: required outside debug mode")
        if any("*" in host for host in hosts):
            problems.append("ALLOWED_HOSTS: wildcards are not allowed outside debug mode")
        if any(host.strip().startswith(".") for host in hosts):
            problems.append("ALLOWED_HOSTS: leading-dot subdomain patterns are not allowed")

    # Modes.
    llm_mode = getattr(settings, "LLM_MODE", "offline")
    if llm_mode not in LLM_MODES:
        problems.append(f"LLM_MODE: must be one of {LLM_MODES}, got {llm_mode!r}")
    art_provider = getattr(settings, "ART_PROVIDER", "local")
    if art_provider not in ART_PROVIDERS:
        problems.append(f"ART_PROVIDER: must be one of {ART_PROVIDERS}, got {art_provider!r}")

    # Accounts: the deployment admits invitations only (spec/08); a passphrase
    # is always checked; an invitation always expires.
    production = getattr(settings, "SETTINGS_PROFILE", None) == _PRODUCTION_PROFILE
    signup_mode = getattr(settings, "SIGNUP_MODE", None)
    if signup_mode not in SIGNUP_MODES:
        problems.append(f"SIGNUP_MODE: must be one of {SIGNUP_MODES}, got {signup_mode!r}")
    elif production and signup_mode != "invite":
        problems.append("SIGNUP_MODE: the production profile admits invitations only")
    if not getattr(settings, "AUTH_PASSWORD_VALIDATORS", None):
        problems.append("AUTH_PASSWORD_VALIDATORS: at least one validator is required")
    invite_days = getattr(settings, "INVITE_VALID_DAYS", None)
    if isinstance(invite_days, bool) or not isinstance(invite_days, int) or invite_days <= 0:
        problems.append("INVITE_VALID_DAYS: must be a positive integer")

    # Paid calls: a key, a budget and an existing model configuration file.
    # Its contents are verified from PR-06 on, when the gateway loads it.
    base_url = str(getattr(settings, "RUNWARE_BASE_URL", "") or "")
    if base_url and not base_url.startswith("https://"):
        problems.append("RUNWARE_BASE_URL: must use https")
    paid_llm = llm_mode == "live"
    paid_art = art_provider == "runware"
    if paid_llm or paid_art:
        if not getattr(settings, "RUNWARE_API_KEY", ""):
            problems.append("RUNWARE_API_KEY: required for a paid mode")
        budget = getattr(settings, "PROJECT_BUDGET_USD", None)
        if budget is None:
            problems.append(
                "PROJECT_BUDGET_USD: unset, so live calls are blocked; set a cap to allow them"
            )
        if not production and getattr(settings, "DEV_TOTAL_BUDGET_USD", None) is None:
            # Outside the deployment the cap is the development authorisation:
            # a paid run must name it, so that the project budget cannot exceed
            # it unnoticed.
            problems.append(
                "DEV_TOTAL_BUDGET_USD: required for a paid mode outside the production profile"
            )
        model_config = getattr(settings, "MODEL_CONFIG_PATH", None)
        if not model_config or not Path(model_config).is_file():
            problems.append("MODEL_CONFIG_PATH: must point to an existing file in a paid mode")
    if paid_llm:
        for role in ("L1", "L2", "L3", "L4", "L5"):
            model = getattr(settings, f"RUNWARE_MODEL_{role}", "")
            if not isinstance(model, str) or not model.strip():
                # Whitespace is no model: the same blank the analysis reads.
                problems.append(f"RUNWARE_MODEL_{role}: required when LLM_MODE is live")
    if paid_art:
        for name in ("RUNWARE_ART_SIMPLE_MODEL", "RUNWARE_ART_COMPLEX_MODEL"):
            if not getattr(settings, name, ""):
                problems.append(f"{name}: required when ART_PROVIDER is runware")

    # Money: a finite plain decimal, never negative, project cap inside the cap.
    budgets = {}
    for name in ("PROJECT_BUDGET_USD", "DEV_TOTAL_BUDGET_USD"):
        value = getattr(settings, name, None)
        if value is None:
            continue
        if (
            not isinstance(value, Decimal)
            or not value.is_finite()
            # ``1E+400`` is finite as a decimal and absurd as a budget.
            or value.as_tuple().exponent > 0
        ):
            # ``NaN`` compares false against every cap and ``Infinity`` against itself.
            problems.append(f"{name}: must be a finite decimal amount")
        elif value < 0:
            problems.append(f"{name}: must be a non-negative decimal amount")
        else:
            budgets[name] = value
    project_cap = budgets.get("PROJECT_BUDGET_USD")
    development_cap = budgets.get("DEV_TOTAL_BUDGET_USD")
    if project_cap is not None and development_cap is not None and project_cap > development_cap:
        problems.append("PROJECT_BUDGET_USD: larger than DEV_TOTAL_BUDGET_USD")
    if development_cap is not None and development_cap > AUTHORIZED_DEV_TOTAL_USD:
        problems.append(
            f"DEV_TOTAL_BUDGET_USD: above the authorization of record, "
            f"{format(AUTHORIZED_DEV_TOTAL_USD, 'f')} USD (ADR-0008)"
        )

    # Caps: positive integers, and the two owner-approved ceilings.
    for name in _POSITIVE_CAPS:
        value = getattr(settings, name, None)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
            problems.append(f"{name}: must be an integer, got {value!r}")
        elif value is not None and value < 1:
            problems.append(f"{name}: must be at least 1, got {value}")
    # The answer of one call of L2 is reserved out of the budget of the same
    # call: a reserve above the budget leaves nothing for the input, and every
    # grouping would fail at its first call. Both values are compared only
    # where each is a usable number at all; a value that is not is named above.
    budget = getattr(settings, "L2_INPUT_TOKENS", None)
    reserve = getattr(settings, "L2_OUTPUT_TOKENS", None)
    usable = (
        isinstance(budget, int)
        and not isinstance(budget, bool)
        and budget >= 1
        and isinstance(reserve, int)
        and not isinstance(reserve, bool)
        and reserve >= 1
    )
    if usable and reserve > budget:
        problems.append("L2_OUTPUT_TOKENS: larger than L2_INPUT_TOKENS")
    photos = getattr(settings, "MAX_PHOTOS", None)
    if not isinstance(photos, int) or isinstance(photos, bool) or not 1 <= photos <= PHOTO_CAP:
        problems.append(f"MAX_PHOTOS: must be between 1 and {PHOTO_CAP}, got {photos!r}")
    pages = getattr(settings, "MAX_BOOK_PAGES", None)
    if not isinstance(pages, int) or isinstance(pages, bool) or not 2 <= pages <= BOOK_PAGE_CAP:
        problems.append(f"MAX_BOOK_PAGES: must be between 2 and {BOOK_PAGE_CAP}, got {pages!r}")
    # Jobs: a wait before a retry starts at its base and never passes the
    # retry cap, so the cap is not below the base. A handler that hangs is
    # stopped at the soft limit and its worker process at the hard one.
    retry_base = getattr(settings, "JOBS_RETRY_BASE_SECONDS", None)
    retry_cap = getattr(settings, "JOBS_RETRY_MAX_SECONDS", None)
    if _is_whole(retry_base) and _is_whole(retry_cap) and retry_cap < retry_base:
        problems.append("JOBS_RETRY_MAX_SECONDS: must not be below JOBS_RETRY_BASE_SECONDS")
    soft = getattr(settings, "CELERY_TASK_SOFT_TIME_LIMIT", None)
    hard = getattr(settings, "CELERY_TASK_TIME_LIMIT", None)
    if _is_whole(soft) and _is_whole(hard) and soft >= hard:
        problems.append("CELERY_TASK_TIME_LIMIT: must be longer than CELERY_TASK_SOFT_TIME_LIMIT")

    # Private storage: absolute, and never inside a directory that is served.
    private_root = getattr(settings, "MEDIA_ROOT_PRIVATE", None)
    if not private_root or not os.path.isabs(str(private_root)):
        problems.append("MEDIA_ROOT_PRIVATE: must be an absolute path")
    else:
        for name in _STATIC_DIRS:
            served = getattr(settings, name, None)
            if served and _is_relative_to(Path(private_root), Path(served)):
                problems.append(f"MEDIA_ROOT_PRIVATE: must not be inside {name}")

    # Production profile: TLS and cookies.
    if production:
        if getattr(settings, "DEBUG", False):
            problems.append("DEBUG: must be off in the production profile")
        redirect = getattr(settings, "SECURE_SSL_REDIRECT", True)
        origins = list(getattr(settings, "CSRF_TRUSTED_ORIGINS", []) or [])
        # Without the redirect (a local Compose smoke test without a proxy)
        # plain http origins are acceptable; otherwise TLS is required.
        if redirect and any(not origin.startswith("https://") for origin in origins):
            problems.append("CSRF_TRUSTED_ORIGINS: every origin must be https in production")
        if not getattr(settings, "SECURE_PROXY_SSL_HEADER", None):
            problems.append("SECURE_PROXY_SSL_HEADER: required in the production profile")
        # Both cookies over TLS only, and the session cookie out of reach of scripts.
        for name in ("SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE", "SESSION_COOKIE_HTTPONLY"):
            if not getattr(settings, name, False):
                problems.append(f"{name}: required in the production profile")

    return problems

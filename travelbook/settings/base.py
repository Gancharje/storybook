"""Environment-driven settings. The names are a stable interface (spec/06).

Every value comes from the environment. A local ``.env`` file is read for
development only and never overrides a real environment variable. No secret
is stored in this module or in the repository.
"""

import os
from decimal import Decimal, InvalidOperation
from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parents[2]

SETTINGS_PROFILE = "base"

env = environ.Env()
# The untracked ``.env`` file is a convenience for the local profile only. A
# test or production process takes nothing from a file that happens to sit next
# to the code; it reads real environment variables. Real variables always win.
_PROFILE = os.environ.get("DJANGO_SETTINGS_MODULE", "")
_configured = os.environ.get("TRAVELBOOK_ENV_FILE", "").strip()
ENV_FILE = BASE_DIR / _configured if _configured else BASE_DIR / ".env"
if _PROFILE.endswith(".local") and ENV_FILE.is_file():
    env.read_env(ENV_FILE)


def _raw(name):
    """The variable as written in the environment; an empty string means unset."""
    return os.environ.get(name, "").strip()


def _path(name, default):
    """A path from the environment; a relative value is taken from the project root."""
    raw = _raw(name)
    return BASE_DIR / raw if raw else default


def _optional_int(name, default=None):
    raw = _raw(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        raise ImproperlyConfigured(f"{name} must be an integer, got {raw!r}") from None


def _money(name, default=None):
    """A finite decimal amount of money, or ``default`` when the variable is unset."""
    raw = _raw(name)
    if not raw:
        return default
    try:
        amount = Decimal(raw)
    except InvalidOperation:
        raise ImproperlyConfigured(f"{name} must be a decimal amount, got {raw!r}") from None
    if "e" in raw.lower():
        # ``1e400`` is a finite decimal and absurd as a budget: plain numbers only.
        raise ImproperlyConfigured(f"{name} must be a plain decimal amount, got {raw!r}")
    if not amount.is_finite():
        # ``NaN`` and ``Infinity`` parse as decimals and would defeat every cap.
        raise ImproperlyConfigured(f"{name} must be a finite amount, got {raw!r}")
    return amount


# Django core

SECRET_KEY = env.str("DJANGO_SECRET_KEY", default="")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[])
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

INSTALLED_APPS = [
    # Project: validates the configuration when Django starts.
    "travelbook.apps.TravelBookConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Domain modules, lower layers first (docs/architecture-review.md, section 2).
    "travelbook.core.apps.CoreConfig",
    "travelbook.accounts.apps.AccountsConfig",
    "travelbook.trips.apps.TripsConfig",
    "travelbook.jobs.apps.JobsConfig",
    "travelbook.gateway.apps.GatewayConfig",
    "travelbook.catalog.apps.CatalogConfig",
    "travelbook.knowledge.apps.KnowledgeConfig",
    "travelbook.interview.apps.InterviewConfig",
    "travelbook.editorial.apps.EditorialConfig",
    "travelbook.artwork.apps.ArtworkConfig",
    "travelbook.publishing.apps.PublishingConfig",
    # HTTP entry points.
    "travelbook.api.apps.ApiConfig",
    "travelbook.web.apps.WebConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "travelbook.urls"
WSGI_APPLICATION = "travelbook.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# Storage and static files

DATABASES = {
    "default": env.db("DATABASE_URL", default="postgresql://travelbook@127.0.0.1:5433/travelbook"),
}
DATABASES["default"]["CONN_MAX_AGE"] = env.int("DB_CONN_MAX_AGE", default=60)
# The application's connections give up when the database is unreachable. A slow
# development machine may need a longer limit; the readiness probe uses the same
# value and its own statement timeout (travelbook/core/health.py).
DATABASES["default"].setdefault("OPTIONS", {}).setdefault(
    "connect_timeout", env.int("DB_CONNECT_TIMEOUT", default=5)
)

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

# Originals, proxies, derivatives and PDFs are private: served only through
# owner-checked views, never from a public media directory (spec/06).
MEDIA_ROOT_PRIVATE = _path("MEDIA_ROOT_PRIVATE", BASE_DIR / "private-media")
TRAVELBOOK_FONT_ROOT = _path("TRAVELBOOK_FONT_ROOT", BASE_DIR / ".fonts")

# Accounts

AUTH_USER_MODEL = "accounts.User"

# How an account is made. ``open``: anyone who reaches the sign-up page (a
# person's own machine, a test run). ``invite``: only with a single-use
# invitation. The production profile fixes ``invite``: opening sign-up there
# is the owner's decision and not a variable (spec/08).
SIGNUP_MODE = env.str("SIGNUP_MODE", default="open").strip().lower() or "open"
INVITE_VALID_DAYS = env.int("INVITE_VALID_DAYS", default=14)

LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/trips/"
LOGOUT_REDIRECT_URL = "/accounts/login/"
# Django's own four: length, similarity to the account, common and numeric.
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# The session cookie is read by no script; the CSRF cookie may be, because a
# page's script needs the token for a request. Both stay on this site.
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
# One error shape for the API as well when the token is missing.
CSRF_FAILURE_VIEW = "travelbook.web.errors.csrf_failure"

# What reaches the log, in every profile. Django's default writes the exception
# of a failed request to the console in debug only and otherwise to the
# administrators by mail, of which there are none: a 500 that tells the person
# nothing would tell the operator nothing either. The console is the standard
# error stream, which the container logs collect. The handler sits on the root
# logger, where the worker replaces the handlers with its own (one line per
# event there as well). The 4xx lines of the request log are not written:
# their paths hold what was typed, and the reverse proxy keeps the access log.
# What Django reports as a security event is written at warning and above (it
# chooses: a host that is not allowed and a body over the limit of the server
# are errors, a failed CSRF check a warning) — as one line, without the
# traceback of Django's own middleware. A failed readiness probe has written
# its reason already (travelbook.core.log).
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "not_the_probe": {"()": "travelbook.core.log.NotTheReadinessProbe"},
        "no_middleware_traceback": {"()": "travelbook.core.log.NoTracebackOfAMiddlewareRefusal"},
    },
    "formatters": {
        "plain": {"format": "{asctime} {levelname} {name}: {message}", "style": "{"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "plain",
            "filters": ["no_middleware_traceback"],
        },
    },
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {
        # Django applies its own default first, which puts a console handler
        # on this logger: wherever debug mode is on it would write every
        # record of Django a second time, without the filters above. The
        # records reach the one handler by propagation instead.
        "django": {"handlers": []},
        "django.request": {"level": "ERROR", "filters": ["not_the_probe"]},
        # Named so that it does not depend on Django's own default: a refused
        # host, a failed CSRF check, a body over the limit of the server.
        "django.security": {"level": "WARNING"},
        # The provider SDK and its HTTP library write the request line at
        # DEBUG and INFO. Whatever the root logger is set to, neither is
        # read: a call of the gateway is named in its own log
        # (gateway.completer) or not at all.
        "openai": {"level": "WARNING"},
        "httpx2": {"level": "WARNING"},
        "travelbook": {"level": "INFO"},
    },
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"
USE_I18N = True
LANGUAGE_CODE = "en-us"

# Celery: the broker carries job IDs only; the database stays authoritative.

REDIS_URL = env.str("REDIS_URL", default="redis://127.0.0.1:6379/0")
CELERY_BROKER_URL = REDIS_URL
CELERY_TIMEZONE = "UTC"
CELERY_ENABLE_UTC = True
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_WORKER_CONCURRENCY = env.int("CELERY_WORKER_CONCURRENCY", default=2)
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
# A job whose handler hangs must not hold its worker for ever: the runner's
# heartbeat would keep its lease alive as long as the process lives. The soft
# limit raises inside the handler (the attempt is counted and the job may be
# retried); the hard limit ends the process, the lease runs out and the
# reconciler gives the job to another worker.
CELERY_TASK_SOFT_TIME_LIMIT = env.int("CELERY_TASK_SOFT_TIME_LIMIT", default=1200)
CELERY_TASK_TIME_LIMIT = env.int("CELERY_TASK_TIME_LIMIT", default=1260)
# The reconciler runs every minute. It is a task of ``travelbook.jobs.tasks``,
# in the queue the worker shares with the jobs, and its message never
# expires: one that waited behind a long backlog runs late — a pass reads what
# is there and changes only what needs changing — instead of never running
# while the backlog is longer than its message lived.
CELERY_BEAT_SCHEDULE = {
    "travelbook.jobs.reconcile": {
        "task": "travelbook.jobs.tasks.reconcile",
        "schedule": 60.0,
    }
}
# The schedule is kept in memory: with the worker's embedded beat there is no
# directory of the image that the application may write a schedule file to,
# and a task with one fixed interval needs none.
CELERY_BEAT_SCHEDULER = "celery.beat.Scheduler"

# Provider and models: offline by default. A live call needs a key, a budget and
# a verified model configuration (checked at start-up, enforced by the gateway).

RUNWARE_API_KEY = env.str("RUNWARE_API_KEY", default="")
RUNWARE_BASE_URL = env.str("RUNWARE_BASE_URL", default="https://api.runware.ai/v1")
LLM_MODE = env.str("LLM_MODE", default="offline").strip().lower() or "offline"
ART_PROVIDER = env.str("ART_PROVIDER", default="local").strip().lower() or "local"
RUNWARE_MODEL_L1 = env.str("RUNWARE_MODEL_L1", default="google:gemma@4-31b")
RUNWARE_MODEL_L2 = env.str("RUNWARE_MODEL_L2", default="deepseek:v4@flash")
RUNWARE_MODEL_L3 = env.str("RUNWARE_MODEL_L3", default="deepseek:v4@flash")
RUNWARE_MODEL_L4 = env.str("RUNWARE_MODEL_L4", default="deepseek:v4@flash")
RUNWARE_MODEL_L5 = env.str("RUNWARE_MODEL_L5", default="deepseek:v4@flash")
RUNWARE_ART_SIMPLE_MODEL = env.str("RUNWARE_ART_SIMPLE_MODEL", default="runware:400@4")
RUNWARE_ART_COMPLEX_MODEL = env.str(
    "RUNWARE_ART_COMPLEX_MODEL", default="alibaba:qwen-image@2.1-turbo"
)
MODEL_CONFIG_PATH = _path("MODEL_CONFIG_PATH", BASE_DIR / "config" / "runware_models.json")
# The seconds one call of the gateway may take (spec/00: 60 for a text call,
# 90 for a vision call). Constants of the transport until PR-09's final move
# (the live run of 2026-12-10 needed a diagnostic timeout an operator could
# not set): read by the transport at its start, refused at start-up when the
# value is not a positive number (travelbook/gateway/config.py). The defaults
# are the measured numbers, PR-32's to calibrate.
RUNWARE_TEXT_TIMEOUT_SECONDS = env.int("RUNWARE_TEXT_TIMEOUT_SECONDS", default=60)
RUNWARE_VISION_TIMEOUT_SECONDS = env.int("RUNWARE_VISION_TIMEOUT_SECONDS", default=90)

# Budget ledger: an unset PROJECT_BUDGET_USD blocks live calls. Amounts are
# decimal and share one ledger that is never reset (spec/06, spec/07).

PROJECT_BUDGET_USD = _money("PROJECT_BUDGET_USD")
DEV_TOTAL_BUDGET_USD = _money("DEV_TOTAL_BUDGET_USD")
DEV_STAGE_BUDGETS_PATH = _path("DEV_STAGE_BUDGETS_PATH", None)
MAX_LLM_CALLS = _optional_int("MAX_LLM_CALLS")
MAX_PROJECT_TOKENS = _optional_int("MAX_PROJECT_TOKENS")

# Resource caps. Defaults are the owner-approved MVP values: configurable
# downward for tests, never raised without a separate scope approval.

MAX_LLM_ATTEMPTS = env.int("MAX_LLM_ATTEMPTS", default=2)
MAX_VISION_CONCURRENCY = env.int("MAX_VISION_CONCURRENCY", default=2)
MAX_TEXT_CONCURRENCY = env.int("MAX_TEXT_CONCURRENCY", default=2)
MAX_PHOTOS = env.int("MAX_PHOTOS", default=200)
MAX_IMAGE_BYTES = env.int("MAX_IMAGE_BYTES", default=20971520)
MAX_IMAGE_PIXELS = env.int("MAX_IMAGE_PIXELS", default=50000000)
MAX_STORY_CHARS = env.int("MAX_STORY_CHARS", default=12000)
MAX_STORY_SUBMISSIONS = env.int("MAX_STORY_SUBMISSIONS", default=100)
MAX_SYSTEM_STEPS = env.int("MAX_SYSTEM_STEPS", default=40)
MAX_INITIAL_FUNNELS = env.int("MAX_INITIAL_FUNNELS", default=8)
MAX_EXTRA_BRANCHES = env.int("MAX_EXTRA_BRANCHES", default=2)
MAX_BRANCH_DEPTH = env.int("MAX_BRANCH_DEPTH", default=2)
MAX_EXTRA_STEPS = env.int("MAX_EXTRA_STEPS", default=10)
MAX_CLARIFICATIONS = env.int("MAX_CLARIFICATIONS", default=2)
MAX_BOOK_PAGES = env.int("MAX_BOOK_PAGES", default=80)
MAX_ART_ATTEMPTS = env.int("MAX_ART_ATTEMPTS", default=2)
MAX_ART_CONCURRENCY = env.int("MAX_ART_CONCURRENCY", default=2)

# Lane A — PR-04
# The bytes of originals a trip may hold in all: its storage quota, checked by
# the upload service inside the transaction that adds photos (PR-04). Unset, it
# is what the photo cap and the file cap already allow together (200 photos of
# at most 20 MiB), so that it never refuses a photo they admit; set, it is a
# lower bound of the operator's. A bound of the whole project like the call and
# token counters above: it is not part of the snapshot of a revision.
MAX_PROJECT_BYTES = _optional_int("MAX_PROJECT_BYTES", MAX_PHOTOS * MAX_IMAGE_BYTES)
if (
    isinstance(MAX_PROJECT_BYTES, bool)
    or not isinstance(MAX_PROJECT_BYTES, int)
    or MAX_PROJECT_BYTES < 1
):
    raise ImproperlyConfigured(
        f"MAX_PROJECT_BYTES must be a positive integer, got {MAX_PROJECT_BYTES!r}"
    )

# Lane A — PR-05
# Jobs. ``JOBS_EAGER`` runs a queued job in the process at the commit of the
# transaction that queued it, through the same claim, heartbeat and finish as
# a worker: the test adapter (true in the test profile, false everywhere
# else). A lease is how long a job is held for a worker that fell silent; the
# reconciler queues it again when it ran out. A job that fails is asked again
# after a wait that starts at the base, doubles for every failed attempt,
# moves by a third up or down, and never exceeds the retry cap — until the
# attempts are used up. A queued job handed to the broker more than the resend
# age ago is handed over again. Whole seconds, one or more.

JOBS_EAGER = env.bool("JOBS_EAGER", default=False)
JOBS_LEASE_SECONDS = env.int("JOBS_LEASE_SECONDS", default=60)
JOBS_MAX_ATTEMPTS = env.int("JOBS_MAX_ATTEMPTS", default=4)
JOBS_RETRY_BASE_SECONDS = env.int("JOBS_RETRY_BASE_SECONDS", default=5)
JOBS_RETRY_MAX_SECONDS = env.int("JOBS_RETRY_MAX_SECONDS", default=300)
JOBS_RESEND_AFTER = env.int("JOBS_RESEND_AFTER", default=120)
# The operation of the smoke test of the Compose stack
# (``travelbook.jobs.smoke``) has a handler only where this is on: in the
# worker of the stack the CI starts, where a handler registered in one
# container has to run in another. Nowhere else — it is no work of the
# product, and no deployment sets it.
JOBS_SMOKE = env.bool("JOBS_SMOKE", default=False)

# Lane B — PR-09
# L2 groups all the photos of a trip in one call when they fit, and in chunks
# with a reconciliation when they do not (spec/01). This is how many estimated
# tokens one call may hold in all: the instructions, what L1 saw of the photos,
# the contract, and the reserve the answer of the call keeps (L2_OUTPUT_TOKENS).
# An estimate and not a provider limit: the context of the candidate model is
# unverified (spec/07), so lower it when the verified context is smaller.
# Nothing is ever cut to fit; a corpus that fits no chunk fails with that
# reason (travelbook/knowledge/l2.py).
L2_INPUT_TOKENS = env.int("L2_INPUT_TOKENS", default=200_000)
# The answer of one call is reserved this many estimated tokens before the
# input is planned, so that a corpus planned to the last token of the budget
# cannot crowd out its own answer. The reserve is sized for the largest
# answer, not for a chunk of thirty: one call may carry the whole corpus of
# 200 photos, and the answer of that call names every photo (the themes with
# their member ids, the titles and summaries, the relations, the requests).
# The number is an estimate the live gate did not measure (two calls, no
# answer); PR-32 calibrates. The default is the bound the answer of one call
# of L2 is sized to (``OUTPUT_TOKENS["l2"]`` of the gateway, and the reason
# there); the operator may choose another, and the measured numbers come
# with the live gate of PR-32.
L2_OUTPUT_TOKENS = env.int("L2_OUTPUT_TOKENS", default=16_000)
# A plan that needs more chunks than this is refused before the first call:
# it is the cap on how many calls one grouping may cost. The fit of the
# index the reconciliation reads is checked after every chunk on its own.
# Nothing is cut to fit.
L2_MAX_CHUNKS = env.int("L2_MAX_CHUNKS", default=20)

# Lane B — PR-10
# L3 plans the interview of a trip in one call (spec/01): the topics with
# their photos, the observations, the claims and the contract together. This
# is how many bytes one call may be given, as the gateway will estimate it --
# the UTF-8 byte length of the data message plus its framing. A message over
# the budget is compacted, rung by rung, text only and never an identifier
# (travelbook/interview/l3.py), and refused before the call when even the
# last rung leaves it over. Re-tuned at integration, with the token bound
# the gateway then measures.
L3_INPUT_BYTES = env.int("L3_INPUT_BYTES", default=300_000)

# Lane B — PR-13
# L4 extracts the answers of a boundary of the interview: whole when the input
# fits one call, in chunks by funnel when it does not. This is how many
# estimated tokens one call may hold -- the instructions, the answers with
# their original text and their context, and the contract together. An
# estimate and not a provider limit; nothing is ever cut to fit, and a corpus
# that fits no chunk fails with that reason (travelbook/interview/l4.py).
L4_INPUT_TOKENS = env.int("L4_INPUT_TOKENS", default=200_000)

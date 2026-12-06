"""Liveness and readiness checks that disclose nothing about users or settings.

Probes must answer quickly and must never leak internals: the result carries
only check names and ``ok``/``error``. Details go to the log as an exception
class name, without messages that could name hosts or credentials.

Every check is bounded in time, because a probe that waits as long as the
service it asks is not a probe: a stalled database would otherwise hold every
worker and turn a readiness problem into an outage. ``readiness()`` needs at
most the application's own connect timeout for the database, then
``STATEMENT_TIMEOUT`` for its answer, and ``BROKER_TIMEOUT`` for the broker: at
most ten seconds with the defaults. A health check that calls it must wait
longer than that (``worst_case_seconds``).
"""

import contextlib
import logging
import os

import psycopg
from django.conf import settings
from django.db import connections
from redis import Redis
from redis.backoff import NoBackoff
from redis.retry import Retry

logger = logging.getLogger(__name__)

DEFAULT_CONNECT_TIMEOUT = 5  # seconds; used when the application sets no limit
STATEMENT_TIMEOUT = 2  # seconds for the database to answer the probe query
BROKER_TIMEOUT = 2  # seconds for each socket operation with the broker
_MARGIN = 1  # seconds for process start and scheduling


def connect_timeout() -> int:
    """The limit the application itself has for establishing a database connection.

    The probe gives up no earlier than the application would: a connection that
    is slow but within the application's limit is not a readiness failure.
    """
    options = connections["default"].settings_dict["OPTIONS"]
    return int(options.get("connect_timeout", DEFAULT_CONNECT_TIMEOUT))


def worst_case_seconds() -> float:
    """An upper bound on the time ``readiness()`` takes when the services hang."""
    return connect_timeout() + STATEMENT_TIMEOUT + BROKER_TIMEOUT + _MARGIN


def connection_parameters() -> dict:
    """How the application reaches the database, with the timeouts of the probe.

    Taken from Django's own parameters, so the probe connects exactly as the
    application would (host, credentials, TLS), and applied to a connection of
    its own: a pooled connection says nothing about whether new ones can be
    made, and a statement timeout must not be forced on the application.
    """
    parameters = dict(connections["default"].get_connection_params())
    parameters.setdefault("connect_timeout", connect_timeout())
    parameters["options"] = f"-c statement_timeout={int(STATEMENT_TIMEOUT * 1000)}"
    return parameters


def _database() -> str:
    try:
        # Closed here, and not left to the garbage collector: the context
        # manager of psycopg ends a transaction, it closes no connection.
        with contextlib.closing(psycopg.connect(**connection_parameters(), autocommit=True)) as db:
            db.execute("SELECT 1").fetchone()
    except Exception as exc:
        logger.warning("readiness: database unavailable (%s)", type(exc).__name__)
        return "error"
    return "ok"


def _storage() -> str:
    root = str(settings.MEDIA_ROOT_PRIVATE)
    if not os.path.isdir(root) or not os.access(root, os.W_OK):
        logger.warning("readiness: private storage is missing or not writable")
        return "error"
    return "ok"


def _broker() -> str:
    client = None
    try:
        client = Redis.from_url(
            settings.REDIS_URL,
            socket_connect_timeout=BROKER_TIMEOUT,
            socket_timeout=BROKER_TIMEOUT,
            # One attempt: a probe reports, it does not repair. The client's
            # default retries ten times with a pause between them.
            retry=Retry(NoBackoff(), 0),
        )
        client.ping()
    except Exception as exc:
        logger.warning("readiness: broker unavailable (%s)", type(exc).__name__)
        return "error"
    finally:
        if client is not None:
            client.close()
    return "ok"


def readiness() -> tuple[bool, dict[str, str]]:
    """Return ``(ready, checks)``.

    Ready means the database answers and the private storage is writable. The
    broker is reported but does not decide: without it pages are still served
    and the reconciler re-enqueues the messages that the broker lost (PR-05).
    """
    checks = {"database": _database(), "storage": _storage(), "broker": _broker()}
    ready = checks["database"] == "ok" and checks["storage"] == "ok"
    return ready, checks

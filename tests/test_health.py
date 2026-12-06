"""Liveness and readiness endpoints: correct, fast, and silent about internals."""

import logging
import socket
import time
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import psycopg
import pytest
from django.db import OperationalError, connections
from django.test import override_settings
from redis.exceptions import ConnectionError as RedisConnectionError

from travelbook.core import health, log

URLS = ["/healthz", "/healthz/", "/readyz", "/readyz/"]


@contextmanager
def hanging_service():
    """A TCP port that accepts connections and then never answers: a service that hangs.

    The kernel completes the handshake for a listening socket, so the client is
    connected and then waits for a reply that never comes.
    """
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(8)
        yield listener.getsockname()[1]


def test_health_is_a_liveness_signal_without_dependencies(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response["Cache-Control"] == "no-store"
    assert not response.cookies


@pytest.mark.parametrize("url", URLS)
def test_both_url_forms_answer(client, db, private_media, url):
    private_media.mkdir()
    assert client.get(url).status_code == 200


def test_ready_reports_the_three_checks(client, db, private_media):
    private_media.mkdir()
    response = client.get("/readyz")
    assert response.status_code == 200
    body = response.json()
    # No broker exists in a test run (the profile names one that cannot be
    # reached): it is reported and does not fail readiness.
    assert body["status"] == "degraded"
    assert set(body["checks"]) == {"database", "storage", "broker"}
    assert body["checks"]["database"] == "ok"
    assert body["checks"]["storage"] == "ok"
    assert body["checks"]["broker"] == "error"
    assert set(body["checks"].values()) <= {"ok", "error"}
    assert response["Cache-Control"] == "no-store"


def test_ready_fails_when_private_storage_is_missing(client, db):
    response = client.get("/readyz")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "unavailable"
    assert body["checks"]["database"] == "ok"
    assert body["checks"]["storage"] == "error"


def test_ready_fails_when_the_database_is_down(client, db, private_media, caplog):
    private_media.mkdir()
    with (
        patch.object(
            health.psycopg, "connect", side_effect=OperationalError("FATAL: host db-internal")
        ),
        caplog.at_level(logging.WARNING, logger="travelbook.core.health"),
    ):
        response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["status"] == "unavailable"
    assert response.json()["checks"]["database"] == "error"
    # The log names the exception class, never the message with its host.
    assert "OperationalError" in caplog.text
    assert "db-internal" not in caplog.text
    assert "db-internal" not in response.content.decode()


def test_a_missing_broker_is_reported_but_does_not_fail_readiness(client, db, private_media):
    private_media.mkdir()
    with (
        override_settings(REDIS_URL="redis://internal-host:6379/0"),
        patch.object(
            health.Redis, "ping", side_effect=RedisConnectionError("redis://internal-host")
        ),
    ):
        response = client.get("/readyz")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "degraded"
    assert body["checks"]["broker"] == "error"
    assert "internal-host" not in response.content.decode()


def test_broker_client_is_closed_after_the_check():
    client = SimpleNamespace(closed=False, ping=lambda: None)
    client.close = lambda: setattr(client, "closed", True)
    with patch.object(health, "Redis", from_url=lambda *args, **kwargs: client):
        assert health._broker() == "ok"
    assert client.closed is True


@pytest.mark.parametrize(
    "execute_raises", [False, True], ids=["the check passes", "the check fails"]
)
def test_the_database_connection_of_the_probe_is_closed(execute_raises):
    """Closed after the check and closed when the check fails: the context
    manager of a psycopg connection ends a transaction, it closes nothing."""

    def execute(_sql):
        if execute_raises:
            raise OperationalError("server closed the connection unexpectedly")
        return SimpleNamespace(fetchone=lambda: None)

    db = SimpleNamespace(closed=False, execute=execute)
    db.close = lambda: setattr(db, "closed", True)
    with patch.object(health.psycopg, "connect", lambda **_parameters: db):
        assert health._database() == ("error" if execute_raises else "ok")
    assert db.closed is True


def test_the_broker_is_asked_once_without_retries():
    with patch.object(health, "Redis") as redis:
        assert health._broker() == "ok"
    arguments = redis.from_url.call_args.kwargs
    assert arguments["retry"].get_retries() == 0
    assert arguments["socket_connect_timeout"] == health.BROKER_TIMEOUT
    assert arguments["socket_timeout"] == health.BROKER_TIMEOUT


def test_the_probe_connects_as_the_application_does_with_its_own_timeouts(db):
    parameters = health.connection_parameters()
    configured = connections["default"].settings_dict
    for setting, parameter in (
        ("HOST", "host"),
        ("PORT", "port"),
        ("USER", "user"),
        ("NAME", "dbname"),
    ):
        if configured[setting] != "":
            assert parameters[parameter] == configured[setting]
    assert parameters["connect_timeout"] == configured["OPTIONS"]["connect_timeout"]
    assert health.connect_timeout() == configured["OPTIONS"]["connect_timeout"]
    assert parameters["options"] == f"-c statement_timeout={health.STATEMENT_TIMEOUT * 1000}"
    # The application's connections are not limited: a long statement is not an error there.
    with connections["default"].cursor() as cursor:
        cursor.execute("SHOW statement_timeout")
        assert cursor.fetchone()[0] == "0"


def test_a_statement_that_does_not_answer_is_cut_off_on_the_probe_connection(db):
    # Proves that the ``options`` of the probe connection reach the server: the
    # same connection parameters, with a timeout short enough to show it here.
    with patch.object(health, "STATEMENT_TIMEOUT", 0.05):
        parameters = health.connection_parameters()
    with (
        psycopg.connect(**parameters, autocommit=True) as connection,
        pytest.raises(psycopg.errors.QueryCanceled),
    ):
        connection.execute("SELECT pg_sleep(1)")


def test_readiness_returns_within_its_bound_when_the_services_hang(tmp_path):
    tmp_path.mkdir(exist_ok=True)
    with (
        hanging_service() as database_port,
        hanging_service() as broker_port,
        # A short connect limit keeps the test quick; the mechanism is the same.
        patch.object(health, "connect_timeout", return_value=1),
        patch.object(
            health,
            "connection_parameters",
            return_value={
                "host": "127.0.0.1",
                "port": database_port,
                "dbname": "travelbook",
                "user": "travelbook",
                "connect_timeout": 1,
                "options": f"-c statement_timeout={health.STATEMENT_TIMEOUT * 1000}",
            },
        ),
        override_settings(
            REDIS_URL=f"redis://127.0.0.1:{broker_port}/0", MEDIA_ROOT_PRIVATE=tmp_path
        ),
    ):
        started = time.monotonic()
        ready, checks = health.readiness()
        elapsed = time.monotonic() - started
    assert ready is False
    assert checks == {"database": "error", "storage": "ok", "broker": "error"}
    # It really waited for the services (the broker has the longer limit here)
    # and did not outlast the bound that the container health check relies on.
    assert health.BROKER_TIMEOUT <= elapsed < health.worst_case_seconds()


@pytest.mark.parametrize(
    ("path", "status", "written"),
    [
        ("/readyz", 503, False),
        ("/readyz/", 503, False),
        ("/readyz", 500, True),
        ("/api/v1/trips", 503, True),
        ("/trips/", 500, True),
    ],
)
def test_only_the_503_of_the_readiness_probe_is_kept_out_of_the_request_log(path, status, written):
    """The probe writes its reason itself; nothing else is kept out."""
    record = logging.LogRecord("django.request", logging.ERROR, "log.py", 1, "", (), None)
    record.status_code = status
    record.request = SimpleNamespace(path=path)
    assert log.NotTheReadinessProbe().filter(record) is written

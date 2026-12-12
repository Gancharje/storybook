"""What a visitor without a session can reach: the whole route table.

The routes are read from the root URL configuration. Every route that exists
is named in ``THE_TABLE``: one added later is listed there on purpose, and the
other test of this module then says what a visitor without a session gets
from it. A visitor gets a successful answer from the account pages and the
probes alone; everything else sends them to the sign-in page, refuses them,
or says nothing (404).
"""

import re
import uuid

import pytest
from django.urls import get_resolver

STAND_IN = str(uuid.UUID(int=42))
FILE = f"{STAND_IN}/pdf/{STAND_IN}.pdf"

# Every route of the root configuration, as it is written. Pages and probes,
# one route for a stored file, the API. No route serves a directory.
THE_TABLE = [
    "/",
    "/healthz",
    "/healthz/",
    "/readyz",
    "/readyz/",
    "/accounts/signup/",
    "/accounts/login/",
    "/accounts/logout/",
    "/trips/",
    "/trips/<uuid:trip_id>/",
    "/trips/<uuid:trip_id>/files/<path:key>",
    # PR-17: owner-only current and historical manuscript previews.
    "/trips/<uuid:trip_id>/manuscript/",
    "/trips/<uuid:trip_id>/manuscript/<uuid:manuscript_id>/",
    "/api/v1/trips",
    "/api/v1/trips/",
    "/api/v1/trips/<uuid:trip_id>",
    "/api/v1/trips/<uuid:trip_id>/",
    # PR-15: one authenticated editorial command, in both API URL forms.
    "/api/v1/trips/<uuid:trip_id>/corrections",
    "/api/v1/trips/<uuid:trip_id>/corrections/",
    # Lane A — PR-04
    "/trips/<uuid:trip_id>/assets/<uuid:asset_id>/remove/",
    "/api/v1/trips/<uuid:trip_id>/assets",
    "/api/v1/trips/<uuid:trip_id>/assets/",
    "/api/v1/trips/<uuid:trip_id>/assets/<uuid:asset_id>",
    "/api/v1/trips/<uuid:trip_id>/assets/<uuid:asset_id>/",
    # Lane A — PR-05
    "/api/v1/trips/<uuid:trip_id>/jobs",
    "/api/v1/trips/<uuid:trip_id>/jobs/",
    "/api/v1/trips/<uuid:trip_id>/retry",
    "/api/v1/trips/<uuid:trip_id>/retry/",
    "/api/v1/trips/<uuid:trip_id>/jobs/<uuid:job_id>/cancel",
    "/api/v1/trips/<uuid:trip_id>/jobs/<uuid:job_id>/cancel/",
    # Lane E — PR-12
    "/trips/<uuid:trip_id>/interview/",
    "/trips/<uuid:trip_id>/interview/answer",
    "/trips/<uuid:trip_id>/interview/story",
    "/trips/<uuid:trip_id>/interview/stop",
    "/trips/<uuid:trip_id>/interview/resume",
    "/api/v1/trips/<uuid:trip_id>/interview",
    "/api/v1/trips/<uuid:trip_id>/interview/",
    "/api/v1/trips/<uuid:trip_id>/interview/answer",
    "/api/v1/trips/<uuid:trip_id>/interview/answer/",
    "/api/v1/trips/<uuid:trip_id>/interview/story",
    "/api/v1/trips/<uuid:trip_id>/interview/story/",
    "/api/v1/trips/<uuid:trip_id>/interview/stop",
    "/api/v1/trips/<uuid:trip_id>/interview/stop/",
    "/api/v1/trips/<uuid:trip_id>/interview/resume",
    "/api/v1/trips/<uuid:trip_id>/interview/resume/",
]

# Readable without a session: making and entering an account, and the probes.
PUBLIC = {
    "/",
    "/healthz",
    "/healthz/",
    "/readyz",
    "/readyz/",
    "/accounts/signup/",
    "/accounts/login/",
}
METHODS = ("get", "head", "post", "put", "patch", "delete", "options")


def every_pattern(prefix="/", patterns=None) -> list[str]:
    """Every route of the root configuration, as it is written."""
    routes = []
    for item in get_resolver().url_patterns if patterns is None else patterns:
        route = prefix + str(item.pattern)
        if hasattr(item, "url_patterns"):
            routes += every_pattern(route, item.url_patterns)
        else:
            routes.append(route)
    return routes


def every_route() -> list[str]:
    """The same, with a stand-in for a parameter."""
    routes = []
    for route in every_pattern():
        route = re.sub(r"<path:[^>]+>", FILE, route)
        routes.append(re.sub(r"<[^>]+>", STAND_IN, route))
    return routes


def test_the_route_table_is_exactly_this_one():
    assert sorted(every_pattern()) == sorted(THE_TABLE)


@pytest.mark.django_db
def test_a_visitor_gets_a_successful_answer_from_the_account_pages_and_the_probes_alone(client):
    routes = every_route()
    assert len(routes) == len(THE_TABLE)

    for route in PUBLIC:
        if route == "/":
            # The root sends a visitor on to the trips, and so to the sign-in page.
            assert client.get(route).status_code == 302
        else:
            # Readiness may say 503: a test run has no broker.
            assert client.get(route).status_code in (200, 503), route

    for route in [route for route in routes if route not in PUBLIC]:
        for method in METHODS:
            response = getattr(client, method)(route)
            status = response.status_code
            if status == 200 and method == "options":
                # The methods a class-based route has, and no content at all.
                assert response.content == b"", (route, response.content)
            else:
                assert not 200 <= status < 300, (method, route, status)


# Lane B — PR-08
# The progress of L1: the page, and the API route with and without the slash.
THE_TABLE += [
    "/trips/<uuid:trip_id>/analysis/l1/",
    "/api/v1/trips/<uuid:trip_id>/analysis/l1",
    "/api/v1/trips/<uuid:trip_id>/analysis/l1/",
]

# Lane B — PR-09
# The topics of L2: the page, and the API route with and without the slash.
THE_TABLE += [
    "/trips/<uuid:trip_id>/topics/",
    "/api/v1/trips/<uuid:trip_id>/topics",
    "/api/v1/trips/<uuid:trip_id>/topics/",
]


# PR-18: explicit generation, read-only publication and manuscript acknowledgement.
THE_TABLE += [
    "/trips/<uuid:trip_id>/generate/",
    "/api/v1/trips/<uuid:trip_id>/generate",
    "/api/v1/trips/<uuid:trip_id>/generate/",
    "/api/v1/trips/<uuid:trip_id>/publication",
    "/api/v1/trips/<uuid:trip_id>/publication/",
    "/api/v1/trips/<uuid:trip_id>/publication/acknowledge",
    "/api/v1/trips/<uuid:trip_id>/publication/acknowledge/",
]


# PR-19: read-only catalog reachability, both authenticated API forms.
THE_TABLE += [
    "/api/v1/trips/<uuid:trip_id>/catalog/reachability",
    "/api/v1/trips/<uuid:trip_id>/catalog/reachability/",
]

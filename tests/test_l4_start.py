"""What the start of the interview registers for the extraction of a
boundary: the handler of ``l4`` beside the plan's, as L3's own registration
is. The contract with the other part fixes ``l4_job.register(registry,
completer, *, model_id=None, checkpoint=None)``; the start hands it the
runner's own checkpoint, as the plan's registration does.

Until the two parts are merged the start of the extraction fails in this
copy -- the ``checkpoint`` parameter of the merged contract is not in this
copy's ``l4_job`` yet -- and nothing of ``l4`` is registered at the start:
these tests are RED here, and they wait for J1.
"""

import pytest
from django.test import override_settings

pytestmark = [pytest.mark.django_db]


@override_settings(LLM_MODE="offline")
def test_after_ready_the_registry_holds_the_handler_of_l4(monkeypatch):
    """The interview app's ``ready`` registers the handler of the
    extraction, as it registers the plan's: after it, the registry holds a
    handler for ``l4`` beside the one for ``l3``. Offline the completer of
    the mode exists when the start ends, and the start builds no network
    client."""
    from django.apps import apps

    from tests.l2 import Model
    from tests.l3 import about
    from travelbook.gateway import runtime
    from travelbook.jobs import registry as job_registry

    assert runtime.mode() == "offline"
    # The start that ran when the application was set up.
    assert "l3" in job_registry.registered()
    assert "l4" in job_registry.registered()
    assert job_registry.handler_for("l4") is not None
    # A start of its own, on a cleared registry, with the completer of the
    # mode stood in for.
    monkeypatch.setattr(job_registry, "_handlers", {})
    monkeypatch.setattr(runtime, "default_completer", lambda **given: Model(about))
    apps.get_app_config("interview").ready()
    assert sorted(job_registry.registered()) == ["l3", "l4"]

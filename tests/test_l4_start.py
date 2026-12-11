"""What the start of the interview registers for the extraction of a
boundary: the handler of ``l4`` beside the plan's, as L3's own registration
is. ``l4_job.register(registry, completer, *, model_id=None,
checkpoint=None)``: the start hands it the runner's own checkpoint, as the
plan's registration does. The start's registration of the plan is proved in
``tests/test_l3_job.py``; what is registered for ``l4`` runs through the
real runner in ``tests/test_l4_job.py``.
"""

import pytest
from django.test import override_settings


@override_settings(LLM_MODE="offline")
def test_after_ready_the_registry_holds_the_handler_of_l4(monkeypatch):
    """The interview app's ``ready`` registers the handler of the
    extraction, as it registers the plan's: after it, the registry holds a
    handler for ``l4`` beside the one for ``l3`` -- and, since PR-14, for
    ``l3_targeted``, the branch of an interview, registered in the same
    call. Offline the completer of the mode exists when the start ends."""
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
    assert sorted(job_registry.registered()) == ["l3", "l3_targeted", "l4"]


@override_settings(LLM_MODE="offline")
def test_a_blank_runware_model_l4_ends_the_start_with_nothing_registered_for_l4(monkeypatch):
    """A blank ``RUNWARE_MODEL_L4`` ends the START here -- never a per-job
    retry of a start-up mistake: ``ready()`` raises naming the setting,
    and nothing is registered for ``l4`` (the plan's registration, the
    first half of the start, stands). (The twin of the plan's blank-L3
    test of ``tests/test_l3_job.py``.)"""
    from django.apps import apps

    from tests.l2 import Model
    from tests.l3 import about
    from travelbook.gateway import runtime
    from travelbook.jobs import registry as job_registry

    monkeypatch.setattr(job_registry, "_handlers", {})
    monkeypatch.setattr(runtime, "default_completer", lambda **given: Model(about))
    with (
        override_settings(RUNWARE_MODEL_L4=""),
        pytest.raises(ValueError, match="RUNWARE_MODEL_L4"),
    ):
        apps.get_app_config("interview").ready()
    # The plan's registration stands: the start ended on ``l4`` alone.
    assert sorted(job_registry.registered()) == ["l3"]


@override_settings(LLM_MODE="offline", L4_INPUT_TOKENS=1)
def test_a_budget_that_leaves_no_room_ends_the_start(monkeypatch):
    """The START checks the budget of L4: a setting
    ``L4_INPUT_TOKENS`` too small for the system message and the output of
    one call and its repair is refused at the start (``apps.ready()`` calls
    ``l4.context_budget()``), naming the setting -- never a per-job retry of
    a start-up mistake."""
    from django.apps import apps

    from tests.l2 import Model
    from tests.l3 import about
    from travelbook.gateway import runtime
    from travelbook.jobs import registry as job_registry

    assert runtime.mode() == "offline"
    monkeypatch.setattr(job_registry, "_handlers", {})
    monkeypatch.setattr(runtime, "default_completer", lambda **given: Model(about))
    with pytest.raises(ValueError, match="L4_INPUT_TOKENS"):
        apps.get_app_config("interview").ready()

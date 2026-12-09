"""The verified model configuration (PR-06): read from the dated snapshot,
never guessed, and verified when Django starts. The configuration a row
keeps is the digest of the bytes of the snapshot file; the date it gives
itself stays beside the prices."""

import hashlib
import json
import logging
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.core.exceptions import ImproperlyConfigured

from tests.process import run_process
from travelbook.gateway import config

HERE = Path(__file__).resolve().parent
SNAPSHOT = HERE / "fixtures" / "gateway" / "models_synthetic.json"

# A stand-in for the provider credential in tests: constant, uniform, not a key.
STAND_IN_KEY = "stand-in-" + "x" * 24

GEMMA = "google:gemma@4-31b"
FLASH = "deepseek:v4@flash"


@pytest.fixture
def snapshot(settings):
    """The synthetic snapshot stands in for ``config/runware_models.json``."""
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    return SNAPSHOT


def write(tmp_path, **changes):
    """A snapshot of the synthetic one with ``changes`` over its top level."""
    document = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    document.update(changes)
    path = tmp_path / f"models-{abs(hash(json.dumps(changes, sort_keys=True))) % 10**8}.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


# --- Reading the snapshot ------------------------------------------------------------------


def test_the_snapshot_is_read_by_exact_model_id_and_dated(snapshot):
    models = config.models()
    assert set(models) == {
        GEMMA,
        FLASH,
        "deepseek:v4.1@flash",
        "synthetic:vision-text@1",
        "runware:400@4",
        "alibaba:qwen-image@2.1-turbo",
    }
    # The configuration itself is the digest of the bytes of the file; the
    # date it gives itself stays beside the prices.
    assert config.version() == hashlib.sha256(SNAPSHOT.read_bytes()).hexdigest()
    assert config.dated_version() == "synthetic-test-snapshot-1"
    assert config.api_base() == "https://api.runware.ai/v1"
    with pytest.raises(TypeError):
        models[GEMMA]["kind"] = "image"  # read-only at every depth
    assert models[GEMMA]["kind"] == "chat"


def test_an_edited_price_is_a_different_configuration(snapshot, tmp_path, settings):
    document = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    before = config.version()
    assert before == hashlib.sha256(SNAPSHOT.read_bytes()).hexdigest()

    priced = {**document["models"][FLASH], "input_per_million_usd": "0.6"}
    models = {**document["models"], FLASH: priced}
    edited = write(tmp_path, models=models)
    settings.MODEL_CONFIG_PATH = edited
    after = config.version()

    assert after != before
    assert after == hashlib.sha256(edited.read_bytes()).hexdigest()
    assert config.dated_version() == "synthetic-test-snapshot-1"  # the date has not moved


def test_no_snapshot_no_model_and_no_guess(settings, tmp_path):
    settings.MODEL_CONFIG_PATH = tmp_path / "missing.json"
    for asked in (config.models, config.version, lambda: config.model_for("l1")):
        with pytest.raises(config.ConfigError, match="MODEL_CONFIG_PATH"):
            asked()


@pytest.mark.parametrize(
    "broken",
    [
        "not json at all",
        "[]",
        '{"models": {}}',
        '{"version": "v1"}',
        '{"version": "", "models": {"m": {}}}',
        '{"version": "v1", "models": []}',
        '{"version": "v1", "models": {"m": "not an object"}}',
        '{"version": "v1", "provider": "another", "models": {"m": {}}}',
    ],
)
def test_a_snapshot_that_is_not_dated_model_data_is_refused(settings, tmp_path, broken):
    path = tmp_path / "models.json"
    path.write_text(broken, encoding="utf-8")
    settings.MODEL_CONFIG_PATH = path
    with pytest.raises(config.ConfigError, match="MODEL_CONFIG_PATH"):
        config.models()


# --- What a role is configured with --------------------------------------------------------


@pytest.mark.parametrize(
    ("operation", "setting", "model"),
    [
        ("l1", "RUNWARE_MODEL_L1", GEMMA),
        ("l1_barrier", "RUNWARE_MODEL_L1", GEMMA),
        ("l2", "RUNWARE_MODEL_L2", FLASH),
        ("l3", "RUNWARE_MODEL_L3", FLASH),
        ("l4", "RUNWARE_MODEL_L4", FLASH),
        ("l5_plan", "RUNWARE_MODEL_L5", FLASH),
        ("l5_write", "RUNWARE_MODEL_L5", FLASH),
        ("l5_review", "RUNWARE_MODEL_L5", FLASH),
        ("art_edit", "RUNWARE_ART_SIMPLE_MODEL", "runware:400@4"),
        ("art_scene", "RUNWARE_ART_COMPLEX_MODEL", "alibaba:qwen-image@2.1-turbo"),
    ],
)
def test_the_model_of_an_operation_comes_from_its_setting(snapshot, operation, setting, model):
    assert config.model_for(operation) == model
    assert config.MODEL_SETTINGS[operation] == setting


def test_an_operation_with_no_model_is_refused_and_nothing_is_taken_instead(snapshot, settings):
    settings.RUNWARE_MODEL_L2 = ""
    with pytest.raises(config.ConfigError, match="RUNWARE_MODEL_L2"):
        config.model_for("l2")
    with pytest.raises(config.ConfigError, match="no model is configured"):
        config.model_for("render")


def test_a_model_the_snapshot_does_not_list_is_refused_by_the_name_of_its_setting(
    snapshot, settings
):
    settings.RUNWARE_MODEL_L3 = "deepseek:v9@not-in-the-snapshot"
    with pytest.raises(config.ConfigError) as caught:
        config.model_for("l3")
    message = str(caught.value)
    assert "RUNWARE_MODEL_L3" in message and "deepseek:v9@not-in-the-snapshot" in message
    assert "MODEL_CONFIG_PATH" in message
    # No route to another model: nothing answers for L3 now.
    with pytest.raises(config.ConfigError):
        config.check_call("l3")
    # The other settings are not touched: no model was moved to cover L3.
    assert settings.RUNWARE_MODEL_L2 == FLASH and settings.RUNWARE_MODEL_L4 == FLASH


def test_an_alias_or_an_automatic_route_is_just_a_model_that_is_not_listed(snapshot, settings):
    for name in ("auto", "cheap", "gemma", "deepseek", "default"):
        settings.RUNWARE_MODEL_L5 = name
        with pytest.raises(config.ConfigError, match="RUNWARE_MODEL_L5"):
            config.model_for("l5_plan")


# --- What the snapshot documents -----------------------------------------------------------


def test_capability_is_what_the_snapshot_lists_as_candidate_values(snapshot):
    gemma = config.capability(GEMMA)
    assert gemma.kind == "chat" and gemma.modalities == frozenset({"text", "image"})
    assert gemma.accepts_images is True
    assert gemma.candidate_only is False
    assert gemma.context_tokens_candidate == 262144
    assert gemma.documented["source"] == "synthetic test source"

    flash = config.capability(FLASH)
    assert flash.accepts_images is False and flash.modalities == frozenset({"text"})

    candidate = config.capability("deepseek:v4.1@flash")
    assert candidate.candidate_only is True and candidate.accepts_images is True

    image = config.capability("runware:400@4")
    assert image.kind == "image" and image.accepts_images is False
    assert image.documented["max_refs"] == 4

    with pytest.raises(config.ConfigError, match="does not list"):
        config.capability("deepseek:v9@not-in-the-snapshot")


def test_prices_are_the_dated_candidates_with_their_source_or_nothing(snapshot):
    price = config.prices(GEMMA)
    assert (price.input_per_million, price.output_per_million, price.per_image) == (
        Decimal("1"),
        Decimal("2"),
        None,
    )
    assert price.source == "synthetic test source"
    assert price.version == "synthetic-test-snapshot-1"
    assert price.verified_live is False  # candidate values, never a measured price
    assert price.complete is True

    unpriced = config.prices("deepseek:v4.1@flash")
    assert unpriced.input_per_million is None and unpriced.output_per_million is None
    assert unpriced.complete is False

    per_image = config.prices("alibaba:qwen-image@2.1-turbo")
    assert per_image.per_image == Decimal("0.02") and per_image.complete is True


def test_the_price_snapshot_kept_in_a_row_is_the_dated_one_of_the_configuration(snapshot):
    kept = config.prices(GEMMA).snapshot(GEMMA)
    assert kept == {
        "model": GEMMA,
        "version": "synthetic-test-snapshot-1",
        "input_per_million_usd": "1",
        "output_per_million_usd": "2",
        "per_image_usd": None,
        "source": "synthetic test source",
        "verified_live": False,
    }
    assert json.dumps(kept)  # a JSON object, as the column keeps it


def test_the_handoff_forecast_comes_out_of_its_own_prices_and_the_per_million_reading():
    # spec/07: L1 200 x (2270 input + 500 output) = $0.076008 at the published
    # candidates of the handoff (input $0.102, output $0.297 per million).
    price = config.Prices(
        input_per_million=Decimal("0.102"),
        output_per_million=Decimal("0.297"),
        per_image=None,
        source="spec/07",
        version="handoff-2026-12-05",
        verified_live=False,
    )
    one = price.cost(input_tokens=2270, output_tokens=500)
    assert one == Decimal("0.00038004")
    assert 200 * one == Decimal("0.07600800")
    # Never rounded down.
    assert price.cost(input_tokens=1, output_tokens=1) == Decimal("0.00000040")


def test_a_price_that_is_not_one_is_refused(settings, tmp_path):
    path = write(
        tmp_path,
        models={
            FLASH: {
                "kind": "chat",
                "modalities": ["text"],
                "input_per_million_usd": "cheap",
                "output_per_million_usd": "-1",
            }
        },
    )
    settings.MODEL_CONFIG_PATH = path
    with pytest.raises(config.ConfigError, match="input_per_million_usd of deepseek:v4@flash"):
        config.prices(FLASH)


def test_a_call_that_cannot_be_estimated_is_refused_before_it_is_made(snapshot, settings):
    # Listed, a chat model, but no token prices: no estimate, so no call.
    settings.RUNWARE_MODEL_L4 = "deepseek:v4.1@flash"
    with pytest.raises(config.ConfigError, match=r"RUNWARE_MODEL_L4.*no token prices"):
        config.check_call("l4")
    # An image model behind a text role.
    settings.RUNWARE_MODEL_L4 = "runware:400@4"
    with pytest.raises(config.ConfigError, match=r"RUNWARE_MODEL_L4.*image model"):
        config.check_call("l4")
    # The bound of an operation that makes no text call.
    with pytest.raises(config.ConfigError, match="makes no text call"):
        config.output_bound("art_edit")
    assert config.check_call("l5_review") == (
        FLASH,
        config.capability(FLASH),
        config.prices(FLASH),
    )


def test_the_output_bounds_are_the_planning_values():
    assert config.output_bound("l1") == 500
    assert config.TEXT_OPERATIONS == ("l1", "l2", "l3", "l4", "l5_plan", "l5_write", "l5_review")
    assert set(config.OUTPUT_TOKENS) >= set(config.TEXT_OPERATIONS)
    assert all(bound >= 100 for bound in config.OUTPUT_TOKENS.values())


# --- The validation at start-up ------------------------------------------------------------


def namespace(**changes):
    """A configuration as ``problems`` reads it: valid unless ``changes`` break it."""
    values = {
        "LLM_MODE": "offline",
        "ART_PROVIDER": "local",
        "MODEL_CONFIG_PATH": SNAPSHOT,
        "RUNWARE_BASE_URL": "https://api.runware.ai/v1",
        "RUNWARE_MODEL_L1": GEMMA,
        "RUNWARE_MODEL_L2": FLASH,
        "RUNWARE_MODEL_L3": FLASH,
        "RUNWARE_MODEL_L4": FLASH,
        "RUNWARE_MODEL_L5": FLASH,
        "RUNWARE_ART_SIMPLE_MODEL": "runware:400@4",
        "RUNWARE_ART_COMPLEX_MODEL": "alibaba:qwen-image@2.1-turbo",
    }
    values.update(changes)
    return SimpleNamespace(**values)


LIVE = {"LLM_MODE": "live"}


def test_a_valid_configuration_has_no_problems():
    assert config.problems(namespace()) == []
    assert config.problems(namespace(**LIVE)) == []
    config.verify(namespace(**LIVE))  # raises nothing


def test_offline_without_a_snapshot_starts_and_live_does_not(tmp_path):
    missing = tmp_path / "missing.json"
    # Offline nothing can be spent: the application starts, the gateway refuses when asked.
    assert config.problems(namespace(MODEL_CONFIG_PATH=missing)) == []
    assert config.problems(namespace(MODEL_CONFIG_PATH=None)) == []
    problems = config.problems(namespace(MODEL_CONFIG_PATH=missing, **LIVE))
    assert len(problems) == 1 and problems[0].startswith("MODEL_CONFIG_PATH")
    with pytest.raises(ImproperlyConfigured, match="MODEL_CONFIG_PATH"):
        config.verify(namespace(MODEL_CONFIG_PATH=missing, **LIVE))


def test_a_paid_mode_reads_the_caps_when_the_process_starts(settings, tmp_path):
    """(PR-07, ruling L4) In a paid mode the caps of the budget are read when
    Django starts: what cannot be read stops the process before a transport
    exists. Offline nothing can be spent and nothing is read here; the
    completer refuses when it is asked."""
    from django.apps import apps

    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.LLM_MODE = "live"
    settings.RUNWARE_API_KEY = STAND_IN_KEY
    settings.PROJECT_BUDGET_USD = Decimal("1.00")
    settings.DEV_TOTAL_BUDGET_USD = None
    settings.DEV_STAGE_BUDGETS_PATH = str(tmp_path / "nowhere" / "budget-ledger.json")
    with pytest.raises(config.ConfigError, match="DEV_STAGE_BUDGETS_PATH"):
        apps.get_app_config("gateway").ready()

    ledger = tmp_path / "budget-ledger.json"
    ledger.write_text(json.dumps({"stage_caps_usd": {"PR-07": "0.25"}}), encoding="utf-8")
    settings.DEV_STAGE_BUDGETS_PATH = str(ledger)
    apps.get_app_config("gateway").ready()  # a file that can be read starts

    settings.LLM_MODE = "offline"
    settings.DEV_STAGE_BUDGETS_PATH = str(tmp_path / "nowhere-again.json")
    apps.get_app_config("gateway").ready()  # offline: the unreadable caps are left to the completer


@pytest.mark.parametrize("mode", [{}, LIVE])
def test_a_configured_model_missing_from_the_snapshot_is_refused_in_every_mode(tmp_path, mode):
    # The snapshot that lists no DeepSeek at all.
    thin = write(
        tmp_path, models={GEMMA: json.loads(SNAPSHOT.read_text(encoding="utf-8"))["models"][GEMMA]}
    )
    problems = config.problems(namespace(MODEL_CONFIG_PATH=thin, **mode))
    assert problems == [
        f"RUNWARE_MODEL_L2: names {FLASH}, which the snapshot of MODEL_CONFIG_PATH does not list",
        f"RUNWARE_MODEL_L3: names {FLASH}, which the snapshot of MODEL_CONFIG_PATH does not list",
        f"RUNWARE_MODEL_L4: names {FLASH}, which the snapshot of MODEL_CONFIG_PATH does not list",
        f"RUNWARE_MODEL_L5: names {FLASH}, which the snapshot of MODEL_CONFIG_PATH does not list",
        # The image models are configured models too: they are listed or refused.
        "RUNWARE_ART_SIMPLE_MODEL: names runware:400@4, which the snapshot of MODEL_CONFIG_PATH "
        "does not list",
        "RUNWARE_ART_COMPLEX_MODEL: names alibaba:qwen-image@2.1-turbo, which the snapshot of "
        "MODEL_CONFIG_PATH does not list",
    ]


def test_live_refuses_a_model_without_prices_one_without_images_and_a_wrong_kind():
    problems = config.problems(
        namespace(
            **LIVE,
            RUNWARE_MODEL_L2="deepseek:v4.1@flash",
            RUNWARE_MODEL_L1=FLASH,
            RUNWARE_ART_COMPLEX_MODEL=FLASH,
        )
    )
    assert problems == [
        # The snapshot's own defaults for L1 and L2 are compared with the
        # settings first: both settings here differ from them.
        f"RUNWARE_MODEL_L1: names {FLASH}, but the snapshot names {GEMMA} as the default for L1",
        f"RUNWARE_MODEL_L2: names deepseek:v4.1@flash, but the snapshot names {FLASH} "
        "as the default for L2",
        "RUNWARE_MODEL_L1: names deepseek:v4@flash, which the snapshot lists without image input; "
        "L1 reads photos",
        "RUNWARE_MODEL_L2: names deepseek:v4.1@flash, which the snapshot lists without token "
        "prices",
        "RUNWARE_ART_COMPLEX_MODEL: names deepseek:v4@flash, which the snapshot lists as 'chat', "
        "not as an image model",
    ]
    # Offline, the only problem left is the drift from the snapshot's own
    # default for the role: nothing can be spent, and the call is refused
    # when it is made -- but a configuration against the snapshot's defaults
    # is named all the same.
    assert config.problems(namespace(RUNWARE_MODEL_L2="deepseek:v4.1@flash")) == [
        f"RUNWARE_MODEL_L2: names deepseek:v4.1@flash, but the snapshot names {FLASH} "
        "as the default for L2"
    ]


def test_a_base_address_other_than_the_snapshot_s_is_refused(tmp_path):
    problems = config.problems(namespace(RUNWARE_BASE_URL="https://elsewhere.invalid/v1"))
    assert problems == ["RUNWARE_BASE_URL: differs from the api_base of the model snapshot"]
    assert config.problems(namespace(RUNWARE_BASE_URL="https://api.runware.ai/v1/")) == []


def test_a_default_of_a_role_that_differs_from_the_setting_is_refused_at_start(snapshot, tmp_path):
    """Ruling H: the snapshot names a default model per role; a deployment
    configured against them is drift, refused at start-up in every mode."""
    document = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    document["llm_default_by_role"]["L3"] = "synthetic:vision-text@1"
    path = tmp_path / "models-drifted.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    namespace_ = namespace(MODEL_CONFIG_PATH=path)
    assert config.problems(namespace_) == [
        f"RUNWARE_MODEL_L3: names {FLASH}, but the snapshot names synthetic:vision-text@1 "
        "as the default for L3"
    ]
    with pytest.raises(ImproperlyConfigured, match="RUNWARE_MODEL_L3"):
        config.verify(namespace_)


def test_a_version_longer_than_the_column_is_refused_at_start(snapshot, tmp_path):
    """Ruling H: a version the column of a row cannot keep is refused before
    any row is written, in every mode."""
    path = write(tmp_path, version="a" * 65)
    namespace_ = namespace(MODEL_CONFIG_PATH=path)
    assert config.problems(namespace_) == [
        "MODEL_CONFIG_PATH: the version is longer than 64 characters"
    ]
    with pytest.raises(ImproperlyConfigured, match="MODEL_CONFIG_PATH"):
        config.verify(namespace_)


def test_a_snapshot_larger_than_a_snapshot_can_be_is_refused_at_start(snapshot, tmp_path, settings):
    document = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    document["note"] = "x" * (config.MAX_SNAPSHOT_BYTES + 1)
    path = tmp_path / "models-huge.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    namespace_ = namespace(MODEL_CONFIG_PATH=path)
    assert config.problems(namespace_) == [
        f"MODEL_CONFIG_PATH: is larger than {config.MAX_SNAPSHOT_BYTES} bytes"
    ]
    with pytest.raises(ImproperlyConfigured, match="larger than"):
        config.verify(namespace_)
    # The reader refuses it too, wherever it is read.
    settings.MODEL_CONFIG_PATH = path
    with pytest.raises(config.ConfigError, match="larger than"):
        config.models()


def test_the_start_up_logs_the_date_and_the_digest_of_the_snapshot(snapshot, caplog):
    caplog.set_level(logging.INFO, logger="travelbook")
    config.verify(namespace())
    assert "synthetic-test-snapshot-1" in caplog.text
    assert config.version() in caplog.text


def test_verify_names_every_problem_at_once():
    with pytest.raises(config.ConfigError) as caught:
        config.verify(
            namespace(RUNWARE_MODEL_L3="missing:model", RUNWARE_BASE_URL="https://x.invalid")
        )
    text = str(caught.value)
    assert text.startswith("Invalid model configuration:\n- ")
    assert "- RUNWARE_BASE_URL:" in text and "- RUNWARE_MODEL_L3:" in text


# --- As real processes: the start-up ------------------------------------------------------


def start(**environment):
    return run_process("travelbook.settings.test", environment, "manage.py", "check")


def test_offline_starts_without_any_provider_configuration(tmp_path):
    result = start(MODEL_CONFIG_PATH=str(tmp_path / "none.json"))
    assert result.returncode == 0, result.stderr


def test_live_starts_with_a_key_a_budget_and_a_snapshot_that_lists_its_models(tmp_path):
    result = start(
        LLM_MODE="live",
        RUNWARE_API_KEY=STAND_IN_KEY,
        PROJECT_BUDGET_USD="0.25",
        DEV_TOTAL_BUDGET_USD="5",
        MODEL_CONFIG_PATH=str(SNAPSHOT),
    )
    assert result.returncode == 0, result.stderr


def test_live_without_a_key_is_refused_at_start_up(tmp_path):
    result = start(
        LLM_MODE="live",
        RUNWARE_API_KEY="",
        PROJECT_BUDGET_USD="0.25",
        DEV_TOTAL_BUDGET_USD="5",
        MODEL_CONFIG_PATH=str(SNAPSHOT),
    )
    assert result.returncode != 0
    assert "RUNWARE_API_KEY" in result.stderr
    assert STAND_IN_KEY not in result.stderr + result.stdout


def test_a_mode_outside_offline_and_live_is_refused_at_start_up(tmp_path):
    result = start(LLM_MODE="cheap", MODEL_CONFIG_PATH=str(SNAPSHOT))
    assert result.returncode != 0
    assert "LLM_MODE" in result.stderr


@pytest.mark.parametrize("mode", ["offline", "live"])
def test_a_model_missing_from_the_snapshot_refuses_to_start(tmp_path, mode):
    environment = {
        "LLM_MODE": mode,
        "MODEL_CONFIG_PATH": str(SNAPSHOT),
        "RUNWARE_MODEL_L4": "test:not-listed",
    }
    if mode == "live":
        environment.update(
            RUNWARE_API_KEY=STAND_IN_KEY,
            PROJECT_BUDGET_USD="0.25",
            DEV_TOTAL_BUDGET_USD="5",
        )
    result = start(**environment)
    assert result.returncode != 0
    assert "RUNWARE_MODEL_L4" in result.stderr and "test:not-listed" in result.stderr


# --- The settings of the art road at start-up (PR-22, review M4) ----------------------------

FLUX = "runware:400@4"


def ceilings_document(tmp_path, models):
    """A ceilings document a test writes: per model, the figure and the facts
    the setting asks for."""
    path = tmp_path / f"ceilings-{abs(hash(json.dumps(models, sort_keys=True))) % 10**8}.json"
    path.write_text(json.dumps({"models": models}), encoding="utf-8")
    return path


def test_a_route_setting_that_is_not_true_or_false_is_a_problem(snapshot):
    """The route is confirmed by a person, with a true or a false: any other
    value would be read as its truthiness, and a truthy string would take
    user data onto a route nobody confirmed."""
    found = config.problems(namespace(ART_PROVIDER="runware", RUNWARE_QWEN_ROUTE_CONFIRMED="yes"))
    assert any(line.startswith("RUNWARE_QWEN_ROUTE_CONFIRMED") for line in found)
    assert (
        config.problems(namespace(ART_PROVIDER="runware", RUNWARE_QWEN_ROUTE_CONFIRMED=True)) == []
    )
    assert config.problems(namespace(ART_PROVIDER="runware")) == []


def test_a_ceiling_the_ledger_cannot_keep_authorizes_nothing(settings, tmp_path):
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    facts = {"source": "the operator of the test", "date": "2026-12-09", "approval": "test"}
    for figure in ("0.000000001", "1E+400"):
        settings.ART_COMPUTE_CEILINGS_PATH = ceilings_document(
            tmp_path, {FLUX: {"usd_per_image": figure, **facts}}
        )
        with pytest.raises(config.ConfigError):
            config.prices(FLUX)


def test_a_ceiling_whose_facts_are_not_text_authorizes_nothing(settings, tmp_path):
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.ART_COMPUTE_CEILINGS_PATH = ceilings_document(
        tmp_path,
        {FLUX: {"usd_per_image": "0.005", "source": 7, "date": "2026-12-09", "approval": "test"}},
    )
    with pytest.raises(config.ConfigError) as raised:
        config.prices(FLUX)
    assert "source" in str(raised.value)


def test_the_problems_are_read_from_the_settings_they_are_given(tmp_path):
    """M4: ``problems`` reads the ceilings document of the settings object it
    was given. A deployment whose path names a document that authorizes
    nothing is stopped at start-up -- even in this process, where the global
    setting names nothing."""
    bad = ceilings_document(
        tmp_path, {FLUX: {"usd_per_image": "0", "source": "s", "date": "d", "approval": "a"}}
    )
    found = config.problems(namespace(ART_PROVIDER="runware", ART_COMPUTE_CEILINGS_PATH=bad))
    assert any(line.startswith("ART_COMPUTE_CEILINGS_PATH") for line in found)


def test_the_ceilings_stand_for_compute_billed_models_alone(snapshot, tmp_path, settings):
    """L3: the operator's ceilings are read for the models the snapshot
    bills by compute -- one it bills by a fixed candidate price never takes
    a ceiling in place of its own, and an unpriced fixed-billed image model
    stays unpriced: a call to it is refused, not guessed."""
    other = "vendor:other-image@1"
    document = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    document["models"][other] = {
        "kind": "image",
        "billing": "fixed_candidate",
        "source": "https://runware.ai/docs/models/other",
    }
    snapshot_path = tmp_path / "models-other.json"
    snapshot_path.write_text(json.dumps(document), encoding="utf-8")
    settings.MODEL_CONFIG_PATH = snapshot_path
    settings.ART_COMPUTE_CEILINGS_PATH = ceilings_document(
        tmp_path, {other: {"usd_per_image": "0.01", "source": "s", "date": "d", "approval": "a"}}
    )
    assert config.prices(other).per_image is None
    # A compute-billed model still takes its ceiling.
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.ART_COMPUTE_CEILINGS_PATH = ceilings_document(
        tmp_path, {FLUX: {"usd_per_image": "0.005", "source": "s", "date": "d", "approval": "a"}}
    )
    assert config.prices(FLUX).per_image == Decimal("0.005")

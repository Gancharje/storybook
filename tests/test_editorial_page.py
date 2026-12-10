"""The page of the manuscript: what a person reads of the flow, of the issues,
and the three forms by which they decide.

The page is asked with the session of the owner; a trip that is not theirs is
the 404 page. The flow behind the page is the scripted one of the flow tests;
the job runner and the request record are the stand-ins. The trips are in
Russian unless said otherwise: the page speaks the language of the trip.
"""

import re
import uuid

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client

from tests import jobs_standin
from tests import test_editorial_flow as flow_tests
from tests import test_editorial_review as review_tests
from tests import test_editorial_written as written
from tests.test_editorial_review import CLEAN, issue, review
from travelbook.core import errors
from travelbook.core.errors import throttled
from travelbook.editorial import services
from travelbook.editorial.assembly import build_input
from travelbook.editorial.models import Approval
from travelbook.editorial.snapshot import Snapshot
from travelbook.trips import services as trips
from travelbook.trips.models import Trip

pytestmark = pytest.mark.django_db(transaction=True)

PHRASE = "a passphrase chosen for a test account"
NO_STORE = "private, no-store"
TECHNICAL = (
    "unit:",
    "answer:",
    "input_hash",
    "l5_plan",
    "l5_review",
    "l5_write",
    "review_blocked",
    "{",
)


def page(user=None, **options) -> Client:
    client = Client(**options)
    if user is not None:
        client.force_login(user)
    return client


def owner_of(trip):
    return get_user_model().objects.get(pk=trip.owner_id)


def path_of(trip) -> str:
    return f"/trips/{trip.id}/manuscript/"


def form(action: str, revision=1, **fields) -> dict:
    """What one of the three forms of the page sends."""
    return {"action": action, "key": str(uuid.uuid4()), "revision": str(revision), **fields}


def text_of(response) -> str:
    return response.content.decode("utf-8")


@pytest.fixture(autouse=True)
def stands(monkeypatch):
    return jobs_standin.install(monkeypatch)


@pytest.fixture
def run(world, trip, stands) -> flow_tests.Run:
    """The flow of a trip in Russian that is past its interview."""
    Trip.objects.filter(pk=trip.pk).update(phase="interview_closed")
    return flow_tests.Run(stands, flow_tests.Material(world, trip))


@pytest.fixture
def ready(run) -> flow_tests.Run:
    run.to_the_review()
    run.review(CLEAN)
    run.drain()
    assert run.state()["ready"] is True
    return run


def a_failed_review(run) -> None:
    """The stored row of the second unit holds a quotation nobody said, and
    the repair keeps one -- both rows are the hand's, for the writer refuses
    such words at the write (its check of the quoted passages). The round's
    own review proves the words again and no repair is left: the text stands
    blocked on a fault the check proved."""
    run.to_the_review()
    review_tests.hand_said(run.material, review_tests.QUOTE_NOT_SAID)
    said = review(issue("invented_quote", sources=["answer:a05"]))
    run.review(said, said)
    run.run(run.reviews()[0])  # the review proves the words; the round asks for its repair
    run.write("u02", flow_tests.another_title())  # the words of the answer, it seems
    (repair,) = run.repairs()
    run.run(repair)  # the repair stores; the round's own review is queued
    review_tests.hand_said(run.material, review_tests.QUOTE_NOT_SAID)  # the words stand again
    run.run(run.reviews()[-1])
    assert run.reviews()[-1].status == "succeeded"
    assert run.state()["blocked"]["proven"] is True


def a_failed_repair(run) -> None:
    """The review asks for one repair, and the call of the writer fails on
    every attempt of the runner's own -- a retryable failure asked again
    until its attempts are used up -- so the step is one the person can try
    again."""
    run.to_the_review()
    run.review(review(issue("repetition", severity="major")), CLEAN)
    run.write(
        "u02",
        throttled("The model is busy."),
        throttled("Still busy."),
        throttled("Busy again."),
        flow_tests.another_title(),
    )
    run.drain()
    assert (run.repairs()[-1].status, run.repairs()[-1].attempts) == ("failed", 3)


# --- Who sees the page ------------------------------------------------------------------------


def test_a_visitor_is_sent_to_the_sign_in_page(run):
    response = Client().get(path_of(run.trip))
    assert (response.status_code, response.url) == (
        302,
        f"/accounts/login/?next={path_of(run.trip)}",
    )


def test_a_trip_that_is_not_for_the_caller_is_the_404_page(ready):
    theirs = page(get_user_model().objects.create_user("stranger", password=PHRASE))
    seen = theirs.get(path_of(ready.trip))
    assert seen.status_code == 404 and b"Not found" in seen.content
    refused = theirs.post(path_of(ready.trip), form("approve"))
    assert refused.status_code == 404 and Approval.objects.count() == 0


# --- The Generate form ------------------------------------------------------------------------


def test_before_anything_is_written_the_page_offers_generate_with_the_consent_and_nothing_else(run):
    content = text_of(page(owner_of(run.trip)).get(path_of(run.trip)))
    assert "У этого путешествия ещё нет литературного плана, поэтому показывать нечего." in content
    assert "Текст ещё не создавался." in content
    assert "Написать текст" in content
    # The choice to close the interview, and the line of consent to the provider.
    assert 'name="close_interview"' in content
    assert (
        "Я согласен(на), что тексты создаёт настроенный ИИ-провайдер из материалов "
        "этого путешествия." in content
    )
    for other in ("approve", "retry"):
        assert f'value="{other}"' not in content
    for internal in TECHNICAL:
        assert internal not in content, internal


def test_generate_without_consent_is_refused_in_words_and_starts_nothing(run):
    client = page(owner_of(run.trip))
    response = client.post(path_of(run.trip), form("generate"))
    assert response.status_code == 400
    content = text_of(response)
    assert "Без согласия на то, что текст пишет ИИ-провайдер, начать нельзя." in content
    assert run.jobs() == [] and run.stands.requests.rows == {}


def test_generate_for_a_trip_whose_interview_is_open_is_refused_in_words_and_changes_nothing(
    world, trip, stands
):
    Trip.objects.filter(pk=trip.pk).update(phase="interviewing")
    run = flow_tests.Run(stands, flow_tests.Material(world, trip))
    client = page(owner_of(trip))
    response = client.post(path_of(trip), form("generate", consent="on", close_interview="on"))
    assert response.status_code == 409
    assert (
        "Интервью не закрыто, поэтому текст не создаётся. Закройте интервью и попробуйте снова."
        in text_of(response)
    )
    assert run.jobs() == [] and Trip.objects.get(pk=trip.pk).phase == "interviewing"


def test_generate_with_consent_starts_the_flow_and_the_page_says_what_is_being_done(run):
    client = page(owner_of(run.trip))
    response = client.post(path_of(run.trip), form("generate", consent="on"))
    assert (response.status_code, response.url) == (303, path_of(run.trip))
    (job,) = run.jobs("l5_plan")
    assert job.status == "queued"
    content = text_of(client.get(path_of(run.trip)))
    assert "Сейчас: составляется план книги. Осталось шагов: 1." in content
    assert 'value="generate"' not in content  # nothing starts twice


def test_the_forms_need_the_token_of_the_session(run):
    client = page(owner_of(run.trip), enforce_csrf_checks=True)
    client.get(path_of(run.trip))  # the page holds the token
    refused = client.post(path_of(run.trip), form("generate", consent="on"))
    assert refused.status_code == 403 and run.jobs() == []
    token = client.cookies[settings.CSRF_COOKIE_NAME].value
    accepted = client.post(
        path_of(run.trip), form("generate", consent="on"), HTTP_X_CSRFTOKEN=token
    )
    assert accepted.status_code == 303 and len(run.jobs()) == 1


def test_a_form_sent_for_a_revision_that_moved_on_is_refused_and_the_person_is_told(run):
    client = page(owner_of(run.trip))
    response = client.post(path_of(run.trip), form("generate", consent="on", revision=2))
    assert response.status_code == 409
    assert (
        "Путешествие изменилось с тех пор, как вы открыли эту страницу. Посмотрите на текст "
        "таким, как он теперь, и решите снова." in text_of(response)
    )
    assert run.jobs() == []


def test_a_flow_that_waits_for_the_runner_offers_no_form(run, world, trip):
    """``waiting`` is a flow mid-flight: the next step waits for the runner,
    and no form of the page starts anything next to it."""
    services.apply_plan(
        run.trip,
        run.material.plan,
        source=build_input(
            Snapshot(run.material.snapshot, trip_id=run.trip.pk, revision=run.trip.current_revision)
        ),
        model_call_id=uuid.uuid4(),
        expected_revision=run.trip.current_revision,
    )
    content = text_of(page(owner_of(run.trip)).get(path_of(run.trip)))
    assert "Следующий шаг ждёт своей очереди." in content
    for action in ("generate", "approve", "retry"):
        assert f'value="{action}"' not in content


def test_a_stopped_flow_offers_no_action_at_all(run):
    """What was stopped is not quietly started again by this page: it has no
    Generate, no Approve and no retry until something else starts the flow."""
    run.to_the_review()
    run.stands.queue.cancel_all(run.trip)
    content = text_of(page(owner_of(run.trip)).get(path_of(run.trip)))
    assert "Работа остановлена, текст не закончен." in content
    for action in ("generate", "approve", "retry"):
        assert f'value="{action}"' not in content


def test_a_retry_when_nothing_failed_is_refused_with_its_reason(run):
    """A 409 that means "nothing to retry" says so, and is not read as the
    trip having changed."""
    run.to_the_review()
    run.review(CLEAN)
    run.drain()
    assert run.state()["flow"]["failed"] is None
    client = page(owner_of(run.trip))
    response = client.post(path_of(run.trip), form("retry"))
    assert response.status_code == 409
    assert "Неудавшегося шага нет" in text_of(response)


def test_a_paused_flow_names_the_reason_of_the_runner_and_offers_the_resume(run):
    """The runner holds a step for the person (the budget refused the call,
    PR-07): the page says so in its own words, carries the reason the runner
    kept, and offers the one form that moves it -- the resume of the
    runner."""
    job = run.start()
    job.status = jobs_standin.PAUSED
    job.reason = "The budget has no room for this model call, so it was not made."
    content = text_of(page(owner_of(run.trip)).get(path_of(run.trip)))
    assert "Работа остановлена: шаг ждёт вашего решения." in content
    assert "The budget has no room for this model call, so it was not made." in content
    assert 'value="resume"' in content
    for other in ("generate", "approve", "retry"):
        assert f'value="{other}"' not in content
    response = page(owner_of(run.trip)).post(path_of(run.trip), form("resume"))
    assert response.status_code == 303
    assert (job.status, job.reason) == (jobs_standin.QUEUED, "")


def test_a_resume_when_nothing_is_paused_is_refused_in_words(run):
    """A 409 that means "nothing to resume" says so, in the words of the
    language of the trip."""
    response = page(owner_of(run.trip)).post(path_of(run.trip), form("resume"))
    assert response.status_code == 409
    assert "Нет шага, который ждёт вашего решения" in text_of(response)


def test_a_conflict_that_says_nothing_is_read_as_the_trip_having_changed(run, monkeypatch):
    """A 409 may carry no details at all -- the runner of main refuses a
    retry that another step won with no reason named. The page reads it as
    the trip having changed, in its own words, and says nothing technical."""
    a_failed_repair(run)
    failed = run.repairs()[-1]
    assert run.state()["flow"]["failed"]["retryable"] is True

    def another_won(_trip, job_id):
        raise errors.conflict("This job cannot be retried now.")

    monkeypatch.setattr(run.stands.jobs, "retry", another_won)
    client = page(owner_of(run.trip))
    response = client.post(path_of(run.trip), form("retry"))
    assert response.status_code == 409
    content = text_of(response)
    assert "Путешествие изменилось с тех пор, как вы открыли эту страницу." in content
    assert "This job cannot be retried now." not in content
    assert (failed.status, failed.attempts) == ("failed", 3)  # nothing was started again


# --- The issues, the failed step, and the one action ------------------------------------------


def test_a_text_blocked_on_a_proven_fault_names_the_rule_and_the_way_out(run):
    a_failed_review(run)
    content = text_of(page(owner_of(run.trip)).get(path_of(run.trip)))
    assert "Цитата, которой вы не говорили" in content  # the fault, in words
    assert "Найдено самой проверкой" in content  # proven by the code
    assert "часть 2 (Эпизод) · критично" in content
    # The check's own words, as plain text: the passage it compared, named.
    assert "The passage" in content  # the words of the check, as they are
    assert "Приготовьте блинчик сами" in content
    assert "Что сделать:" in content  # and what the check suggests
    # The invariant is named, and the way out is a correction, not a button:
    # nothing here approves the text away, and no confirmation is offered.
    assert "Правило книги нарушено" in content
    assert "напишите текст заново" in content
    assert "Я прочитал(а) критичные замечания" not in content
    assert 'name="confirm"' not in content
    assert "Теперь оно в тексте" not in content  # nothing was cured here
    assert "будет написана заново" not in content  # the hint is for the missing source alone
    for other in ("retry", "generate", "approve"):
        assert f'value="{other}"' not in content
    for internal in TECHNICAL:
        assert internal not in content, internal


def test_a_missing_protected_source_is_shown_with_its_hint(world, trip, stands):
    """The code-origin remark for a source the user protected and no text
    carries shows what it means and where to look: the hint of the round.
    The repair that carries it cures the remark -- what was cured stays on
    the page, labelled, while the words stand -- and the round's own review
    (the words now cite what they had to) ends it with the page ready."""
    run = flow_tests.protected_by_both(world, trip, stands)
    Trip.objects.filter(pk=run.trip.pk).update(phase="interview_closed")
    run.to_the_review()
    run.review(CLEAN, CLEAN)  # the round asks its own review after the citation changed
    run.run(run.reviews()[0])  # the round's remark stands, its repair queued
    content = text_of(page(owner_of(run.trip)).get(path_of(run.trip)))
    assert "История или факт, которые вы просили сохранить, отсутствуют" in content
    assert "Найдено самой проверкой" in content
    assert "будет написана заново" in content
    (repair,) = run.repairs()
    run.write("u01", flow_tests.citing_the_protected(written.the_first()))
    run.run(repair)  # the repair's words stand; the round's own review is queued
    content = text_of(page(owner_of(run.trip)).get(path_of(run.trip)))
    # Cured: what was cured stays on the page, labelled, and the hint of the
    # round is said no more.
    assert "Теперь оно в тексте: повторное написание это исправило." in content
    assert "будет написана заново" not in content
    run.drain()
    assert run.state()["ready"] is True
    content = text_of(page(owner_of(run.trip)).get(path_of(run.trip)))
    # The round's own review carries no remark, and the text is ready for
    # the approval.
    assert "История или факт" not in content
    assert "Найдено самой проверкой" not in content
    assert 'value="approve"' in content and 'value="retry"' not in content


def test_trying_the_failed_step_again_goes_through_the_runner_and_never_restarts(run):
    a_failed_repair(run)
    before = text_of(page(owner_of(run.trip)).get(path_of(run.trip)))
    assert "Шаг, на котором остановилось: пишутся части текста." in before
    assert 'value="retry"' in before and "Повторить неудавшийся шаг" in before
    failed = run.repairs()[-1]
    made = len(run.jobs())
    client = page(owner_of(run.trip))
    response = client.post(path_of(run.trip), form("retry"))
    assert (response.status_code, response.url) == (303, path_of(run.trip))
    # The person's retry keeps the attempts the runner's own used up.
    assert (failed.status, failed.attempts, run.queue.retried) == ("queued", 3, [failed.id])
    assert len(run.jobs()) == made  # nothing was started again
    after = text_of(client.get(path_of(run.trip)))
    assert "Сейчас: пишутся части текста. Осталось шагов: 1." in after
    assert 'value="retry"' not in after  # the step runs; there is nothing to try again


def test_an_issue_the_code_cannot_prove_is_shown_as_a_remark_and_the_text_can_be_approved(run):
    run.to_the_review()
    run.review(
        review(issue("generic_filler", severity="major")), review(issue("voice", severity="minor"))
    )
    run.write("u02", flow_tests.another_title())
    run.drain()
    content = text_of(page(owner_of(run.trip)).get(path_of(run.trip)))
    assert "Голос повествования" in content and "часть 2 (Эпизод) · замечание" in content
    assert "Замечание редактора: программой не проверено" in content
    assert "Проверено по вашим исходным словам" not in content
    assert "Текст написан. Прочитайте его: судить о нём вам." in content
    assert 'value="approve"' in content and 'value="retry"' not in content
    # A ready text needs no confirmation: there is nothing to acknowledge.
    assert 'name="confirm"' not in content


def test_a_text_blocked_on_the_remarks_of_the_model_is_approved_on_one_confirmation(run):
    """The page says the text is blocked on remarks the program did not check,
    shows each of them as what it is, and approves only on the one explicit
    confirmation that they were read -- which posts what it named."""
    run.to_the_review()
    run.review(review(issue("contradiction")), review(issue("contradiction")))
    run.write("u02", flow_tests.another_title())
    run.drain()
    assert run.state()["blocked"]["proven"] is False
    client = page(owner_of(run.trip))
    content = text_of(client.get(path_of(run.trip)))
    assert (
        "Проверка сообщает о критичных замечаниях, которые программа не сверяла "
        "с вашими исходными словами." in content
    )
    assert "Я прочитал(а) критичные замечания редактора (1) и подтверждаю: текст верен." in content
    assert "Два места говорят разное" in content
    assert "Замечание редактора: программой не проверено" in content
    assert 'value="retry"' not in content and 'value="generate"' not in content
    # Without the confirmation nothing is approved.
    refused = client.post(path_of(run.trip), form("approve"))
    assert refused.status_code == 409
    assert (
        "Прежде чем утвердить текст, подтвердите каждое критичное замечание проверки,"
        in text_of(refused)
    )
    assert Approval.objects.count() == 0
    # With it, the approval is recorded with exactly what the page named.
    named_review = re.search(r'name="acknowledge_review" value="([0-9a-f-]+)"', content).group(1)
    named_ids = re.search(r'name="acknowledge_issues" value="([0-9,]+)"', content).group(1)
    approved = client.post(
        path_of(run.trip),
        form(
            "approve",
            confirm="on",
            **{"acknowledge_review": named_review, "acknowledge_issues": named_ids},
        ),
    )
    assert (approved.status_code, approved.url) == (303, path_of(run.trip))
    approval = Approval.objects.get()
    assert approval.acknowledged_issues == ["0"]
    assert str(approval.acknowledged_review_id) == named_review
    after = text_of(client.get(path_of(run.trip)))
    assert "Вы утвердили этот текст: " in after
    for gone in ("approve", "generate", "retry", "confirm"):
        assert f'name="{gone}"' not in after


def test_the_confirmation_that_names_what_is_no_place_approves_nothing(run):
    """The places of the remarks come to the service only as the page wrote
    them: a confirmation whose list of places was tampered into what is no
    whole number reads as none named, the approval is refused, and nothing
    is recorded."""
    run.to_the_review()
    run.review(review(issue("contradiction")), review(issue("contradiction")))
    run.write("u02", flow_tests.another_title())
    run.drain()
    assert run.state()["blocked"]["proven"] is False
    client = page(owner_of(run.trip))
    content = text_of(client.get(path_of(run.trip)))
    named_review = re.search(r'name="acknowledge_review" value="([0-9a-f-]+)"', content).group(1)
    approved = client.post(
        path_of(run.trip),
        form(
            "approve",
            confirm="on",
            **{"acknowledge_review": named_review, "acknowledge_issues": "²"},
        ),
    )
    assert approved.status_code == 409
    assert (
        "Прежде чем утвердить текст, подтвердите каждое критичное замечание проверки,"
        in text_of(approved)
    )
    assert Approval.objects.count() == 0


# --- The Approve form -------------------------------------------------------------------------


def test_a_text_ready_while_the_review_remarked_a_source_the_book_cites_is_approved(
    world, trip, stands
):
    """The reviewer's remark that a protected source is missing stands only
    for what no text cites: the book cites what was named, so the decision
    keeps no block and the remark is cured -- not a place to acknowledge.
    The page says the text is ready and its plain approval is recorded."""
    run = flow_tests.protected_by_both(world, trip, stands)
    Trip.objects.filter(pk=run.trip.pk).update(phase="interview_closed")
    run.to_the_review(second=flow_tests.citing_the_protected())
    run.review(review(issue("missing_protected", sources=["answer:a04"])))
    run.drain()
    state = run.state()
    assert (state["status"], state["ready"]) == ("ready", True)
    # The remark of the model that the words of the text answer is cured.
    assert state["review"]["remarks"] == []
    assert [row["cured"] for row in state["review"]["issues"]] == [True]

    client = page(owner_of(run.trip))
    content = text_of(client.get(path_of(run.trip)))
    assert 'value="approve"' in content
    assert 'name="confirm"' not in content  # there is nothing open to acknowledge
    approved = client.post(path_of(run.trip), form("approve"))
    assert (approved.status_code, approved.url) == (303, path_of(run.trip))
    approval = Approval.objects.get()
    assert approval.acknowledged_issues == []
    assert approval.acknowledged_review_id is None


def test_approve_is_not_offered_while_the_text_is_unwritten_or_failed(run):
    client = page(owner_of(run.trip))
    before = text_of(client.get(path_of(run.trip)))
    assert 'value="approve"' not in before and "Утвердить текст" not in before
    assert 'value="generate"' in before  # the empty trip can be generated
    a_failed_review(run)
    failed = text_of(client.get(path_of(run.trip)))
    assert 'value="approve"' not in failed and "Утвердить текст" not in failed
    assert 'value="retry"' not in failed  # a kept review is not asked again


def test_the_text_that_is_ready_is_approved_by_its_owner_and_the_page_says_so(ready):
    client = page(owner_of(ready.trip))
    content = text_of(client.get(path_of(ready.trip)))
    assert 'value="approve"' in content and "Утвердить текст" in content
    assert "Текст утверждаете только вы. Замечания выше даны для вашей оценки." in content
    assert 'value="generate"' not in content

    approved = client.post(path_of(ready.trip), form("approve"))
    assert (approved.status_code, approved.url) == (303, path_of(ready.trip))
    assert Approval.objects.count() == 1
    after = text_of(client.get(path_of(ready.trip)))
    assert "Вы утвердили этот текст: " in after
    for gone in ("approve", "generate", "retry"):
        assert f'value="{gone}"' not in after
    for internal in TECHNICAL:
        assert internal not in after, internal


def test_approving_a_text_that_is_not_ready_is_refused_in_words_and_records_nothing(run):
    client = page(owner_of(run.trip))
    response = client.post(path_of(run.trip), form("approve"))
    assert response.status_code == 409
    assert "Текст ещё не готов к утверждению." in text_of(response)
    assert Approval.objects.count() == 0


def test_a_post_that_is_no_form_of_the_page_is_refused_and_does_nothing(ready):
    client = page(owner_of(ready.trip))
    response = client.post(path_of(ready.trip), {"action": "approve"})
    assert response.status_code == 400 and Approval.objects.count() == 0
    response = client.post(path_of(ready.trip), form("erase"))
    assert response.status_code == 400 and Approval.objects.count() == 0


# --- The language of the trip -----------------------------------------------------------------


def test_the_page_speaks_the_language_of_the_trip(world, stands):
    user = get_user_model().objects.create_user("author", password=PHRASE)
    trip = trips.create_trip(user, language="en", consent=True)
    Trip.objects.filter(pk=trip.pk).update(phase="interview_closed")
    client = page(user)
    before = text_of(client.get(path_of(trip)))
    assert "I agree that the texts are written by the configured AI provider" in before
    assert "Close the interview first, if it is still open" in before
    assert "Я согласен" not in before
    run = flow_tests.Run(stands, flow_tests.Material(world, trip))
    run.to_the_review()
    run.review(CLEAN)
    run.drain()
    content = text_of(client.get(path_of(trip)))
    assert "The text is written. Read it: it is yours to judge." in content
    assert "revision 1 · complete" in content and "2 of 2 parts written" in content
    assert "Текст написан" not in content
    assert "Я согласен" not in content

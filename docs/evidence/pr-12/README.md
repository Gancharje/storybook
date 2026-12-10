# PR-12 evidence

What was verified with Django's test client on the development machine
(Windows x64) on 2026-12-08 and, after the integration, on 2026-12-09,
against the lane's own PostgreSQL database (`lane_e`). The stand-in of
`tests/interview_standin.py` is held to the real session of PR-11 (the
barriers raise 409 by code from `interaction`, wrong member types are
400 `invalid` naming the member, a finished interview is refused as not
stopped, a replay after a stop is 409 `stopped`, any of the five skips is
a way to leave any question, a context-only stage carries `context_only`);
the two `_real` modules run the same walks against
`travelbook.interview.services` itself — unskipped since the integration
onto PR-11, below. Nothing here contains secrets or personal data; every
string on a screen is synthetic.

## The screen and its four states

- One question per screen, label by label against the scripted plan, in
  Russian and in English: options as real radio/checkbox inputs with their
  labels, photos as radio inputs whose label is the thumbnail with its alt
  text, the stage eyebrow, the progress counts ("Answered 0 · Remaining 4"),
  and nothing of any other stage of the plan on the page.
- Finished: the complete screen with the progress, no stop or resume form,
  the story still open. Stopped: the stopped screen with the explicit resume
  (and the honest lead when the interview may not be resumed). Nothing to
  answer: the waiting screen with the check-again link.
- The voluntary story on every screen, never required, closed unless the
  plan opens it, a story draft opens it, or it has something to say; saved
  verbatim (spaces, line breaks, two spaces kept) and said to be saved once;
  an empty story is no story, and the screen says so; a story after a stop
  saves and does not resume the interview.

## The four commands

- Answer: options, one photo by its exact reference, free text verbatim as
  typed, the five skip statuses each as its own button and stored as its own
  status; an unknown skip status of the plan draws no button and is refused
  by the form; an unknown choice is 422, said in the page's words, with the
  same question shown again.
- One kind per answer: a status with anything else, an option with a photo,
  an option or a photo with text is refused by the form before the session
  is asked; typed words come back once, in their field where the question
  asks for one, shown to be copied where it does not.
- Stop keeps every stored answer and shows the state; resume goes on at the
  same question; a resume refused on a screen that runs says the interview
  was already running; a resume the session refuses for now
  (`not_allowed_now`) is said by its own sentence — the questions are not
  ready; a resume posted on a finished interview (its route, for the screen
  has no such form) changes nothing and is said on the finished screen; a
  stop from a screen the trip left behind is said by the trip-changed
  sentence, not by "did not stop".
- The CSRF check enforced on all four forms; the methods each route does not
  have are 405 with `Allow`; a trip of somebody else is one 404 page, byte
  for byte, on every route, and the session is never asked; a visitor
  without a session is sent to sign-in from every route.

## Idempotency, staleness, barriers

- The nonce of a form is the idempotency key: a second press of the same
  form is answered by the session as a replay (the same screen, nothing
  stored twice) or as 409 `conflict`, both shown calmly; the same key with
  another body is a conflict that stores nothing.
- A stale question or version comes back as the current screen with the
  calm notice; an answer for a stopped interview is the stopped screen; a
  trip that changed under the screen is the conflict notice, with the
  current revision on the fresh form.
- The barriers (parametrised over `analysis_incomplete`, `not_grouped`,
  `grouping_stale`, `not_planned`, `plan_stale`, the session's 429 and an
  unknown 4xx code, raised from `interaction` and from `state`): the waiting
  screen with each code's own truthful sentence — what happened and what the
  person can do — in both languages, answered 409, with no `django.request`
  ERROR record, and each of the four commands lands on it after its
  redirect. A refused answer over a barrier keeps its words (shown once, to
  be copied); a refused story keeps its text in its form.
- The limits are on the page: `maxlength` = the revision's
  `trips.limits_of(trip).max_story_chars` — the same snapshot the session
  checks — on both text fields with a bilingual hint; a story one character
  over the limit is refused on the page (422) in both languages, with the
  notice on the field and nothing sent to the session.
- What nobody can see: a soft hyphen, a zero-width space and a control
  character are removed from an answer and from a story before anything is
  sent — the characters the session's text rules refuse — the words are
  stored as they look, and the screen says so once in both languages;
  visible text goes as typed; a text that is nothing but such characters is
  refused as an empty answer, the session not asked.
- A stage the plan marks context-only says what the flag means next to its
  photos, in both languages ("The photo chosen here shows the theme in its
  context — it does not lead the theme." / «Выбранное фото покажет тему в
  её контексте — открывать тему оно не будет.»); the eyebrow keeps the
  stage label the session gave the stage, and the words are not said twice;
  a stage without the flag says nothing.

## What is on the page, and what is not

- Only thumbnails that are paths of this site are images; an off-site
  thumbnail is dropped and the tile shows its alt text; a photo without a
  reference or a string alt never shows the word "None"; thumbnails carry
  `loading="lazy"` and their size. The session's own additions to its
  answers (an internal key, a cost) never reach the page or the API answer.
- The question, the labels, the alt texts and the references of the session
  are escaped, never interpreted (a `<script>` in any of them stays text);
  nothing of the query string is shown that the screen did not write.
- The API answers the contract's members alone, with `thumb_url` passing the
  site-path test, the key rule of the project (1–128 characters, from
  `trips.rules`; 129 and 200 are refused before the session is asked), a
  replayed answer named by `Idempotency-Key-Replayed`, and the error shape
  for every refusal, with 401/403/404/405 and malformed bodies as elsewhere.
- The script's static checks: its text holds no `innerHTML`,
  `insertAdjacentHTML` or `eval`; every guarded form carries the hidden
  input that holds the pressed action for an old browser; the pageshow
  handler returns unless the screen came back from the back/forward cache
  (the "was not sent" notice survives the load); a submission in the first
  moments of a fresh screen sends nothing (`performance.now() < 400`); kept
  words carry the question they were typed for; a selected chip carries a
  non-colour cue (a 2 px edge and bold words); the stylesheet's colours
  live in the tokens; the trip page links to the interview.
- The real-session modules: `tests/test_web_interview_real.py` and
  `tests/test_api_interview_real.py` — 9 tests on the fix rounds' branch,
  all skipped then, with the reason naming the six functions that raised
  `NotImplementedError`. Since the integration onto PR-11 they run
  unskipped — 15 tests: what a trip without a plan gives (the barrier's
  waiting screen beside the saved story, the barrier of an answer, the
  stop that begins the interview and the 409 `conflict`
  `{"reason": "not_allowed_now"}` of its resume) and the walks over a real
  plan, listed in the integration section below.

## The integration onto PR-11 (2026-12-09)

The lane's eleven own commits were rebased `--onto 40b84a9`, the head of
PR-11's lane, and the contract stub of `travelbook/interview/services.py`
was replaced by the session itself. PR-12 brings no migration, so none was
renumbered. What the reviews' integration lists asked, and what was done:

1. The three tests the fix round left for the rebase, written with the kit
   of PR-11's lane (`tests/test_interview_kit.py`), and the two `_real`
   modules unskipped (the skip machinery of the stub — the probe of the six
   `NotImplementedError`s — is gone with the stub):
   - the resume of a stopped interview with a plan in force answers 200
     with the state of a running interview, and the walk goes on from the
     prompt that waited, through the endpoint alone, to the end;
   - a stop across a real plan: one answer stored and kept through the
     stop, an answer after the stop refused 409 `stopped` and storing
     nothing, a resume that finishes the walk, and a stop of the finished
     interview that changes nothing;
   - the four-stage walk of the page against a real plan: a question per
     screen, the photo chosen by the exact reference the plan gave it,
     skip, stop and resume in the middle, the story told at the end.
2. PR-11's review, W8, on the page: the context-only stage's words are
   said once — the eyebrow carries the session's `stage_label` ("Фото для
   контекста") and the line next to the photos says what the flag means,
   in other words, in both languages, with a test on a stage whose label
   is the session's own word; a refused stop or resume is said by its own
   truthful sentence (the session refuses the two with 409 `conflict`: a
   stale screen is the trip-changed sentence, a resume refused
   `not_allowed_now` is said as "the questions are not ready now" —
   `?after=cannot_now` — and "did not stop" is said of neither; a 429
   still says what the command did not do); the text a form sends is
   stripped of what the session's text rules refuse — the control
   characters (`Cc`) as well now, the tests carry one.
3. What was left as named, not done: the shared `unstorable()` that the
   second review expected the page to use at the rebase is on the base
   since PR-08 (`travelbook/core/text.py`) but is not the session's rule —
   it keeps characters the session's text rule refuses (a soft hyphen, a
   zero-width space among them). The page follows the session with a local
   rule of its own, and says so; one rule of a storable text for the
   session, the page and the shared helper is owed (ADR-0041). The
   `"replayed": True` marker of `_replayed` is on the base already;
   the real module asserts the `Idempotency-Key-Replayed` header of a
   replayed story.

## Commands (the integrated head `603102e`, 2026-12-09)

```
bash lanes/t.sh E tests/test_web_interview.py tests/test_api_interview.py
     tests/test_web_interview_real.py tests/test_api_interview_real.py
     tests/test_surface.py tests/test_architecture.py
     → 256 passed (the two stand-in files 185, the two real modules 15 —
       none skipped, surface and architecture 56)              exit 0
bash lanes/t.sh E tests/test_web_interview.py tests/test_api_interview.py
     → 185 passed (113 before the first fix round)              exit 0
python -m ruff check .                                           exit 0
python -m ruff format --check .          (254 files)             exit 0
python manage.py makemigrations --check --dry-run                exit 0
python -I tools/test_check_engineering_kit.py                    exit 0
python -I tools/check_engineering_kit.py .                       exit 0
```

The files below PR-12 on this head, unchanged and green (byte-identical to
the base `40b84a9`, one pytest process at a time): PR-10's `tests/test_l3_*.py`
— the record of that day says seven files, 257 passed, exit 0; the branch
holds eight `tests/test_l3_*.py`, and the count of that old command is not
claimed again here: the full suite in CI runs them all; PR-11's nine files
(`test_interview_kit.py`, records, session, stop, transitions, effects,
budget, contract, `test_core_refs.py`) and `tests/test_migrations.py` →
233 passed in 249.5 s, exit 0. The full suite: not run locally, for CI.
The exit codes are recorded in `PROGRESS.md`. The screenshots of the two
widths in both languages and the keyboard/focus review are the browser
pass, below.

## Browser pass

The Lead ran the page in a real browser (Edge through Playwright) against the
development server of a detached working copy of the committed head, with the
TEST STAND-IN of the session: the plan and the answers are scripted, so this is
the page, its styles, its script and the upload of the photos, not a working
interview. The POSTs are counted in the server's own log, not in the browser.
This is a pass by hand through a scripted browser, written down afterwards;
it is not an automated regression — no test of the repository drives a
browser (a known low, ADR-0041).
Two passes: the first at `3d07f39` (after the first fix round), the second at
`d6aaf7d` (after the second), on 2026-12-08.

The first pass found two defects and one design note, and the second confirms
the fixes:

- **A submit inside the first 400 ms of a fresh load sends nothing.** The test
  fixes `performance.now()` at 100 ms, then presses "Далее": no navigation, no
  POST, the form is not marked as sent. The same press after that sends one
  POST and advances one stage. (In the first pass the second click of a double
  click landed on the next screen and submitted it empty.)
- **Three `button.click()` in one task: one POST, one stage.** Three Enter
  presses on the focused button: one POST, one stage.
- **The dropped press is said after the load.** Text typed in the story, then
  "Остановить интервью": the guard "Текст в поле «Ваша история» ещё не
  сохранён." appears with its text focused and the stop is not sent (no POST).
  "Сохранить текст" makes one POST to the story; the next screen says "История
  сохранена." (focused) and keeps "Кнопка «Остановить интервью» отправлена не
  была — нажмите её ещё раз." visible. In the first pass that notice was
  hidden by the load.
- **Stop and resume.** "Остановить интервью": one POST, the stopped screen with
  its heading focused and "Отвечено 3 · Осталось 1" kept. "Продолжить
  интервью": one POST, the question returns with its heading focused.
- **Back after an answer** shows the current screen ("Интервью завершено",
  "Отвечено 4 · Осталось 0") with one form, the story's; no stale form.
- **A checked chip is not told by colour alone:** its edge grows from 1 px to
  2 px and its words go from 400 to 700 (Russian at 1280 px, English at 360 px).
- **No horizontal overflow at 360 px** (English at the first and the last
  stage, the Russian barrier screen) nor at 1280 px: the document is as wide
  as the viewport.
- **The context-only stage** says so next to its photos: "A photo for context"
  under the eyebrow "Stage 3 · A photo in its context".
- **The barrier `not_planned`** (answered 409): the notice "План вопросов
  составляется — проверьте ещё раз чуть позже." / "The plan of the questions is
  being made — check again in a moment.", focused, no answer form and no stop
  form, the links "Вернуться к путешествию" and "Проверить снова".

Not looked at again in the second pass, and unchanged since the first: the
Tab order and the 3 px outline of every stop — looked at once, in the first
pass at `3d07f39`; no screenshot of it was kept. Recorded, not defects of
this PR: the heading carries its focus outline on every load (a design
question for PR-29); with the real session of PR-11 the eyebrow of a
context-only stage and the line next to the photos would say the same
words — taken in the integration onto PR-11 (item 2 of the section above).

A third look, on 2026-12-09, at the integrated head `603102e` (this PR on
PR-11's head `40b84a9`), served from a detached working copy with the test
stand-in as the two passes above: the start state at 1280 px in Russian and
at 360 px in English — the heading with its focus outline, the three chips,
the two buttons and the story's disclosure in place, and no horizontal
overflow at 360 px (the two `integrated-*` files are what it shows); then
stop — the stopped screen, "The interview is stopped" — and resume — the
question returns with the heading focused. The browser's console held one
line, a 404 of `favicon.ico` (the project has no favicon). Two notes for a
later pull request of the interface, not defects of this one: the orange
focus ring on the question heading is loud on every load and is clipped at
the right edge at 360 px; there is no favicon. This paragraph first said
"the start state only"; the Lead's notes of that evening record the stop and
the resume too, and the paragraph is trued here (2026-12-10).

The screenshots are in `browser/` beside this file:

| File | What it shows |
|---|---|
| `integrated-ru-1280-start.png` | the start state at 1280 px on the integrated head `603102e`, Russian |
| `integrated-en-360-start.png` | the start state at 360 px on the integrated head `603102e`, English |
| `ru-1280-dropped-notice.png` | "История сохранена." with the dropped press said below it |
| `ru-1280-stopped.png` | the stopped screen |
| `en-360-start.png` | the first stage at 360 px, English |
| `en-360-chip-selected.png` | a checked chip: the thicker edge and the bold words |
| `en-1280-start.png` | the first stage at 1280 px, English |
| `ru-360-barrier.png` | the barrier screen at 360 px |

To repeat: serve a detached working copy of the head with the stand-in in
place of `interview.services`, sign in, and read the POSTs in the server's
log; one pass per start of the server, since the scripted session is one
object.

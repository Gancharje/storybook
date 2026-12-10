# PR-12 evidence

What was verified with Django's test client on the development machine
(Windows x64) on 2026-12-08, after the integration on 2026-12-09, and after
the last review on 2026-12-10 (the last section),
against the lane's own PostgreSQL database (`lane_e`). The stand-in of
`tests/interview_standin.py` is held to the real session of PR-11 (the
barriers raise 409 by code from `interaction`, wrong member types are
400 `invalid` naming the member, a finished interview is refused as not
stopped, a replay after a stop is 409 `stopped`, any of the five skips is a
way to leave any question — the skip a screen shows is `skip` on every
question and is stored as `skipped` — a stale revision is refused before the
barrier, a context-only stage carries `context_only`); the two `_real` modules run the same walks against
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

- Answer: options, one photo by its exact reference, free text as typed —
  line breaks as LF, invisible characters removed (below) — and the skip
  the session shows as one button: the real session shows `"skip"` on
  every question and stores it as `skipped`, and accepts each of the five
  skip statuses sent to it, storing each as its own status. The page
  draws a skip button only when the session names one — a defensive
  handling, for the real session names one on every question. An unknown
  choice is 422, said in the page's words, with the same question shown
  again.
- One kind per answer: a status with anything else, an option with a photo,
  an option or a photo with text, and an answer with nothing in it, are
  refused by the session (422 `invalid_input`) and said in the page's
  words, with the same question again; typed words come back once, in
  their field where the question asks for one, shown to be copied where it
  does not.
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
  notice on the field and nothing sent to the session. The length is
  measured on the words as they are sent — line breaks as LF and no
  invisible character: a text one character over the limit before the
  removal and at the limit after it is accepted, and a story with CRLF
  line breaks at the limit is stored with LF
  (`test_an_answer_at_the_limit_once_the_invisible_characters_are_out`,
  `test_a_story_at_the_limit_with_line_breaks_is_saved_with_lf`). A story
  the session itself refuses as too long is said on the field with the
  limit (`test_a_story_the_session_refuses_as_too_long_says_the_limit`).
- What nobody can see: a soft hyphen, a zero-width space and a control
  character are removed from an answer and from a story before anything is
  sent — the page's own rule, which follows the session's: the session
  refuses such a text with 422 `invalid_input` naming `text`, while the
  shared `unstorable()` of `core.text` keeps a soft hyphen and a zero-width
  space. Proven against the real session by
  `tests/test_web_interview_real.py::test_invisible_characters_are_stripped_on_the_page_and_refused_by_the_session`.
  The words are stored as they look, and the screen says so once in both
  languages — on a stored answer and on a refused one
  (`test_a_refused_answer_with_invisible_characters_says_they_were_removed`);
  visible text goes as typed; a text that is nothing but such characters
  is refused as an empty answer.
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
- The script's checks match whole statements (`tests/test_interview_script.py`,
  since the last round; before it the checks were substrings read by the
  page's own test file): the text holds no `innerHTML`, `insertAdjacentHTML`
  or `eval`; the pageshow handler returns unless the screen came back from
  the back/forward cache, and hides the guard only when it asks about unsaved
  text (the "was not sent" notice survives the load and is said only on a
  screen that holds the form that was not sent); a submission in the first
  500 ms of a fresh screen sends nothing, and a click on a chip or a photo
  tile in the same window takes no choice — the second click of a real
  double click; kept words carry the question they were typed for, and the
  story's words belong to the trip — they come back on any screen, with the
  story opened. CI parses the script (`node --check`, in the `lint` job).
  Every guarded form carries the hidden input that holds the pressed action
  for an old browser; a selected chip carries a non-colour cue (a 2 px edge
  and bold words); the stylesheet's colours live in the tokens; the trip
  page links to the interview.
- The real-session modules: `tests/test_web_interview_real.py` and
  `tests/test_api_interview_real.py` — 9 tests on the fix rounds' branch,
  all skipped then, with the reason naming the six functions that raised
  `NotImplementedError`. Since the integration onto PR-11 they run
  unskipped — 17 tests since the last round (9 and 8): what a trip without a plan gives (the barrier's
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
| `final-ru-1280-start.png` | the first stage at 1280 px on `d8192bef`, Russian: the heading focused, three chips, one skip button, the story's disclosure |
| `final-ru-1280-guard.png` | the guard asking about the story's words, with its two buttons; a chip selected |
| `final-ru-1280-hero.png` | the third stage at 1280 px with the second photo chosen |
| `final-en-360-start.png` | the first stage at 360 px on `3faa84eb`, English |
| `final-en-360-dropped-note.png` | "Your story is saved." and, above it, the note of the button that was not sent — without buttons |
| `final-en-360-hero.png` | the third stage at 360 px, the second photo chosen |
| `final-en-360-finished-story-kept.png` | the finished screen holding the story's words, the story open |

The pass of the final head (2026-12-10, 20:54–21:04 MSK), by the Lead: the
Russian page at 1280 px on `d8192bef`, then — after a fix the pass found —
the English page at 360 px on `3faa84eb`, the head that merges; each on a
server started afresh (the scripted session is one object); the POSTs are
read in the server's log, and where focus lands is read from the page.

- **A story typed together with an answer is not lost.** On the last stage
  (a cue and the story both on the screen) words were typed in the answer's
  field and in the story, then "Save story" was pressed. The guard asked
  about the answer's words; "Save text" sent the answer — the interview was
  complete, "Answered 4 · Remaining 0" — and the finished screen holds the
  story's words in the story's field, the story open
  (`final-en-360-finished-story-kept.png`; the same was seen in Russian at
  1280 px on `d8192bef`).
- **The guard and its note.** Words typed in the story, then "Continue":
  the guard "Your text in “Your story” is not saved yet." appears with its
  text focused and its two buttons; "Save text" makes one POST to the
  story, and the next screen says "Your story is saved." (focused) and "The
  button “Continue” was not sent — press it again."
  (`final-ru-1280-guard.png`, `final-en-360-dropped-note.png`.) Found on
  `d8192bef`: under that note the two buttons of the guard were still
  drawn, and did nothing there. Hidden since `3faa84eb`, and seen hidden on
  `3faa84eb` (`display: none`; the visible buttons of that screen: Sign
  out, Stop the interview, Continue, Skip this question, Save story).
- **Two clicks in one task: one POST, one stage.** "Skip this question"
  pressed twice from one task on the second stage: one POST in the log and
  the third stage on the screen — in both passes.
- **Stop and resume.** "Stop the interview": one POST, the stopped screen
  with "The interview is stopped" focused; "Resume the interview": one
  POST, the question returns with its heading focused.
- **The hero.** The second photo chosen on the third stage, then
  "Continue": one POST, the fourth stage (`final-ru-1280-hero.png`,
  `final-en-360-hero.png`; three tiles of 142 × 107 at 360 px).
- **No horizontal overflow at 360 px** on the first stage, the hero stage
  and the finished screen, nor at 1280 px: the document is as wide as the
  viewport. The script is loaded with `defer`. The focusable elements of the
  second stage at 360 px stand in this order: the link of the site, Sign
  out, Stop the interview, Back to the trip, the four chips, Continue, Skip
  this question, the story's summary, Save story. Not done in this pass: a
  walk with Tab and Enter (the earlier passes did it).
- The requests of each pass in the server's log, each followed by one GET:
  Russian — story, answer, answer, answer, answer (five POSTs); English —
  stop, resume, story, answer, answer, answer, answer (seven).

Recorded, not changed here: the `<html>` of the English page carries
`lang="en"` (read once; the content of the interview carries its own `lang`
— a known low, ADR-0041); no favicon is served — the only error of the
browser's console in the whole pass is a 404 of `favicon.ico`.

To repeat: serve a detached working copy of the head with the stand-in in
place of `interview.services`, sign in, and read the POSTs in the server's
log; one pass per start of the server, since the scripted session is one
object.

## The last round (2026-12-10)

Three reviews ran at once on the head before it, `f546b3c5` — code (FIX
FIRST: one medium, in the script), tests (FIX FIRST: three medium) and
records (records only) — and their rulings were built in five parts on
files that do not overlap. The commits, in the order of the parts, on the
base `f546b3c5` with `main` `62685bf0` (the change of CI) merged first:

- The stand-in, `7ea66fbf`: the skip a screen shows is always `"skip"` and a
  skip is stored as `skipped`; a stale revision is refused before the
  barrier; `expected_revision=""` is no revision; the hero's step is no
  context-only step. Twelve tests that mirrored the old stand-in went red
  by design (10 of the page, 2 of the endpoint) and were brought to the real
  session by the two parts below.
- The script, `7b82c540`: a story typed together with an answer is kept for
  the trip and comes back on any screen, with the story opened; the guard
  of a fresh screen is 500 ms — the double-click interval of Windows — and
  swallows a click on a chip or a photo tile in that window; the note of a
  button that was not sent is said only on a screen that holds that form
  and survives a restoration from the back/forward cache.
  `tests/test_interview_script.py`, NEW, eight checks that match whole
  statements: RED — five failed, three passed — on the script as it was;
  GREEN — eight — after. `7f19f576`: the two checks that read the script by
  substrings are gone from the page's file, and CI parses the script
  (`node --check`, in the `lint` job).
- The real walk of the page, `eeea7249`, `08a816fe`, `12e00612`
  (`tests/test_web_interview_real.py`, 8 → 9 passed):
  `test_the_four_stages_of_the_page_walk_against_the_real_plan` posts the
  second radio of the leading-photo stage and reads the hero back from the
  rows — `["", "", hero, ""]` (RED: the reference of the first radio was the
  one stored);
  `test_invisible_characters_are_stripped_on_the_page_and_refused_by_the_session`
  (RED: a text without the two characters lands on `?after=saved`);
  `test_every_command_comes_back_to_a_screen_that_renders` asserts the
  exact address each of the four commands lands on;
  `test_a_trip_of_somebody_else_is_the_one_404_page_and_the_session_is_not_asked`
  posts the four commands and asserts that no session row exists; the
  walk compares the chips and the images with the interaction's own on
  every screen.
- The page, `b67f3921` … `f83916fe` (`tests/test_web_interview.py`, 121 →
  131 passed; 10 red on the stand-in's change, green after): the notices of
  the barriers say what is true on this base, and `invalid_contract` is said
  as `invalid`
  (`test_an_option_that_cannot_be_stored_is_the_sentence_of_invalid`); the
  words are measured and sent with line breaks as LF and no invisible
  character (three tests named in the section "Idempotency, staleness,
  barriers"); a refused answer that shed invisible characters says so
  (`test_a_refused_answer_with_invisible_characters_says_they_were_removed`);
  the page's own refusals of an answer of two kinds, of an empty answer and
  of a bad key are gone — the session's refusal is what the person sees
  (`test_a_screen_with_nothing_chosen_is_refused_by_the_session`,
  `test_an_answer_of_two_kinds_is_refused_by_the_session`); the screen
  holds the deferred script (`test_the_screen_holds_the_deferred_script`);
  the limit is read under `override_settings(MAX_STORY_CHARS=777)`.
- The endpoint, `5ad80de4` … `0a48ec3e` (its two files, 69 → 72 passed):
  its own copy of the rule of the key is gone — the session refuses a key
  that is not one, with the same 400; the barrier of a fresh trip is
  `analysis_incomplete`, exactly; an answer is replayed under its key with
  the header and the first body
  (`test_an_answer_is_replayed_under_its_key_with_the_header_and_the_first_body`,
  shown red under a scratch change of the header, restored).
- By the Lead, `94701ebc`: the notice of a mixed answer, which no code set
  any more, is gone with its branch and its words; the comment of the
  notices says what the barriers say.
- By the Lead, `3faa84eb`, found in the browser pass (the section above):
  the note of a button that was not sent came with the guard's two buttons,
  which have an errand only on the screen that asked about unsaved words —
  on the screen that follows they did nothing. They are hidden under that
  note now; a ninth check of the script holds it
  (`test_the_dropped_note_shows_no_buttons_that_do_nothing`: RED before the
  change — one failed, eight passed — green after).

On the head after the merges, `d1d8c730` (20:46):

```
bash lanes/t2.sh E tests/test_web_interview.py tests/test_api_interview.py
     tests/test_web_interview_real.py tests/test_api_interview_real.py
     tests/test_interview_script.py tests/test_surface.py tests/test_architecture.py -q
     → 285 passed in 36.14 s                                       exit 0
```

(256 on `603102e`.) With `94701ebc` and `3faa84eb`, on the head that merges:
the same seven files → 286 passed in 34.53 s, exit 0. `ruff check .` and `ruff format --check .` → clean (317
files); `makemigrations --check --dry-run` → no changes;
`python -I tools/test_check_engineering_kit.py` → OK;
`python -I tools/check_engineering_kit.py .` → PASS; `node --check
travelbook/web/static/web/interview.js` → exit 0; `python tools/check_pins.py`
→ OK — all exit 0 (run on `d1d8c730`, and ruff and the script's parse again
after `3faa84eb`). The full suite: in CI, on the head that is pushed.

No model call and no paid call: the page and the endpoint make none, the
tests run against the stand-in and the real session offline, and the money
of this round is the coding agents' alone.

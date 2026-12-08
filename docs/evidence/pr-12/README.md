# PR-12 evidence

What was verified with Django's test client on the development machine
(Windows x64) on 2026-12-08, against the lane's own PostgreSQL database
(`lane_e`). The session is the stand-in of `tests/interview_standin.py`,
held to the real session of PR-11 (the barriers raise 409 by code from
`interaction`, wrong member types are 400 `invalid` naming the member, a
finished interview is refused as not stopped, a replay after a stop is
409 `stopped`, any of the five skips is a way to leave any question, a
context-only stage carries `context_only`); the two `_real` modules run the
same walk against `travelbook.interview.services` itself and are skipped,
by name, until PR-11 is on the branch. Nothing here contains secrets or
personal data; every string on a screen is synthetic.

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
  was already running; a resume posted on a finished interview (its route,
  for the screen has no such form) changes nothing and is said on the
  finished screen; a stop from a screen the trip left behind says it did not
  stop.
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
- What nobody can see: a soft hyphen and a zero-width space are removed from
  an answer and from a story before anything is sent, the words are stored
  as they look, and the screen says so once in both languages; visible text
  goes as typed; a text that is nothing but such characters is refused as
  an empty answer, the session not asked.
- A stage the plan marks context-only says so next to its photos, in both
  languages ("A photo for context" / "Фото для контекста"); a stage without
  the flag says nothing.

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
  `tests/test_api_interview_real.py` — 9 tests, all skipped on this branch
  with the reason naming the six functions that raise
  `NotImplementedError`; they run unskipped when PR-11 is merged. What they
  hold on this branch is what a trip without a plan gives: the barrier's
  waiting screen beside the saved story, the barrier of an answer, the stop
  that begins the interview and the 409 `conflict`
  `{"reason": "not_allowed_now"}` of its resume.

## At the rebase onto PR-11

Three tests are written at the rebase, with the kit of PR-11's lane
(`tests/test_interview_kit.py` of that lane), and the two `_real` modules
are unskipped:

1. The resume of a stopped interview answers 200 with the state when a plan
   of the trip is in force — on this branch's fresh trip it is 409
   `conflict` `{"reason": "not_allowed_now"}`, which is what the module
   asserts here.
2. The stop test with valid bodies across a real plan: a stop of a running
   interview stops it and keeps every answer; a stop of a finished
   interview changes nothing.
3. The four-stage walk of the page against the real service — a question
   per screen, the photo chosen by its reference, skip, stop, resume and
   the story, the way the stand-in tests walk it here.

Two contract points move with the rebase: the page's local set of invisible
characters is replaced by the shared `unstorable()` of
`travelbook.contracts.checks`; and PR-11 adds `"replayed": True` in
`_replayed`, which sets the `Idempotency-Key-Replayed` header the endpoint
already answers with (the stand-in marks its replays the same way).

## Commands (final state of the branch)

```
bash lanes/t.sh E tests/test_web_interview.py tests/test_api_interview.py
     tests/test_web_interview_real.py tests/test_api_interview_real.py
     tests/test_surface.py tests/test_architecture.py
     → 232 passed, 9 skipped (the nine real-session tests)      exit 0
bash lanes/t.sh E tests/test_web_interview.py tests/test_api_interview.py
     → 182 passed (113 before the first fix round)              exit 0
bash lanes/t.sh E -q -p no:cacheprovider      (the full suite,
     once, under the shared lock of the machine)
     → 1387 passed, 19 skipped, 184 subtests passed in 846 s    exit 0
python -m ruff check .                                           exit 0
python -m ruff format --check .                                  exit 0
python manage.py makemigrations --check --dry-run                exit 0
python -I tools/test_check_engineering_kit.py                    exit 0
python -I tools/check_engineering_kit.py .                       exit 0
```

The full suite ran on the lane's own database; its count and the exit codes
of every command are recorded in `PROGRESS.md`. The screenshots of the two
widths in both languages and the keyboard/focus review are the browser
pass, below.

## Browser pass

The Lead records the browser pass here — the script in a real browser
(double click and double Enter send one POST, both guard buttons work, the
focus lands on the notice or the heading, a bfcache back releases the form),
with screenshots at about 360 px and 1280 px in Russian and in English —
before the PR is opened.

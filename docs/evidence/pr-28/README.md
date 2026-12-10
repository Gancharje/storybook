# PR-28 — PDF renderer and preflight: evidence

Lane `lanes/X28`, branch `tb/pr-28-pdf-renderer`, on the head of PR-27
(`745855b`). Everything here was made by the production renderer itself
(`travelbook/publishing/render` + `travelbook/publishing/svgdraw`), not by
the development preview of PR-25 -- that preview's own proof ("every proof
is PR-28's to repeat", ADR-0056) is repeated here on the real pages.

## What the committed files show

Every file below is the renderer's own output; the sheets are the PDFs
rasterized page by page with pypdfium2 (ADR-0005), five pages across, at
one pixel per millimetre. The sample words are the matcher battery's
generic texts about nothing; the pictures are plain synthetic rasters
(120, 140, 160); nothing is anybody's experience.

- `golden-ten-cyrillic.pdf` / `golden-ten-latin.pdf` -- the ten golden
  documents of the handoff (A01, A02, A03, S01, S02, S03, S04, S05, S06,
  V00), one unit each in the golden order, wrapped into a whole book (the
  opening, the closing, the colophon; the spread of P05 counts its two):
  13 pages each, 177038 / 175886 bytes. Cyrillic is set in Noto Serif and
  Lato with the RU sample words, Latin with the EN ones; the labels speak
  the book's language (S03's scene label is the EN "Scene recreated as an
  illustration" in the latin copy), and the colophon's stamp (D05) draws
  its word (RU "Путешествие" / EN "Journey").
- `sheet-golden-cyrillic.png` / `sheet-golden-latin.png` -- contact sheets
  of those PDFs: the ten golden pages and the book's own, in order. What
  to see: the authored geometry of each golden document (the hero pages
  with header/hero/details and their captions, the literary pages, the
  comic's three panels with their beats, the two-story page), the rules
  and decorations at the catalogue's layers, the vector text.
- `book-28-cyrillic.pdf` / `book-28-latin.pdf` -- the whole AC20
  regression book: an opening, twenty topics, four story units, a closing
  -- 28 physical pages (155699 / 155115 bytes), the colophon and the
  padding page included.
- `sheet-book-cyrillic.png` / `sheet-book-latin.png` -- contact sheets of
  the 28-page book: density alternating, no immediate template repeats,
  every page with its title, its crops and its captions.

Both PDFs pass the preflight (`preflight.check` / `check_result`: page
count and size, fonts, glyphs, required slots, overlaps, ppi) with zero
refusal findings; the two renders of one plan are byte-for-byte identical
(test `test_two_renders_of_one_plan_are_the_same_bytes`).

## How the copies were made

From the root of the lane working copy (the pinned fonts under `.fonts`
via `TRAVELBOOK_FONT_ROOT`):

    python -m tests.tools.book_render docs/evidence/pr-28 both

Output: `cyrillic: golden-ten 13 pages (177038 bytes), book 28 pages
(155699 bytes)` / `latin: golden-ten 13 pages (175886 bytes), book 28
pages (155115 bytes)`, exit 0. Re-running the command reproduces the same
bytes (the renderer is deterministic; `invariant=1`).

## What proves the card (tests, one pytest process each)

- `tests/test_publishing_renderer.py` — 48 tests: two renders of one plan
  are the same bytes (and a changed text changes them); the page count and
  the 180 x 240 mm proof size read back from the bytes with pypdf; RU and
  EN text extracted from the bytes; every font the pages set text with is
  an embedded TrueType subset (`FontFile2`); `missing_glyph` refuses (a
  character the pinned face carries no glyph for), `word_too_wide` and
  `too_many_lines` refuse (never shrink, never clip); a `cover` crop draws
  the placement's cut region, `contain` keeps the whole source, a spread's
  window shows its region (read back from the PDF image objects); a crop
  outside its unit is `crop_invalid` and draws nothing, a cover crop is
  recorded in the manifest as centred, and the effective ppi is counted
  over what is drawn (F4, F5); a project SVG draws and its text is
  extracted; a document that is not the writer's own subset is refused by
  name (doctype, script element, remote image, wrong geometry); a
  finalized plan whose text holds a character the faces lack is answered
  422 with `missing_glyph` (no row, no file) and the same refusal reaches
  the runner by name, one attempt (F7); the colophon and padding pages
  draw the template's own hand (the stamp's word); the label speaks the
  book's language; no source id is printed on the page.
- `tests/test_publishing_preflight.py` — 14 tests: one per rule --
  `plan_blocked`, `slot_missing`, `component_missing`, the permitted
  overlap of S03 draws no finding and the same choice without the permit
  is `slot_overlap`, `missing_glyph`, `word_too_wide` and `too_many_lines`
  in RU and EN, `low_ppi` warning in the proof profile and
  `ppi_below_min` refusal with the hard gate on, a source at its slot's
  dpi draws none, and after the render `page_count_mismatch`,
  `page_size_mismatch`, `unembedded_font`; `refuse` raises on a refusal
  and never on a warning.
- `tests/test_publishing_render_service.py` — 13 tests over real rows:
  the gate finalizes once (a second ask from the row); a plan with no
  layout, a missing component and a production still owed are named 409
  conflicts; a moved revision refuses the gate (current revision only);
  a job delivered twice is answered from the row; the render needs the
  finalized row; the stored book carries the PDF under its hash, one
  thumbnail per page, and the manifest (the plan manifest extended, never
  duplicated, with pages, files, hashes, warnings); two renders of one
  plan make two drafts of the same bytes; the registry knows
  `finalize_plan` and `render`; a vector stored as pdf is refused at the
  service by name (`component_format`, 422 -- the F7 contract).
- `tests/test_publishing_pages.py` — 68 tests: the regression over the
  whole library (AC20, AC21) -- all 31 templates x all 53 declared
  variants render and preflight clean (a spread renders its two pages in
  one choice, page 2 drawing its own placements); the golden geometry
  comparison for the ten golden documents (the geometry the render records
  for every placement equals the `rect_mm` of the template JSON document
  itself); the AC20 book of 28 pages renders whole, preflight clean, one
  thumbnail per page, its one warning the colophon's `credits_blank`; with
  every socket refused the render completes (no network, no model call).

Counts and exit codes are in `PROGRESS.md`, as the workflow keeps them.

The closing proof run of this round's first half (one pytest process;
`lanes/t2.sh X28`, `--reuse-db`):

    tests/test_publishing_pages.py tests/test_publishing_preflight.py \
    tests/test_publishing_renderer.py    ->  130 passed, exit 0

(48 + 14 + 68 = 130 collected; preflight did not change this round.) The
render-service file (13 of its own) runs green with it, listed in the
records, but is not part of the brief's named proof.

## The first review's rulings (this round, lane X28)

One line per ruling: what changed, the red line, the green count. The full
truthing of ADR-0059 and PROGRESS is the lane's final move.

- F1: `svgdraw` admits `opacity` on a `rect` and applies it as the writer
  means it (the map halo is a fill-only rect at 0.92, so the fill's alpha;
  `renderers.py:1159`), and `stroke-linecap`/`stroke-linejoin`/`opacity` on
  a `g` are inherited down the tree and applied -- the group's alpha
  carried (ReportLab holds it in the page's ExtGState; the test decided
  applied, not refused). `core/storage.py` gains the `svg` suffix
  (`image/svg+xml`) for the system-made vector sources of V11/I09 (catalog
  `rules.py` keeps its transcription; the rows already name svg); a person's
  upload of an `.svg` stays refused -- pinned by
  `tests/test_upload_api.py` (`not_a_photo`, no red: the behaviour stood);
  a stored SVG is served as an ATTACHMENT under
  `Content-Security-Policy: default-src 'none'` (which carries
  `script-src 'none'`) -- pinned by `test_a_stored_svg_is_an_attachment_no_browser_runs`;
  a vector component stored as `pdf` is refused by name at the service
  (`component_format`). Red:
  `test_the_map_s_label_halo_draws_at_the_opacity_the_writer_means`
  (SvgRefused `svg_attribute` on the rect's `opacity`), plus the group
  opacity, the inherited caps/joins and the V11 renderer's own drawing
  through the interpreter, and the stored-svg service and web tests
  (`InvalidKey: unknown suffix 'svg'`). Green: 13 renderer selections + 2
  service + 1 web + storage file 38. F1(e) probe (scratch): every
  renderer's document (I01-I09, V11, the whole icon vocabulary) and every
  decor placement of the library draws with no text extent outside its
  viewBox -- no writer refused, no stop.
- F9: `svgdraw.draw` refuses a text run whose anchored extent leaves the
  viewBox with `svg_text_overflow` BEFORE anything of the document is drawn
  (a pre-pass over the tree; the run's box is the writer's own model, eight
  tenths of a size above the baseline to two tenths below, measured in the
  face the run draws in, with the writer's own 0.2 mm edge for the rounding
  of its estimate). Red: `test_a_text_run_past_the_viewbox_is_refused_not_clipped`
  (DID NOT RAISE -- the run drew, clipped by the slot). Green: renderer file
  34 + pages 65 + services 13 + storage 42 + web 45, all passing; the
  writers pass it (the F1(e) probe, and the whole-library renders: the two
  reds the rule raised were the pages test's own synthetic "proben" label at
  a fixed 6 mm inside an 11 mm slot -- the fixture now sizes its label to
  the slot, the way the writers measure; no project writer clipped or
  refused).
- F2: the interpreter's refusal tests now pin EXACT codes: the parametrized
  subset test asserts `svg_dtd` (the doctype case now also USES its entity,
  `&a;`, as the ruling wrote it), `svg_element`, `svg_image`, `svg_size` --
  and one test each with its exact code for an external entity (`svg_dtd`),
  a `file:` href and a `..` href (`svg_image`), an `on*` attribute and a
  `style` attribute (`svg_attribute`), a family the vocabulary does not
  carry (`svg_font`, the renderer's own refusal, raised before anything is
  drawn by F9's pre-pass), path data off the writer's vocabulary
  (`svg_path`), and a clip to what the document never defines
  (`svg_reference`). Red (the proof the tests can fail): the doctype
  handler at `svgdraw.py` replaced by `pass` -- the two doctype tests go
  red (the old truthy assertion could not fail; that was the finding);
  restored, green. Green: renderer file 42.
- F3: every content slot of a unit page the plan does not own is
  `slot_missing`, whatever its `required` flag says -- optional content is a
  separate variant, not a blank region (spec/04 line 30; `_slots_of_page`)
  -- and the ONE blank the library itself leaves, the colophon's `credits`
  (P03.colophon, unfilled in every book; the MVP has no credits text),
  stands excused in ONE place by template id and slot id with its reason
  and warns with its own code (`credits_blank`) instead of refusing: the
  template library's open item (PR-23/24), carried in this README's limits
  and in ADR-0059. `single_choice_plan` now builds ONE two-page layout
  carrying BOTH pages' placements -- two layouts of one unit id left page 2
  of P05 and S08 paper (`_layout_of` returned the first for both). Tests:
  page 2 of `P05.windows` and of `S08.scene` drew its placements (the
  pan_right window's image and the pan_cap caption's words; the scene's
  contained picture and the scene_label's RU words -- read back from the
  PDF by what the page holds); the AC20 book names `credits` as a warning
  and nothing else; an unfilled optional content slot is a refusal too.
  Red, the mutation each names: the preflight made to judge only
  `required: true` again (the optional-slot and the credits tests: no
  finding) and the helper keeping only page 0's placements (the page-2
  tests: no image on page 2); each restored byte-for-byte, `git diff`
  empty for the file. Green: pages file 68, preflight file 14.
- F4: a crop outside its unit is refused by NAME, never a bare PIL
  `ValueError`: the `cut` of a cover draw outside `[0, 1)` and a
  `source_window` outside `[0, 1]` are `crop_invalid` with the page and
  the slot, and nothing of the picture is drawn; and the docstring that
  claimed "the crop the matcher proved keeps every subject" says the
  truth instead -- the matcher slides the window, the manifest carries no
  position, the renderer CENTRES (the review's findings (a) and (b)):
  the render manifest records every cover crop as centred. The window's
  position and the subject boxes are PR-26/27's, CARRIED to the merge
  with lane X27 (the Lead's), not built here. Red, the mutation each
  names: `render.py` cut clamped to `[0, 1]` (the `cut` of 1.2 test drew
  instead of refusing) and the manifest NEVER carrying `"crop"` (the
  centred-crop test: `KeyError`). Restored byte-for-byte, `git diff`
  empty. Tests: `cut` of 1.2 gives `crop_invalid` and draws nothing; a
  half-red, half-blue source in a square cover slot -- the bytes the
  renderer embeds, read back as an image, are the centred region and the
  manifest says so. Green (the closing counts of this round, verified by
  `--collect-only` on the final head): renderer file 48, preflight 14,
  render service 13, pages 68 -- one pytest process each; the proof run
  at the end names the exact numbers.
- F5: the ppi of a picture is counted over WHAT IS DRAWN, after the
  crop, in the orientation the picture is drawn in -- one function in the
  renderer (`render.ppi`) that both the renderer and the preflight call,
  and the manifest carries that figure. The reviewer's numbers pinned
  after the lane's own arithmetic: A01 `d1` (70x26 mm) with a 560x420
  source under `contain` is 410 ppi effective -- no `low_ppi`; S08
  `context` (132x142 mm) with a 1800x1200 source under a width cut is 215
  ppi effective -- the warning. Red, the mutation they name (the ppi
  computed on the un-cropped region against the full slot width,
  `preflight.py:289-294`): the A01 test read 203 ppi and warned, the S08
  test read 346 ppi and stayed clean -- exactly the review's two numbers.
  Tests: A01 no-warning and S08 warning (both ways, RU and EN), plus the
  manifest carries the effective figure. Green (the closing counts of
  this round, verified by `--collect-only` on the final head): renderer
  file 48, preflight 14, render service 13, pages 68 -- one pytest
  process each; the proof run at the end names the exact numbers.
- F7: every render-time refusal -- both preflights, the SVG
  interpreter's (`svgdraw.SvgRefused`), a stored file that cannot be
  decoded (its own code `component_decode`, with the component's id in
  the sentence), F4's `crop_invalid` -- reaches the caller and the runner
  as the `ApiError` that carries its code, 422, NOT retryable. The
  conversion is in ONE place, `service.render_trip` (`preflight.refuse`
  still raises `RenderRefusal`; the renderer and the interpreter still
  raise theirs -- the tests of the leaf modules keep pinning those).
  `runner.py` is main's code and was NOT edited: its verdict for an
  `ApiError` of 422 (`runner.py:296-298`) already ends the job FAILED
  with the code in `error_code` and `retryable` false -- the mapping
  needed no line. Tests (the review's two): a finalized plan whose text
  holds `中` (the story component made holding it; a component is written
  once) -- `render_trip` answers 422 with `missing_glyph`, no
  `BookRender` row, no stored file; through the runner (`tasks.run` on a
  real render job) the failure carries the code, `retryable` false, one
  attempt. Red, natural: before the conversion `render_trip` raised
  `RenderRefusal` (the runner test: `error_code 'attempt_failed'`,
  retryable true). The service test of F1c (`a vector stored as pdf is
  refused by name`) now pins the same contract as F7: `ApiError` 422
  `component_format`. Green (the closing counts of this round, verified
  by `--collect-only` on the final head): renderer file 48, preflight 14,
  render service 13, pages 68 -- one pytest process each; the proof run
  at the end names the exact numbers.

## Golden geometry: what the golden set is here

The golden set on this base is the packaged library's ten golden documents
(`library.GOLDEN_IDS`), which PR-23 validated against the handoff's
reference `contracts/templates.json` with the migrations of
`contracts/MIGRATION_NOTES.md` applied (ADR-0052). This PR compares
against that set at the render level
(`test_the_golden_geometry_comes_out_of_the_render_unchanged`): the
rectangles the render records equal the JSON documents' authored
`rect_mm`, and the pages are the proof page's 180 x 240 mm. The raw v0.3
reference file itself lives in the external handoff, outside the
repository; the comparison to it is PR-23's pinned test, not re-done here.

## Limits, honestly

- Not POD-ready (the card's own limit): no bleed, no trim marks, no
  printer profile; the proof page is 180 x 240 mm, no full POD spine or
  cover claim (spec/04).
- The ppi hard gate ships off (`PREFLIGHT_HARD_PPI=false`): below a
  slot's `min_dpi` is a warning in the proof profile; the refusal is the
  print profile's decision.
- A cover crop's window POSITION is not carried by the plan manifest, and
  the subject boxes are not passed by `planned_units` (F4(b), the review's
  finding): the renderer centres every cover crop and the render manifest
  records it as centred. The window's position and the subject boxes are
  PR-26/27's -- CARRIED to the merge with lane X27 (the Lead's), not built
  here.
- No running head or folio: no record carries the words; the zones stay
  white. The colophon's credits text has no record to print; the page
  carries the template's own hand (rule + stamp). NOT DONE, the template
  library's open item (PR-23/24): the colophon's `credits` slot is unfilled
  in every book and the MVP has no credits text -- until a credits-less P03
  exists, the one blank warns with its own code (`credits_blank`) instead
  of refusing, by template id and slot id, in `preflight.py`.
- PDF-side checks (page count, size, fonts embedded, RU/EN extraction)
  are proven with pypdf in the suite; the production image does not carry
  pypdf (`uv sync --locked --no-dev`), so the production preflight judges
  the recorded geometry and the font files, not the bytes.
- The full suite is not run locally (the rule of 2026-12-08 22:10); CI
  runs it on the head the Lead pushes.

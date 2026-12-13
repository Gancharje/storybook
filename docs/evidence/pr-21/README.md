# PR-21 — synthetic local graphics examples

**SYNTHETIC TEST ONLY.** The source images are the geometric drawings
already committed in `tests/fixtures/photos/`: landscape.jpg (JPEG),
portrait.png (PNG), rotated.webp (WebP, oriented). The facts, measurements,
preference, relation and order are synthetic test data; no real person,
trip, document, personal image or provider-generated artwork is used.

Generation pin:
`tests/test_graphics_production.py::test_generate_synthetic_graphics_examples`.

The test uploads, analyses and groups these fixtures using the existing
offline test kit; creates approved evidence-bound requests; calls the
actual `artwork.services.produce()` durable path for V01/I/V11;
authenticates committed content, proof, and exact reuse; and calls
`graphics.preparation.prepare()` for the two unavailable representations.
D05 uses the actual trusted template-owned
`decorations.prepare()` / `reconstruct()` path (proof only, not a
selectable page or semantic request). No generated stand-in drawings.

## Intended export: exactly 28 files

| Output file | Companion JSON | Meaning |
|---|---|---|
| synthetic-source-jpeg.png | synthetic-source-jpeg.json | V01 displayed JPEG-derived photo, I05 anchor context |
| synthetic-source-png.png | synthetic-source-png.json | V01 PNG-derived photo |
| synthetic-source-webp.png | synthetic-source-webp.json | V01 oriented WebP-derived photo |
| synthetic-i01.svg | synthetic-i01.json | I01 exact 4 on 1–5 points scale |
| synthetic-i02.svg | synthetic-i02.json | I02 verified spicy pictogram |
| synthetic-i03.svg | synthetic-i03.json | I03 explicitly confirmed preference |
| none | synthetic-i04-unavailable.json | R21-1 missing period/basis contract; T05 fallback, no number graphic |
| synthetic-i05.svg | synthetic-i05.json | I05 verified displayed anchor, actual JPEG crop/placement/clip |
| synthetic-i06.svg | synthetic-i06.json | I06 three measured swatches from ordered JPEG/PNG/WebP originals |
| synthetic-i07-signed.svg | synthetic-i07-signed.json | I07 verified -2, 0, +2 m, same period and basis |
| synthetic-i08.svg | synthetic-i08.json | I08 explicitly ordered actions |
| synthetic-i09-qualitative.svg | synthetic-i09-qualitative.json | I09 qualitative comparison, no numeric values |
| synthetic-v11.svg | synthetic-v11.json | V11 confirmed places and supported schematic relation |
| none | synthetic-v11-text.json | V11 empty-edge textual place names, no invented route |
| synthetic-d05.svg | synthetic-d05.json | D05 locally authored abstract decorative stamp |

Each file is explicitly labeled synthetic by its filename and JSON
label. SVG/PNG bytes are exported unchanged from the verified output;
the manifests carry original/proxy hashes, actual ordered source and
transformation facts, renderer/configuration/evidence identities and
output digest. The full internal manifest digest is recorded before
replacing UUID-bearing references with synthetic aliases; the public
transformation projection is not a replayable private production proof.
No private storage keys, raw evidence rows or owner/database IDs are
exported. The two unavailable examples are JSON only. The D05 manifest
includes its trusted placement and asset checksums. The test rechecks
written hashes and JSON and asserts unchanged semantic evidence/corpus
and expenditure during production.

## Generation and gate

On the Lead's configured isolated test lane, set the non-secret flag
`TRAVELBOOK_EXPORT_PR21_EXAMPLES=1` and run:

```sh
python -m pytest tests/test_graphics_production.py::test_generate_synthetic_graphics_examples -q
```

Without the flag, the pin runs normally using pytest's temporary
directory. With the flag the output is in git-ignored
`var/pr-21-examples/`. Use a clean export directory; do not copy private
media or other outputs. Review all named files, labels, output hashes
and manifests before staging. Render SVG for review with the pinned
Lato/Noto Serif fonts and the local conversion/proof stack, at full size
and reduced size; inspect glyph placement, occlusion, chart zero/negative
bars and qualitative label. Inspect I05 over the actual displayed
JPEG-derived photo using its manifest rectangle/clip (the exported SVG
is a separate annotation layer), I06 against the ordered source variants,
V11's supported relation vs its text-only variant, and D05 for absence
of credential-like design. Record review findings rather than claim
visual acceptance from automated proof. Copy only the 28 named outputs
into this directory after successful generation and review. Lead records
the actual run, exit status, artifact commit and collect-only count, and
the final exact-head CI run in PR #58's body. Do not stage fabricated or
failed outputs.

Collect-only on the configured lane:

```sh
python -m pytest tests/test_artwork_graphics.py tests/test_graphics_evidence.py tests/test_graphics_measurements.py tests/test_graphics_local_evidence.py tests/test_graphics_decorations.py tests/test_graphics_schematic.py tests/test_graphics_production.py tests/test_catalog_reachability.py --collect-only -q
```

**Status:** generation COMPLETE. The pin passed on the Lead's isolated
lane `lane_f21n` with the export flag; the 28 named synthetic files were
generated through the actual preparation/publication path, reviewed
before staging per the procedure above, and committed at `6c35b481`
together with the exporter sanitizer that drops internal storage-key
names. The committed manifests themselves carry no cache_key; this
sentence names the dropped key only to document the sanitizer. The
committed evidence is gitleaks clean; the content and output digests are
retained as the authentication. The Lead's collect-only at the records
head `ce76ad68` is 100 collected. The final exact records/artifacts-head
CI run stands in PR #58's body via the Lead's gate. LOCAL: the
generation pin passed and the production/evidence/local_evidence
selection (the pin included) ran 24 passed on the Lead's Windows lane;
the full eight-file execution stands in CI, not locally. No
visual-acceptance claim beyond the recorded review findings.

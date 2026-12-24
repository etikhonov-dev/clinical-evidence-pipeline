# Follow a CEA result back to its pixels

Run from the checkout root after [setup](setup-and-provenance.md#prerequisites). Poppler supplies `pdftoppm` and `pdftotext`. Tesseract needs English data. No new Python dependencies are required.

```sh
.venv/bin/python -m clinical_evidence.demos.ocr_demo
TEST_OCR=1 .venv/bin/python -m pytest -q tests/test_alignment.py tests/test_ocr.py tests/test_numeric.py tests/test_scan.py
```

The [demo](../src/clinical_evidence/demos/ocr_demo.py) typesets a fictional row, renders it once and embeds only the grayscale pixels in a fresh PDF. The integration test checks that Poppler extracts no text layer. No PDF, OCR transcript or clinical data is written to the checkout. The lab row is a separate synthetic test. It adds no clinical event to the registry.

## Read the result

On this M2 with Poppler 26.09.0 and Tesseract 5.5.1 the first pass read `9.8 ng/mL` at Python offsets [28, 37). Numeric confidence was 53.53 at 300 dpi and 53.03 at 400 dpi. Both transcriptions matched the supplied structured quantity. Confidence is a word score. The two renders share the same source. The second experiment injects `98 ng/mL` directly into the transcript. It produced `value_conflict` with zero resolved measurements. The OCR engine did **not** drop the decimal in this scan.

| Word | Pixel edges on page 1 at 300 dpi | Edges in thousandths |
|---|---|---|
| 9.8 | 975, 138, 1052, 181 | 650, 460, 702, 604 |
| ng/mL | 1073, 137, 1231, 193 | 715, 456, 821, 644 |

Font substitution, renderers and trained data can change the pixels and readings. The tested English `eng.traineddata` SHA-256 was `7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2`. Check the local path with `tesseract --list-langs`. Capture engine and data versions in the private run manifest when comparing machines. Binary versions are documented here and are not enforced by the Python lockfile.

## Inspect the implementation in test order

1. **Coordinates.** [Geometry tests](../tests/test_alignment.py) use invented words. [PixelBox](../src/clinical_evidence/modalities/alignment.py) uses full-page pixel edges with a top-left origin. A crop starting at (200, 800) puts a local (50, 120) at (250, 920). Left and top round down, right and bottom round up. A page index starts at one. Exact pixel boxes stay with the render that produced them. Use normalized boxes to locate evidence across resolutions. There is no deskew or dewarping transform.
2. **Offsets.** Build a single immutable transcript per page in engine order. Insert a space between words, a newline between lines and two newlines at paragraph or block changes. Record each word's start and exclusive end while appending it. Binary search finds words whose end exceeds the requested start and whose start precedes the requested end. An isolated separator has no box. A partial-word match gets its entire word box. A split word gets multiple boxes. Repeated numbers never require searching by value.
3. **OCR.** [Adapter tests](../tests/test_ocr.py) cover crop-only input, malformed TSV, bounds and errors. [read_page](../src/clinical_evidence/modalities/ocr.py) renders one grayscale page in memory. It sends only the selected rectangle to English Tesseract, initially at 300 dpi with segmentation mode 6. The [TSV fields](https://tesseract-ocr.github.io/tessdoc/Command-Line-Usage.html) identify block, paragraph, line, word, confidence and position. Only word rows supply text. Validate divider geometry and confidence before skipping blank word rows. Translate the engine's local page 1 back to the requested page. Preserve source byte digest, region, dimensions, settings and warnings privately. A 64 MiB input cap, 5,000-pixel edge cap, one OpenMP thread and 30 seconds per subprocess bound the supported workload. These controls do not sandbox a hostile PDF parser.
4. **Clinical graph.** `extract_page` checks the transcript and offset arrays against the page before running rules or hybrid recognition, assertion and linking. It attaches boxes to mentions, assertion cues and relation cues, including the proposal trace, then revalidates the graph. Use `kind="pathology"` for selected diagnosis sections, with one result per page. Never join page-local mention IDs without the page, source revision and extraction run. This conservative policy can miss a specimen continued on a later page. No cross-page ownership is inferred.
5. **Numeric safety.** [Comparison tests](../tests/test_numeric.py) exercise [one serum CEA row](../src/clinical_evidence/modalities/numeric.py). The caller must establish trusted patient, issuer, collection and revision compatibility. The demo supplies this explicitly for a constructed pair. Check the expected PDF digest before OCR. Require an exact accession, serum CEA, one supported unit, a unique linked result, a consistent left-to-right physical row and exact Decimal agreement. Replace the accession prefix with equal-length spaces for clinical analysis only. The original transcript supplies identity and pixel offsets. Both the test and value must be positive, definite, current patient assertions. The [input regressions](../tests/test_input_regressions.py) include an accession that starts with MOTHER. Unknown units, damaged numbers, diagnostics and competing readings withhold automatic agreement. No fuzzy IDs, unit guessing, decimal repair or reference-range correction.
6. **Retry and disposition.** Use `verify_scan` for scans. A numeric score below 80 on an otherwise matching row, an unreadable number or a value conflict triggers one 400 dpi reread of the same region. The cutoff is an uncalibrated cost heuristic. Two low scores may still yield agreement when both match the trusted structured row. Preserve all readings. Any disagreement, failed retry or unresolved first reading prevents agreement. Only the final `ScanCheck.resolved` is the scan comparison result. `Comparison.linked` contains source claims even on conflict. For a synthetic injected transcript use `compare_cea` without fabricating boxes. Neither interface authorizes publication.

[Integration tests](../tests/test_scan.py) include an optional real hybrid path. Set `TEST_NER_DIR` as in [the NER setup](ner.md) alongside `TEST_OCR=1` to exercise it. A correct transcription can still have incorrect layout. This version supports selected English blocks and one simple lab row. It does not validate complex tables, handwriting or the complete absence of PHI.

## Private development check

Only after [freezing the worksheet](annotation.md), run the aggregate-only probe from the checkout root.

```sh
.venv/bin/python -m clinical_evidence.demos.ocr_demo --dev
```

The script verifies the local snapshot digest and DEV PDF pin and selects only the DEV rectangle. It sends no labels to OCR and opens no held-out PDF. It does not replace full protocol verification. The local run yielded 38 words and 269 characters at 200 dpi, then 37 words and 267 characters at 300 dpi. Both produced render diagnostics. Keep those warnings for visual review. Counts give no measure of correctness. Preserve identical transcripts across NLP variants at held-out scoring. The manually selected region does not certify privacy. Unread text may have no boxes at all.

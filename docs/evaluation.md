# Which errors would change a clinical decision?

The [Day 5 synthetic scorecard](../examples/evaluation-post-repair.json) reproduces
the [original results](../examples/evaluation-v1.json) with only the package
fingerprint changed. The [Day 5 safety regressions](../fixtures/safety/v1/protocol.md)
are separate from both scorecards. Both
clinical extractors tied on all 13 linked facts. The comparison provides no
evidence of an accuracy gain from adding NER on these visible examples. A
separate test of PHI detection shows why the *type* of match matters.

| Visible suite | Result | What was verified |
|---|---:|---|
| Clinical text | 12/12 per variant | 13 matching facts, 12 correct decisions, 2 required reviews and 0 unexpected reviews across 10 answerable cases |
| Privacy | 12/12 | 10 accepted derivatives and 2 quarantines, including a scan with identifying OCR words deliberately removed before masking |
| Imaging | 14/14 | 5 measurement cases, 4 reviews, 3 verified derivatives and 2 blocked |
| Reconciliation | 18/18 | 0 false merges in 10 distinct pairs and 0 false splits in 4 same-event pairs. Four eligible cases, no eligibility errors |
| Publication | 20/20 | 9 exact release readbacks and 11 faults with the previous release intact |

The 76 cases exercise different contracts. They reuse source patterns and some
reuse the same evidence. Each suite has its own denominator. No real inputs
contribute to this table.

## Reproduce the result

Run from the checkout root with a fresh output directory. With the [base
installation](../README.md#run-it), this first command needs no external model,
OCR executable or research data.

```sh
.venv/bin/python -m clinical_evidence.demos.evaluation_demo synthetic --clinical-only --out runs/rules
```

For all five suites, install the [optional dependencies and system tools](setup-and-provenance.md#prerequisites),
including Poppler and English Tesseract. Use the pinned [clinical NER](ner.md)
and [PHI](privacy.md#optional-offline-phi-comparison) checkpoints for the paired
run below. Omit either flag to omit that model comparison. A requested model
that cannot load stops the run.

```sh
export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false
.venv/bin/python -m clinical_evidence.demos.evaluation_demo synthetic \
  --ner .local/ner --phi .local/deid-v1 --out runs/paired
cat runs/paired/scores.json
```

The runner records scope, code fingerprint, model revisions and scoring pin.
The [saved example](../examples/evaluation-post-repair.json) records the source snapshot
used here. Later source changes will change the fingerprint. An unsuccessful
suite returns a nonzero exit. If a legacy suite aborts, its failure class replaces
the count because partial results are unavailable.

## Read the evidence

1. **Check the reference first.** The [frozen contract](../fixtures/evaluation/v1/protocol.md)
   binds the five manifests, worksheet protocol, split, OCR settings, model
   digests and [pair labels](../fixtures/evaluation/v1/grouping.json). All five
   original protocols still apply. The [27 worked examples](../fixtures/evaluation/v1/examples.json)
   test the scorer. For example, swapping two parts gives zero matches, two
   extras and two misses. Preserve v1 when changing a policy.
2. **Follow one decision.** Compare S07 in the synthetic prediction and trace
   files against [the answers](../fixtures/challenges/v1/answers.json). An empty
   positive-part list is correct. The fact must still say insufficient. A
   negative assertion would leave the decision correct and fail the case.
   The [adapter](../src/clinical_evidence/evaluation/evaluation_adapter.py) receives the
   text, source kind and optional structured record. The harness joins IDs and
   saves predictions and separate traces before parsing answers.
3. **Check both denominators.** The [scorer](../src/clinical_evidence/evaluation/evaluation.py)
   sums exact matches, extras and misses within source. Precision divides
   matches by predictions, recall by reference facts. F1 divides twice the
   matches by twice the matches plus extras and misses. Zero denominators yield
   null. The paired counts show shared and unique hits and false positives.
4. **Inspect event identity.** R03 groups the lab and scan together. R04 keeps
   two equal values from distinct specimens separate. R09, R11 and R12 test
   the amended part against its previous revision and independent specimens.
   A superseded record still identifies the same event. It supplies no current
   support. Unassigned pairs fail independently.
5. **Separate detection from release.** Among 16 labeled spans in nine texts,
   rules matched 16 exactly. The standalone PHI model matched 2 with 20 extras
   and covered 5 completely. The combined detector matched 10 with 6 extras
   and covered all 16. Coverage allows a wider mask or a category error.
   Only the deterministic policy drives derivative acceptance. The model
   comparisons are diagnostics. No real-world leakage rate follows from them.

## Private pathology sequence

Use the [worksheet](annotation.md) and its original frozen reference. Keep
the environment offline. The following development command verifies the
combined worksheet snapshot locally and processes the DEV PDF alone.

```sh
.venv/bin/python -m clinical_evidence.demos.evaluation_demo dev
```

Inspect the new private development directory under `.local/evaluation-v1`.
Start with `scores.json`, then `discrepancies.json` and the page trace. Each
variant receives the same OCR objects from a single 300 dpi grayscale English
pass with page segmentation mode 6. The [worker](../src/clinical_evidence/evaluation/evaluation_pathology.py)
receives PDF bytes, rectangles and an engine. The separation is an in-process
interface. Use a trusted local machine. The trace contains sensitive OCR words,
positions, warnings and linked graphs. Directory mode is 0700 and file mode
is 0600. Keep all private files out of Git and logs.

* Only manually localized regions are measured. Page is a locator. The unit
  is report, printed part, parent specimen, finding and assertion. A repeated
  tuple across pages counts once. Ownership never carries across pages.
* A failed page stays in the evaluation. A review leaves any unreturned
  reference fact missed. Report-level miss context is descriptive. Check
  warnings and original pixels before assigning a cause. Discrepancy flags
  can overlap. A possible specimen swap requires human confirmation.
* Keep no-target reports in false-positive accounting. Show excluded report
  counts and unclear keys separately. Uncertainty and insufficiency are
  scorable clinical states.

**Stop after DEV until the extractor and scorer are final.** The separate
`lock` subcommand verifies the checkpoint and source pins, then writes a
create-only private lock over the reference, environment, package source,
OCR binaries and English data. It performs no OCR. Only after that, the
`holdout --confirm-primary` subcommand can create the primary directory.
It verifies the lock again, saves predictions before scoring and refuses
a second run. Preserve a partial directory after interruption and document
any recovery separately. These checks detect drift and accidental reuse.
An operator who can rewrite files can also rewrite the lock.

Keep DEV separate from H1–H3. Inspect the held-out discrepancies only after
the primary scores are saved. Preserve the first result and avoid tuning on
these reports. Export only reviewed aggregates. A single reviewer and three
reports cannot establish population performance, whole-report extraction
accuracy, de-identification safety or registry accuracy.

## DEV error analysis

**Both extractors still missed both linked facts.** On the single development
report, neither variant emitted a linked prediction. Each returned two
`ambiguous_part` reviews with no failed pages. Precision is undefined and
recall is 0/2. These results are separate from the primary evaluation.

| Diagnostic on the same DEV region | Before | After |
|---|---:|---:|
| Exact finding and assertion pairs before ownership, per variant | 1/2 | 2/2 |
| Supported parent specimens, per variant | 0 | 0 |
| Exact linked facts, per variant | 0/2 | 0/2 |

The first row is a post hoc diagnostic. Compare the multiset of current
patient findings and assertions before linking, collapsing adenocarcinoma
to carcinoma as in the task vocabulary. Ignore part and specimen only for
this diagnostic. The [frozen score](../fixtures/evaluation/v1/protocol.md)
requires both. The original reviewer clarified one parent after the first
development run. Rescoring the same predictions with only that field
changed left the counts unchanged. The separate sensitivity record stays
private. The original worksheet, scorer and predictions remain intact.

**Rendering.** Both runs had identical OCR words and boxes. Poppler returned
a raster with a stream-length warning. A separate local comparison found
ink in every OCR box and localized the reported offsets to character maps.
That check cannot establish transcription quality. The [OCR adapter](../src/clinical_evidence/modalities/ocr.py)
retains a warning flag and a closed category, discards diagnostic text and
makes no safety inference about the affected objects. Mixed or unfamiliar
messages become `unknown`. Existing privacy and numeric gates still see the
warning. There is no second renderer or retry in the scored path.

**What changed.** The [24 invented cases](../fixtures/development/v1/cases.json)
were fixed before implementing these changes. The original rules passed
5/24. Both final variants pass 24/24. These visible development checks stay
outside the 76 synthetic challenges.

| Cases | What to inspect |
|---|---|
| D01–D08 | [Header recognition](../src/clinical_evidence/extraction/rules.py) accepts supported colon subsites, procedure-first headers and a single wrapped line. Source offsets stay unchanged. |
| D09–D16 | [Nodal composition](../src/clinical_evidence/extraction/pathology_context.py) consumes the generic disease mention once and lets the assertion engine distinguish absence, uncertainty and inadequate tissue. |
| D17–D24 | [Ownership tests](../tests/test_development.py) distinguish origin from specimen, stop inheritance at damaged markers, and require evidence for each parent. |

For example, “Colon resection: No lymph node metastasis.” has an unmarked
bowel parent and one absent nodal finding. “No lymph node metastasis.”
alone supplies the same finding and assertion but no parent. The second
passage needs review. Inferring a parent from a disease site, a margin
mention or the reviewer’s answer would conceal the remaining DEV failure.
Unrecognized wording, coordination and damaged markers remain risks.

Run the new checks from the checkout root. Omit TEST_NER_DIR for rules only.

```sh
(cd fixtures/development/v1 && shasum -a 256 -c SHA256SUMS)
HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false TEST_NER_DIR=.local/ner \
  .venv/bin/python -m pytest -q tests/test_development.py tests/test_alignment.py tests/test_ocr.py
```

## Pre-holdout safety checks

We froze [28 more invented cases](../fixtures/readiness/v1/cases.json) after
finding errors in the development extractor. The original rules passed 2/28.
After the repairs, rules and hybrid each passed 28/28. These are visible
regression checks, separate from the 76 synthetic challenges and the real
reports. The [test suite](../tests/test_development.py) also renders six of
these cases as PDFs and checks the final tuples after OCR for both variants.

| Cases | Failure to prevent | Required behavior |
|---|---|---|
| SFT01–10 | Assigning a later biopsy to the previous bowel part | End ownership at a new marker even when its tissue is unsupported. Preserve source offsets. The worksheet example yields the same four facts inline and across lines. |
| SFT11–21 | Turning a node count into a primary tumor assertion | Interpret the count together with its predicate. Keep the parent bowel specimen. Withhold invalid counts and consume the supporting cancer mention even on review. |
| SFT22–28 | Letting a local negative or hedge change the primary diagnosis | Bind the status to its margin or node heading, including across a wrapped line. Stop at a new part. |

For example, “A. Colon resection: adenocarcinoma. No carcinoma in 12 lymph
nodes.” yields a present carcinoma and absent nodal spread in A. Treating
both mentions as primary tumors would create a false contradiction.

The DEV predictions, trace and scores stayed byte-identical to the preceding
run. The two missing parent links remain unresolved. Both variants share
these rules, so agreement cannot independently validate ownership. Unfamiliar
syntax, lost markers and cross-page ownership remain limitations. Stop
development here and keep the primary run separate.

```sh
(cd fixtures/readiness/v1 && shasum -a 256 -c SHA256SUMS)
HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false TEST_NER_DIR=.local/ner TEST_OCR=1 \
  .venv/bin/python -m pytest -q tests/test_development.py
```

## Held-out primary evaluation (H1–H3)

After locking the frozen reference, pinned PDFs, package source, NER checkpoint
and offline OCR binaries (`evaluation_demo lock`, no OCR), we ran the one-shot
primary evaluation (`evaluation_demo holdout --confirm-primary`). Both variants
returned zero linked predictions, zero false positives and zero discrepancy
flags. Every report triggered at least one review. The scorer assigns each
miss the context of its report, so the review column cannot tell us which
missed facts were individually detected or referred.

| Held-out split | Scorable gold | TP | FP | FN | Precision | Recall | F1 | Failed pages | Miss context | Reviews |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| H1 (3 regions) | 4 | 0 | 0 | 4 | `null` | 0.0 | 0.0 | 0 | 4 review | 5 `ambiguous_link`, 3 `ambiguous_part`, 1 `uncertain_context` |
| H2 (1 region) | 3 | 0 | 0 | 3 | `null` | 0.0 | 0.0 | 0 | 3 review | 2 `ambiguous_part` |
| H3 (2 regions) | 3 | 0 | 0 | 3 | `null` | 0.0 | 0.0 | 0 | 3 review | 20 `ambiguous_link`, 5 `ambiguous_part`, 3 `uncertain_context` |
| **Pooled (H1–H3)** | **10** | **0** | **0** | **10** | **`null`** | **0.0** | **0.0** | **0** | **10 review** | **25 `ambiguous_link`, 10 `ambiguous_part`, 4 `uncertain_context`** |

All counts above are identical for `rules` and `hybrid` (`paired`: `both=0`,
`rules_only=0`, `hybrid_only=0`, `neither=10`, `fp_both=0`, `fp_rules_only=0`,
`fp_hybrid_only=0`). No reports were excluded (`excluded_reports: {}`), no
`reviewer_unclear` keys were excluded (`excluded_keys: 0`), `exact_reports` is
0/3 and `reviewed_reports` is 3/3. The local NER checkpoint corroborated 39
existing dictionary or scalar mentions across H1 and H3 (14 in H1, 0 in H2, 25
in H3) without changing any mention boundary, assertion, specimen link or
review.

| Post-hoc diagnostic on H1–H3 (per variant) | H1 | H2 | H3 | Pooled |
|---|---:|---:|---:|---:|
| Exact finding and assertion pairs before ownership | 2/4 | 1/3 | 1/3 | 4/10 |
| Supported parent specimens recognized | 0 | 0 | 0 | 0 |
| Exact linked facts | 0/4 | 0/3 | 0/3 | 0/10 |

**Post-scoring error attribution.** All six regions rendered without page
failure with Poppler `stream_length` warnings (`ocr_warning: false`). Private
comparison of the diagnosis pages against the original pixels confirmed zero
clinical OCR errors caused any of the 10 misses. Causes overlap across misses
and remain stored privately alongside the preserved primary run:

* **Specimen linkage (10/10 misses; sole extractor blocker on 4/10).** Real
  specimen headers used coordinated multi-subsite headings, procedure words
  outside `biopsy|resection`, attached-organ modifiers and a non-colorectal
  site. Zero `SPECIMEN` mentions were recognized across all six regions, so
  pre-link findings lacked an accepted owner. The pipeline recorded
  `ambiguous_part` reviews and emitted no linked diagnoses.
* **Assertion (2/10 misses).** Spelled-out lymph-node counts above twenty fell
  outside the 0–20 parser and triggered the quantified-prefix review gate
  (`uncertain_context`).
* **Unsupported language (3/10 misses).** Margin and nodal wording using
  unlisted cancer synonyms, intervening procedure phrases or a benign
  non-colorectal diagnosis without explicit carcinoma negation produced no
  target.
* **Ambiguous reference and region scope (4/10 tuples; 25 measurement reviews).**
  Visual review against the protocol found four frozen reference entries that
  diverged from the source image or coding rules (including one inverted nodal
  polarity and specimen assignment, one unmarked part on a lettered specimen,
  one implicit benign negation and one resection margin coded as a standalone
  margin specimen) and non-diagnosis sections included in two reports' regions
  that drove the 25 `ambiguous_link` reviews on gross or synoptic measurements.

The original frozen reference, private run lock and primary `0/10` scores are
preserved unchanged without re-running the held-out split. These three
single-reviewer reports expose missed extraction under header and grammar
drift. They cannot establish population accuracy, whole-report extraction
performance, de-identification safety or registry accuracy. For cold/warm
benchmarks against the 6 GiB memory target, synthetic template-drift triggers
and capacity and review cost modeling, see [operations](operations.md).

## Post-holdout reserve repairs (post-lock)

Using the optional Day 4 reserve, we targeted the two generalized extractor
failure classes documented above—surgical specimen-header coverage and
spelled-out nodal counts above twenty—strictly separately from the locked
primary H1–H3 run. The private lock and `primary/` scores were never modified
or re-run; validation used only newly invented synthetic regressions and a
post-lock DEV check.

We froze [24 invented synthetic cases](../fixtures/repairs/v1/cases.json)
(`RPR01–RPR24`) before changing any extractor code. On the pre-repair
`specimen-v2` rules, only **7/24** passed; the failing baseline also exposed
two silent misclassification bugs (`RPR03` mapped `"Hepatic flexure, right
hemicolectomy"` to `liver` via `"Hepatic"`, and `RPR21` accepted the
organ-procedure mismatch `"Liver, right hemicolectomy"` as `liver`). After the
repairs, both `rules` and `hybrid` pass **24/24** (plus 6 rendered PDF cases
through OCR), while all 76 synthetic evaluation cases, 24 development cases and
28 readiness cases remain green and DEV remains safely abstaining (`0/2`,
`0` false positives, `2` `ambiguous_part` reviews).

| Cases | What changed | Safety boundary preserved |
|---|---|---|
| RPR01–RPR08 | [Header recognition (`specimen-v3`)](../src/clinical_evidence/extraction/rules.py), [lexicon](../src/clinical_evidence/extraction/lexicon.py) and [NER normalization](../src/clinical_evidence/extraction/normalization.py) support colorectal subsites (`cecum`, `hepatic flexure`, `splenic flexure`, `rectosigmoid junction`), same-organ bowel coordination with benign surgical attachments (`terminal ileum`, `appendix`, `omentum`) and unambiguous colorectal/hepatic procedures (`hemicolectomy`, `low anterior resection`, `sigmoidectomy`, `partial hepatectomy`, `right hepatic lobectomy`, `wedge resection`). | `"hepatic flexure"` never emits a `liver` mention in `rules` or `hybrid`. |
| RPR09–RPR16 | [Nodal and margin composition](../src/clinical_evidence/extraction/pathology_context.py) parses spelled-out counts `21–99` (hyphenated or space-separated), anatomical regional node modifiers (`pericolic`, `mesenteric`, `ileocolic`), single-count negative/positive node statements (`total >= 1`) and `tumor`/`malignancy` within pathology margin and nodal predicates only. | Generic note/radiology lexicons stay unchanged; `0` totals still route to review. |
| RPR17–RPR24 | [Adversarial boundaries](../tests/test_repairs.py) verify cross-organ coordination (`cecum and liver`), standalone attachment tissue (`terminal ileum and appendix`), unsupported organs (`gallbladder`), unqualified `lobectomy`, organ-procedure mismatches (`Liver, right hemicolectomy`), disjunction (`or`), approximate quantifiers (`over twenty-two`, `approximately thirty`) and invalid ratios (`24 of 21`). | All eight cases route to `ambiguous_part` or `uncertain_context` with zero false definite calls. |

Because `RPR01` and `RPR09` promoted two patterns that previously served as
template-drift cases in `fixtures/drift/v1`, `v1` is preserved unchanged and
[drift v2](../fixtures/drift/v2/protocol.md) tests out-of-contract drift beyond
`specimen-v3`.

```sh
(cd fixtures/repairs/v1 && shasum -a 256 -c SHA256SUMS)
HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false TEST_NER_DIR=.local/ner TEST_OCR=1 \
  .venv/bin/python -m pytest -q tests/test_repairs.py tests/test_drift.py
```

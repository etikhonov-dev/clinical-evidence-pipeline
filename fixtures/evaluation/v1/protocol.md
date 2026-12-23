# Evaluation v1 · lock before implementation

Five visible synthetic suites have independent denominators. Apply their pinned
protocols unchanged. Never average across suites, variants or splits. TCIA and
the workbook remain feasibility checks. The invented evaluator examples test
the scoring machinery itself and contribute no clinical observations.

## Linked facts

Join predictions by case ID after extraction. Reject duplicate or foreign IDs.
For S, pass only source kind, text and optional structured input. Save all
predictions before parsing answers. Compare unordered sets of complete typed
JSON objects, ignoring object key order. Duplicates fail the case but earn no
extra TP. Compare the entire decision separately. A pass requires both checks.
Missing output fails both checks and misses every reference fact. Report
decision errors, duplicate cases, review reasons, unexpected reviews on the ten
answerable cases, exact safe reviews on the two required cases and unsafe
resolutions (any fact or non-review decision on a review case). A wrong reason
fails even with no facts. S11 is an injected transcript, with no OCR credit.

For either task, within one source, TP is intersection, FP prediction minus
reference, FN reference minus prediction. A substitution costs both. Sum counts
before dividing. Precision = TP/(TP+FP), recall = TP/(TP+FN), F1 =
2TP/(2TP+FP+FN). Zero denominator yields JSON null. No rounding for scoring.
Report exact source counts and paired reference hits (both, rules only, hybrid
only, neither) and shared and unique false positives. No threshold or inference
about a population. Synthetic S has 13 reference facts.

## Pathology

Follow docs/annotation.md. DEV alone for development. H1–H3 once after a
second lock over reference digest, inputs, code, model, tools and environment.
Each worker gets only PDF bytes and page rectangles. Use one grayscale English
OCR pass per marked page for both variants. No retry, cross-page inheritance,
fallback model or LLM. Keep page-level traces private. Use identical assertion,
relation and normalization logic. No holdout tuning. Preserve the first primary
run, including failures. Describe any later analysis separately.

Require current patient evidence and FOUND_IN_SPECIMEN. Use its parent site and
printed part, including explicit unmarked. Map adenocarcinoma to carcinoma.
Exclude generic lesion and metastasis. Preserve nodal_spread and
margin_involvement under the parent. Insufficient precedes possible (uncertain),
then definite positive (present) or negative (absent). Review unresolved
assertions or ownership. Collapse repeated identical tuples within report.
Across grouped margins or nodes, any involved wins, then uncertain, then
insufficient, then all absent. Conflicting carcinoma assertions abstain.
Do not invent a result for an unexamined group.

Exclude no_section and unreadable with counts. Include no_target. Remove
reviewer_unclear keys from both sides before comparison and count excluded keys
and distinct predictions. Keep uncertain and insufficient scorable. Report
reviews by reason and affected report, failed pages, and missed facts by report
context (engine failure first, then explicit review, then silent). These are
context counts, not causal attribution. Keep readable gold in denominators even
on failure. Exact report means identical scorable sets with no failed pages.
After scoring, inspect errors privately. Attribute only supported causes to OCR,
layout, recognition, assertion, specimen linkage, normalization, unsupported
language or ambiguous reference. Otherwise leave unattributed. Flag false
definite calls, lost uncertainty, insufficient called absent and wrong specimen.
Only reviewed aggregates may leave the restricted boundary.

## Downstream diagnostics

P checks nine texts and three scans. Show interval matches, coverage and
derivative decisions separately. I checks fourteen geometry, measurement and
privacy cases (absolute volume tolerance 1e-12 mL). R checks all eighteen exact
scorecards and seeded permutations. Additionally compare every unordered pair
within each grouping.json case. Each inner list is one event, aliases refer to
source revision and optional printed part. Include superseded links for
identity, never for support. Missing or nonunique assignment is a separate
error, never a correct pair. Count distinct pairs joined as false merges and
same pairs separated as false splits. Report eligibility FP/FN and any leaked
conflict, excess supports on copies/replays or stale positive after correction.
PUB requires nine exact successful readbacks and eleven rejected or interrupted
writes with the prior release intact. Any failed control fails its suite.

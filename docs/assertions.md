# How far does “no” reach?

The same [assertion engine](../src/clinical_evidence/extraction/assertion.py) accepts either the [rules result](rules.md) or the [hybrid result](ner.md) via `hybrid.recognition`. It interprets a mention in one source revision. It cannot establish a specimen link, resolve competing revisions, make a diagnosis or authorize an export.

## Start with the failures

| Invented passage | Expected behavior | Reason |
|---|---|---|
| No carcinoma or metastasis. | Both negative | Coordinated list |
| No carcinoma and metastasis is present. | First negative, second positive | New predicate |
| No significant change in metastasis. | Review | The negation concerns change |
| Cannot exclude carcinoma. | Positive polarity, possible certainty | The full phrase takes precedence |
| Family history followed by a new assessment | Clear the family default | Section boundary |
| A. Liver biopsy negative for carcinoma. Then part B on a new line with carcinoma present | Keep the findings independent | New part stops the previous local scope |
| Invasive adenocarcinoma. Margins free of carcinoma. | Tumor present, margin involvement absent | Different clinical targets |
| Insufficient tissue to assess for carcinoma. | Unknown polarity and certainty, insufficient material | The report cannot establish disease status |
| Oxaliplatin planned for next week. | Future plan, zero administrations | A definite plan supplies no proof of delivery |

Read the [minimal pairs](../tests/test_assertion.py) before changing any rules. Run `.venv/bin/python -m pytest -q tests/test_assertion.py` from the checkout root. The optional checkpoint test uses TEST_NER_DIR from the [offline model setup](ner.md). All passages in this test file are invented.

## Follow one decision

1. **Partition the original text.** A header persists across clauses until the next recognized header. A pathology marker resets specimen context even when its tissue is unrecognized. An ordinary wrapped line can continue a phrase. A sentence end, blank line, contrast or supported change of predicate stops the local cue. Decimal points and selected abbreviations stay intact. The section, part and clause spans use the original Python character offsets.
2. **Choose the target.** A [specific pathology expression](../src/clinical_evidence/extraction/pathology_context.py) can supply a new condition with an ID such as `ctx1`. Its decision records supporting mention IDs. Original mentions stay addressable. A supporting carcinoma mention in a margin statement cannot also yield a generic tumor claim. An invalid node count goes to review. A sentence saying only that nodes were examined supplies no involvement result.
3. **Apply the [cue vocabulary](../src/clinical_evidence/extraction/context_rules.py).** Match the longest eligible phrase at each token start separately for each target type. A condition-only phrase like “no further” leaves “no” available to negate a drug plan. Restrict each cue to its supported direction. Local evidence overrides section defaults on the same axis. Incompatible values on one axis send that focus to review. Negated delivery cannot produce an administered intent. Affirmative delivery also requires a supported full clause and patient context.
4. **Inspect the result.** Decisions are in source order. Each records its focus and applied cues. The restricted trace also retains matching cues that were overridden or led to review. Recognition reviews survive. Downstream linking must use decisions and reviews together. A scope's part span is a possible block location, never proof that the finding belongs to it. “One of the two specimens” still needs ambiguous-part handling at linkage.

The policy is inspired by [ConText](https://pmc.ncbi.nlm.nih.gov/articles/PMC2757457/). It uses the project tokenizer and adds oncology targets and separate evidence adequacy and medication intent. Both recognition paths share this policy to keep the recognition comparison interpretable.

## Interpret the harder cases

The [context regressions](../tests/test_context_regressions.py) use invented variants outside the frozen set. A trailing “negative” or “suspected” can modify the preceding diagnosis across a comma. A time word after a size starts a new comparison only when there is another size ahead in the same phrase. A question mark sends the affected claims to review.

Counted node expressions own their supporting cancer mention. Zero positive nodes out of a valid total means negative involvement. A zero denominator, an impossible count, an unparsed quantifier or a partial count of negative nodes cannot settle overall involvement. These go to review. The parser supports digits up to three places and English number words through twenty. A margin or node status can precede its target. “Adenocarcinoma with negative margins” yields two separate assertions.

## Reproduce the worked note and time the assertion stage

Run after the [local setup](../README.md#run-it). The code below prints only invented evidence. Keep real inputs, locations, decisions and traces restricted.

```sh
.venv/bin/python - <<'PY'
from statistics import median, quantiles
from time import perf_counter_ns

from clinical_evidence.extraction.assertion import detect_assertions
from clinical_evidence.extraction.clinical import Source
from clinical_evidence.extraction.rules import recognize, tokenize

note = ("The patient has a suspected 18 mm liver metastasis, previously measuring 12 mm. "
        "Oxaliplatin is planned for next week.")
for copies in (1, 13):
    text = " ".join([note] * copies)
    doc = Source(document_id="syn-note", revision=1, origin="synthetic", kind="note",
                 text_length=len(text), extractor_version="rules-v1")
    recognized = recognize(text, doc)
    samples = []
    for i in range(210):
        start = perf_counter_ns()
        result = detect_assertions(text, doc, recognized)
        elapsed = (perf_counter_ns() - start) / 1e6
        assert len(result.decisions) == 4 * copies and not result.reviews
        if i >= 10:
            samples.append(elapsed)
    print(len(tokenize(text)), "tokens", round(median(samples), 3), "ms p50",
          round(quantiles(samples, n=100, method="inclusive")[94], 3), "ms p95")
    if copies == 1:
        for d in result.decisions:
            a = d.assertion
            print(d.focus, a.polarity, a.certainty, a.temporality, a.intent,
                  [(c.rule_id, c.span.start, c.span.end) for c in d.applied_cues])
PY
```

| Focus | Meaning | Key cue |
|---|---|---|
| m1 | Current reported 18 mm | The diagnostic hedge targets conditions only |
| m3 | Possible current metastasis | suspected [18, 27) |
| m5 | Historical reported 12 mm | previously [52, 62) |
| m6 | Planned future oxaliplatin | planned [95, 102) and next week [107, 116) |

On the development M2 laptop with 16 GiB, one warm run gave the following milliseconds. The script reuses recognition, runs 10 warmups and measures 200 calls per length. Counts use the rules tokenizer including punctuation, independent of the transformer's subword count. These figures exclude NER, OCR, relation extraction and storage.

| Rules tokens | p50 ms | p95 ms |
|---:|---:|---:|
| 22 | 0.065 | 0.082 |
| 286 | 0.921 | 1.041 |

## Limits

This is a narrow English rule set for selected passages. It handles conditions, quantities, tests and the supported drug. Procedures, anatomy, time and specimens remain available for linking. The caller must bind the exact text to its source and recognition. Length, span and order checks cannot detect a same-length substitution. Use pathology source kind for selected diagnosis sections, with OCR mode enabled during recognition when appropriate.

Unqualified conditions default to positive, definite, current and patient. A missing cue, damaged negation or unsupported header can therefore cause a false affirmative. Family context alone supplies no date. A bare drug has unknown intent and time. The delivery grammar can miss valid administrations with unfamiliar routes or doses. Clause handling is heuristic, including a short lookahead for a new predicate. Long lists, embedded clauses and OCR errors remain risks. The traces support error analysis and are unsuitable for public logging. The timing passage and unit tests establish neither clinical accuracy nor throughput at hospital scale.

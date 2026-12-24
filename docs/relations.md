# Which finding owns this measurement?

> The patient has a suspected 18 mm liver metastasis, previously measuring 12 mm. Oxaliplatin is planned for next week.

The [hand-built example](clinical.md) defines the target. The [linker](../src/clinical_evidence/extraction/relations.py) now constructs the same five edges from the [four assertion decisions](assertions.md). Mention IDs are local to this run. The two measurements have independent assertions. The diagnosis remains possible and the infusion remains a plan.

| Source | Relation | Target | Evidence |
|---|---|---|---|
| m3 metastasis | LOCATED_IN | m2 liver | Adjacent anatomical modifier |
| m3 metastasis | HAS_MEASUREMENT | m1 18 mm | Size preceding the site and finding |
| m3 metastasis | HAS_MEASUREMENT | m5 12 mm | Explicit comparison continuing the first clause |
| m5 12 mm | OCCURRED_AT | m4 previously | Applied historical cue |
| m6 oxaliplatin | OCCURRED_AT | m7 next week | Applied future cue |

## Follow the decisions

1. **Start with the exact source revision.** Pass the same text and AssertionResult to link. For hybrid recognition, pass hybrid.recognition to detect_assertions. Both paths use one linker. The caller must enforce source identity because a length check cannot detect same-length text substitutions. Supply only the selected diagnosis section for pathology.
2. **Propose local links.** The [patterns](../src/clinical_evidence/extraction/relation_patterns.py) read mentions in source order, including derived margin and node findings. They inspect individual assertion scopes, nearby phrases, specimen blocks and laboratory rows. A method key and original character spans explain each proposal. No distance-only fallback or probability threshold is used.
3. **Resolve competing evidence.** Exclude pending mentions, incompatible owners and explicit blockers. Sort and deduplicate proposals, then group by source and role. Distinct targets competing for one role are withheld. Multiple sizes are allowed. A shared measurement with two eligible owners goes to review. Supporting the same edge twice cannot create two facts.
4. **Check required links in order.** A pathology condition needs a unique parent first. Then each measurement needs exactly one surviving owner with the same experiencer and a compatible unit. Remove links touching withheld mentions. Preserve independent assertions and prior reviews. The [typed validator](../src/clinical_evidence/extraction/clinical.py) checks the final graph.
5. **Inspect the right result.** LinkResult.extraction holds the validated mentions, facts and reviews. LinkResult.trace records each distinct proposal and its disposition. A missing pattern may produce a review without any proposed edge. An optional relationship can be withheld while the focus survives. Keep both objects restricted. These are source claims, before terminology mapping, reconciliation or publication.

The [specimen and comparison tests](../tests/test_context_regressions.py) cover later retractions within a printed part, including those separated by another sentence. A grade range does not select a specimen. A compatible local and specimen location resolve to the more specific site, retaining a documented liver segment. Incompatible sites remain competing candidates. A trailing anatomical qualifier after a comparison size prevents automatic inheritance of the previous lesion.

## Failure cases worth trying

| Invented evidence | Outcome |
|---|---|
| A and B have separate liver biopsies with opposite results | Each finding links to its own printed part. A margin or node result under a resection keeps the parent specimen. |
| A and B followed by “Carcinoma in one of the two specimens” | Preserve the mention, return ambiguous_part, withhold the finding. Never infer the other part is negative. |
| A. Liver biopsy with metastatic adenocarcinoma of colorectal origin | Link the specimen, liver location and explicit colorectal origin separately. |
| “Adenocarcinoma possibly of colorectal origin” in a liver biopsy | Withhold the unsupported origin edge. Keep the underlying assertion and specimen. |
| “A lesion and a metastasis measuring 12 mm” | Review the size as ambiguous_link. A clause split cannot establish sole ownership. |
| “CEA 98 ng/mL” in OCR | Link the transcribed 98 to CEA. A separate comparison with structured 9.8 must withhold the conflicting result before release. |

A size can continue into the immediately adjacent comparison clause only after a supported direct size in the same section and part, across a narrow separator, with a current/historical time change. This does not establish longitudinal lesion identity. An unsupported or repeated specimen marker, a competing part reference or recognized multipart ambiguity can prevent attachment. The rules handle selected English expressions only. Unrecognized headers, OCR damage, alternative qualifiers and complex coordination can still cause wrong links. The assertion engine can also attach uncertainty to the whole condition. The graph has no separate certainty field for origin. Only a narrow explicit origin construction on a definite positive assertion is accepted. Relative time edges require applied cues. Calendar dates without a supported role remain mentions.

## Reproduce the worked graph and timing

From the checkout root after [setup](../README.md#run-it), run the [minimal pairs](../tests/test_relations.py) with `.venv/bin/python -m pytest -q tests/test_relations.py`. The real offline hybrid parity test requires TEST_NER_DIR as described in the [model setup](ner.md). The example below uses only invented text.

```sh
.venv/bin/python - <<'PY'
from statistics import median, quantiles
from time import perf_counter_ns

from clinical_evidence.extraction.assertion import detect_assertions
from clinical_evidence.extraction.clinical import Source
from clinical_evidence.extraction.relations import link
from clinical_evidence.extraction.rules import recognize, tokenize

note = ("The patient has a suspected 18 mm liver metastasis, previously measuring 12 mm. "
        "Oxaliplatin is planned for next week.")
for copies in (1, 13):
    text = " ".join([note] * copies)
    doc = Source(document_id="syn-note", revision=1, origin="synthetic", kind="note",
                 text_length=len(text), extractor_version="rules-v1")
    ctx = detect_assertions(text, doc, recognize(text, doc))
    samples = []
    for i in range(210):
        start = perf_counter_ns()
        result = link(text, ctx)
        elapsed = (perf_counter_ns() - start) / 1e6
        graph = result.extraction
        assert len(graph.facts) == 4 * copies and not graph.reviews
        assert sum(len(f.relations) for f in graph.facts) == 5 * copies
        if i >= 10:
            samples.append(elapsed)
    print(len(tokenize(text)), "tokens", len(result.trace), "candidates",
          round(median(samples), 3), "ms p50",
          round(quantiles(samples, n=100, method="inclusive")[94], 3), "ms p95")
    if copies == 1:
        for d in result.trace:
            c = d.candidate
            print(c.focus, c.relation.kind, c.relation.target, c.relation.method, d.reason)
PY
```

On the development M2 with 16 GiB, the first warm run gave the following timings. Each length used 10 warmups and 200 calls. Counts use the rules tokenizer. The longer input repeats the passage 13 times.

| Tokens | Distinct proposals | Median ms | p95 ms |
|---:|---:|---:|---:|
| 22 | 5 | 0.095 | 0.120 |
| 286 | 65 | 1.189 | 1.351 |

Timing includes proposal generation, resolution, trace construction and graph validation. It excludes recognition, assertion detection, OCR, storage and scoring. Repeated synthetic text does not measure clinical accuracy or hospital throughput. The [frozen protocol](../fixtures/challenges/v1/protocol.md) evaluates linked facts and decisions separately.

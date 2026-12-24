# Rules-based clinical mentions

Run this offline from the project root after the standard setup. The passage is synthetic. The recognizer does not load labels, case IDs, model weights or a terminology service.

```sh
.venv/bin/python - <<'PY'
from clinical_evidence.extraction.clinical import Source
from clinical_evidence.extraction.rules import recognize

text = ("The patient has a suspected 18 mm liver metastasis, previously measuring 12 mm. "
        "Oxaliplatin is planned for next week.")
source = Source(document_id="syn-note", revision=1, origin="synthetic", kind="note",
                text_length=len(text), extractor_version="rules-v1")
result = recognize(text, source)
for m in result.mentions:
    print(m.id, m.span.start, m.span.end, m.entity, m.detectors)
print("Reviews", result.reviews)
print("Suppressed", result.suppressed)
PY
.venv/bin/python -m pytest -q tests/test_rules.py
```

Expect seven mentions in source order. The first is a measurement at characters [28, 33). The second measurement occupies [73, 78). The first has no explicit time cue attached yet. The [hand-built graph](clinical.md) shows the decisions still required to link the previous size to the finding and distinguish a plan from an administration. This example tests behavior on familiar wording. It provides no estimate of real-world accuracy.

## Follow one candidate through the code

1. [Tokenize the source](../src/clinical_evidence/extraction/rules.py) by word and punctuation boundaries. Each token keeps its original Python character offsets and a case-folded lookup key. Collapsing whitespace in the source would shift later offsets. The source adapter must bind the exact revision and its coordinate system. Checking length alone cannot establish identity.
2. [Look up phrases](../src/clinical_evidence/extraction/lexicon.py) starting at each token. Horizontal gaps can vary. A period or newline interrupts a phrase. Aliases such as “hepatic” and “liver” share one typed anatomy. “CA” and “mets” have no unconditional expansion. The dictionary supplies local labels only. The alias test detects collisions.
3. Run specialized detectors on the same text. Scalar values use Decimal and support mm, cm and ng/mL. Recognize standalone years, valid ISO calendar dates and explicit liver segments I–VIII. In a selected diagnosis section, use pathology mode to recognize supported line-initial parts and tissue names. A recognized unnumbered biopsy or resection header can be unmarked. Do not assign letters by order.
4. Send every detector's Candidate through resolve. Each carries a Span, typed Entity and versioned detector key. The [optional pretrained adapter](ner.md) supplies additional candidates through the extra argument. Each candidate must already use the same source coordinates and normalized vocabulary. Raw model tokens belong in a separate restricted trace.
5. Inspect all three fields of Recognition. Mentions include pending alternatives. Pass both mentions and reviews into the [typed graph](../src/clinical_evidence/extraction/clinical.py) so pending mentions cannot participate in facts. Suppressed candidates stay in the restricted trace. IDs are local to one extraction and can change when detectors change.

## Why preserve overlapping candidates?

| Evidence | Decision |
|---|---|
| Two detectors agree on the span and entity | One mention with distinct sorted detector versions and any supplied OCR boxes |
| Two occurrences of “liver” | Separate mentions with different coordinates |
| “meta” inside “metastasis” | Suppress the partial token |
| “segment VI liver” and nested “liver” | Keep the segment and record the less specific candidate |
| “A. Sigmoid colon” | Retain both the bowel specimen and the specific anatomy |
| Two incompatible sites for the same span | Keep both pending with uncertain_context |
| “CEA 9.8” without a supported unit | Keep the number pending with unknown_unit |

## Limits and failure modes

For OCR, use kind="ocr" or pass ocr=True alongside kind="pathology" for text from a manually selected diagnosis region. Join a hyphen across one line break only if the result is an exact dictionary word. Keep the entire original span. No fuzzy numeric repairs are permitted. An observed 98 stays 98. Comparison with a structured 9.8 belongs to reconciliation. OCR and page-to-word alignment are upstream work. The recognizer preserves boxes supplied on candidates but cannot reconstruct them from plain text.

The [numeric regression cases](../tests/test_input_regressions.py) distinguish a preceding scan date or list marker from a damaged decimal. Approximation symbols, exponent units and repeated-unit ranges are outside the scalar contract. Unsupported forms can yield no mention. Examples include ranges, compound dimensions, illegible part labels and units outside the supported set. Absence of a mention gives no negative evidence. This small English dictionary has no broad abbreviation or context disambiguation. A time word, a year or a drug mention alone cannot determine clinical intent. Keep source text, tokens, proposals, reviews and all clinical results restricted. The recognizer performs no de-identification.

# Synthetic clinical challenges · v1

What can an extractor safely conclude from a short source? These 12 invented examples are independent regression tests. Each starts with empty patient state. They share no records with each other, the release timeline or the real reports. The examples and answers are visible to developers. Report them separately from blinded pathology evaluation.

## Run order

1. Verify the three files against [SHA256SUMS](SHA256SUMS) before each comparison. The hashes cover the exact file bytes, including newlines.
2. Run rules alone and pretrained NER plus the same rules on identical [inputs](inputs.json). The harness keeps the ID for joining results. Give the extractor the source kind and text only. S11 also supplies a structured record to the comparison step. Never branch on row order or ID.
3. Save predictions for all 12 IDs before loading [answers](answers.json) for scoring. Preserve trace spans, raw candidates and warnings separately from scored fields. No answer lookup, expected count or target decision may guide extraction.

## What counts

Each answer has two independent checks. The `facts` array contains normalized, linked assertions supported by the source, including explicit negatives and insufficient evidence. The `decision` object records the consequence for this task alone. Neither creates a registry entry or authorizes publication.

| Cases | What the answer preserves | What would go wrong |
|---|---|---|
| S01–S02 | Suspicion is positive in polarity with possible certainty. Explicit negation is negative with definite wording. | Turning either into a confirmed current diagnosis. |
| S03–S04 | The same disease in the patient's past and in a relative's past. | Assigning either mention as active disease in the patient. |
| S05 | Two liver specimens, each with its own assertion. | Allowing B's negation to erase A or giving both the same result. |
| S06 | The parent specimen is bowel for both the tumor and the margin statement. | Treating clear margins as absence of carcinoma in the resection. |
| S07 | The specimen was insufficient to assess carcinoma. | Calling it negative. An empty positive-part list alone earns no fact credit. |
| S08–S09 | Treatment intent and time in two oncology notes. | Counting a plan as an administration or missing the documented administration. |
| S10 | Prior and current sizes refer to the same segment VI lesion. | Swapping time points or treating the measurements as separate lesions. |
| S11 | The accession, test and unit agree. OCR reads 98 while the structured result reads 9.8. | Accepting a merged value, silently repairing the decimal or discarding the conflict. |
| S12 | The report says one specimen is involved, without identifying which one. | Guessing A or B, reporting both, or inferring the other is negative. |

Pathology facts use the printed part, parent specimen, finding and assertion. Carcinoma includes adenocarcinoma. Positive parts refer only to carcinoma in the specimen. A negative margin describes a different finding. Positive polarity means the mention is not negated. Certainty and time remain separate. A false active-diagnosis decision means this source alone cannot establish one.

S11 and S12 require **zero resolved facts and the specified review reason**. The system may retain the two readings or the unlinked tumor mention as unresolved evidence. S11 injects a synthetic OCR transcript to make a decimal error reproducible. It tests conflict handling. A separate scan experiment must establish actual OCR performance.

## Score before inspecting failures

* Compare the normalized fact objects within each ID as unordered sets. Match every field and JSON type exactly, ignoring object key order. Count a wrong link, time or assertion as one false positive and one miss. Count extra facts even on review cases. Flag duplicate output facts and fail that case.
* Compare the complete decision separately. A case passes only with exactly the expected facts, no duplicates and the correct decision. Missing output fails the case and misses all expected facts. Missing output never counts as a review. Reject extra or duplicate case IDs.
* Report exact case passes out of 12, decision errors by ID, review reasons and unexpected abstentions. Report pooled fact precision as TP / (TP + FP) and recall as TP / 13. Leave a zero denominator undefined. Report each variant separately. These checks measure linked facts and decisions. They do not measure token boundaries or population accuracy.

## Verify or revise

From the checkout root, run the following offline checks.

```sh
(cd fixtures/challenges/v1 && shasum -a 256 -c SHA256SUMS)
.venv/bin/python -m pytest -q tests/test_challenges.py
```

These checks verify the reference files only. Preserve v1 and its results. For a correction, create a new version, explain the difference and evaluate both variants again. Compare the manifest against the original Git snapshot if the hashes themselves change. A checksum alone cannot detect someone rewriting both the files and the manifest.

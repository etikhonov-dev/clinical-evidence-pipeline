# How one note becomes clinical evidence

> The patient has a suspected 18 mm liver metastasis, previously measuring 12 mm. Oxaliplatin is planned for next week.

The [worked example](../tests/test_clinical.py) is hand-built. It defines what both extractors should be able to express. It provides no evidence of model accuracy. Run these commands from the checkout root to inspect its JSON and exercise the [validators](../src/clinical_evidence/extraction/clinical.py).

```sh
.venv/bin/python -c 'import runpy; print(runpy.run_path("tests/test_clinical.py")["example"]().model_dump_json(indent=2))'
.venv/bin/python -m pytest -q tests/test_clinical.py
```

## Read the graph

Seven mentions support four assertions. Each row starts at a fact's focus. Each arrow points to another mention in the same source revision.

| Focus | What the note says | Outgoing links |
|---|---|---|
| m3 · metastasis | Current, patient, positive polarity, possible certainty. The cue is “suspected”. | LOCATED_IN → m2 liver, HAS_MEASUREMENT → m1 and m5 |
| m1 · 18 mm | Current reported size | None |
| m5 · 12 mm | Historical reported size | OCCURRED_AT → m4 previously |
| m6 · oxaliplatin | Definite plan, future treatment | OCCURRED_AT → m7 next week |

The sizes are explicitly reported even though the interpretation of the finding is uncertain. Only m5 inherits “previously”. The note supplies no prior date, primary origin or evidence of drug administration. Linking two measurements here makes no claim about lesion identity across reports.

## Where each check belongs

1. **Source, Span and OCRBox** locate evidence. Resolve the opaque document ID and revision against the restricted source manifest. Use Python character offsets in the exact input text before normalization. The interval [28, 33) selects `18 mm`. Map normalized text back to that input. OCR spans may carry multiple page rectangles in thousandths from the top left. The validator checks offset bounds against the declared text length and checks rectangle area. Only the source adapter can verify the actual words and pages.
2. **Mention** binds a local ID, span, distinct detector versions and one of eight typed entities. Measurements use nonnegative finite decimals encoded as JSON strings. A missing unit can survive on an unresolved mention. Preserve raw model tokens and competing candidates separately in the restricted trace. The normalized vocabulary deliberately covers a small oncology task.
3. **Assertion** separates polarity, certainty, experiencer and time. Supply all four explicitly, using unknown where necessary. Keep treatment intent and evidence adequacy separate. Inadequate material leaves polarity and certainty unknown. A claim of administration requires definite affirmative evidence in the present or past. A historical plan remains a plan.
4. **ClinicalFact and Relation** attach one assertion to a focus mention and store its outgoing links there. This makes the source of each link unambiguous. Link targets have constrained types. A condition can have multiple measurements. Other roles accept one target each in this version. A pathology condition must identify one parent specimen. Use `unmarked` for a specimen without a printed part. An ambiguous choice between A and B goes to review. Keep primary origin separate from finding location.
5. **Review** retains a mention and a reason when the evidence cannot support a resolved claim. A pending mention cannot anchor a fact or be the target of one. Other independent facts can survive in the same document. No finding, an explicit negative and an unresolved finding have different representations.
6. **ExtractionResult** checks the whole document for duplicate IDs, missing targets and contradictory links. Each resolved measurement needs its own assertion, one owner, the same experiencer and compatible units. In this scope sizes use mm or cm and CEA uses ng/mL. An explicit relative-time link must agree with the assertion. For example, changing m5 to current while retaining the link to “previously” fails validation.

## Limits

A wrong link to another valid specimen can still pass structural validation. Compare linked facts against the [frozen protocol](../fixtures/challenges/v1/protocol.md) to catch extraction errors. The scoring adapter will select the task-specific fields from this richer graph. A count of internal facts has no direct interpretation as a score.

Keep the entire result restricted. Omitting raw text and hiding input values in formatted validation errors reduces accidental disclosure. Opaque keys still require trusted assignment. Never log validation payloads. Terminology mapping, cross-document reconciliation, privacy gates and release eligibility remain separate decisions.

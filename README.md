# Clinical evidence pipeline

**Why did registry eligibility change when the row counts stayed the same?** A pathologist amends one of two liver biopsy findings. This single-patient demo traces the correction through clinical text extraction, evidence reconciliation and publication to OMOP CDM 5.4 in DuckDB and a FHIR R4 collection.

The [fictional registry rule](docs/reconciliation.md) requires signed positive liver pathology establishing colorectal origin. The amendment affects only part A. Insufficient tissue leaves the diagnosis unresolved.

| Question | R1 | R2 |
|---|---|---|
| What supports part A? | Positive, revision 1 | Insufficient tissue, revision 2 |
| What supports part B? | Negative, revision 1 | Negative, revision 1 |
| Does the patient qualify now? | Yes | No. First qualification remains in history |
| What reaches OMOP? | One CEA measurement, one oxaliplatin exposure, zero condition rows | Same |
| What reaches FHIR? | Seven resources including the coded Condition | Seven resources with an amended part A observation |

**Why zero OMOP conditions?** The independent ICD-10-CM code C78.7 remains in FHIR. Its [two OMOP targets](docs/publication.md#3-understand-the-split) are Measurement modifiers. The pipeline queues the mapping for review and preserves the pathology evidence in the audit schema.

**Where extraction failed.** Rules alone and rules plus local NER each recovered 13/13 linked facts on 12 visible synthetic cases. Both recovered **0/10 on three held-out scans** with manually marked regions. Assigning findings to the correct specimen was a bottleneck. [Read the error analysis](docs/evaluation.md#held-out-primary-evaluation-h1h3).

## Run it

From a fresh checkout with Python 3.12 and uv, install the locked dependencies once. The demo then runs offline without models, credentials or research data. Use a fresh output directory for each run.

```sh
uv sync --frozen
uv run --offline --no-sync python -m clinical_evidence.publication_demo --out runs/publication
```

Expect 20 publication checks to pass and `CURRENT` to point to R2. The external HL7 validator is [optional](docs/publication.md#1-run-the-demonstration). Compare the two immutable demo snapshots by joining only evidence that supports the current finding in each release.

```sh
uv run --offline --no-sync python - <<'PY'
import duckdb

for release in ("R1", "R2"):
    path = f"runs/publication/releases/{release}/clinical.duckdb"
    with duckdb.connect(path, read_only=True) as db:
        print(release, db.sql("""
            select part, state, revision, eligible, first_qualified, refuted
            from audit.clinical_event
            join audit.event_evidence using (event_id)
            join audit.evidence using (evidence_id)
            cross join audit.registry_decision
            where kind = 'pathology' and role = 'supports'
            order by part
        """).fetchall())
PY
```

The single-patient demo has one registry decision per release. Both retain January 22, 2025 as the first qualifying day (January 15 on the source clock plus seven days). In R2, both `eligible` and `refuted` are false. [Check the FHIR references and superseded evidence](docs/publication.md#2-inspect-a-pinned-release) or [test failed publication and rollback](docs/publication.md#5-exercise-the-failure-paths).

## What runs in the release

The [journey inputs](fixtures/reconciliation/v1/inputs.json) are synthetic. The demo runs the text rules directly. It starts with prepared OCR text and segmentation volumes for the imaging inputs. PDF rendering, DICOM processing, privacy checks and model comparisons run separately.

```mermaid
flowchart TD
    T["Notes and pathology revisions"] --> N["Mentions, assertions and links"]
    S["Lab, medication record and code"] --> E["Evidence with source and revision"]
    M["OCR text and SEG volumes"] --> E
    N --> E
    E --> R["Reconcile events at the cutoff"]
    R --> P["Registry decision and mapping review"]
    P --> D["OMOP tables and audit schema"]
    P --> F["FHIR R4 collection"]
    D --> V["Read back and validate both outputs"]
    F --> V
    V -->|Pass| A["Switch CURRENT"]
    V -->|Fail| B["Keep previous release"]
```

- **Trace the amendment.** The [text adapter](src/clinical_evidence/journey_text.py) requires a complete interpretation for each submitted part. [Reconciliation](docs/reconciliation.md) keeps part B from revision 1. A copied note and a stale replay cannot reinstate the original part A.
- **Trace one value.** The [lab walkthrough](docs/lab.md) follows 9.8 ng/mL from a JSON field to an OMOP measurement and a FHIR Observation. The [five reviewed mappings](src/clinical_evidence/mappings.json) cover LOINC, UCUM, RxNorm, SNOMED CT and ICD-10-CM. Free-text terminology resolution remains outside scope.
- **Inspect a failed release.** The [publication tests](fixtures/publication/v1/protocol.md) include a tenfold CEA error and an interrupted publish. The [publisher](src/clinical_evidence/publication.py) switches the reader pointer only after validation.

## What the experiments establish

| Question | Evidence and limits |
|---|---|
| Did adding NER help? | On [12 short synthetic inputs](fixtures/challenges/v1/inputs.json), the hybrid matched the rules baseline on linked facts and took about **51× as long** per document in the [recorded warm benchmark](docs/operations.md). Five passes on a 16 GiB Apple M2 give a narrow comparison. |
| Can the extractor handle unfamiliar scans? | Neither variant predicted a link on the three [single-reviewer reports](docs/annotation.md). Recall was zero and precision undefined. All reports raised flags. A report flag cannot establish that each missed fact reached review. Four reference entries were questioned after scoring. [Later repairs](docs/evaluation.md#post-holdout-reserve-repairs-post-lock) have no new held-out estimate. |
| What dominates cost? | In the [staffing scenarios](docs/operations.md), reviewing 65,000 reports at four minutes each takes 2.26 full-time reviewers. Review time is assumed. The composite benchmark times independent fixtures in sequence and cannot establish patient latency. |

The [synthetic scorecard](examples/evaluation-day5.json) covers five suites with separate denominators. [Reproduce the scores](docs/evaluation.md) or inspect the [28 additional safety cases](fixtures/safety/v1/protocol.md). These visible regression tests provide no estimate of hospital accuracy.

## Explore the extraction checks

| Source | What to inspect |
|---|---|
| Clinical and radiology text | Follow a suspected finding and two sizes through the [typed graph](docs/clinical.md), [rules](docs/rules.md), [optional NER](docs/ner.md), [assertion scope](docs/assertions.md) and [relation linking](docs/relations.md). |
| Scanned PDF | Trace a [decimal error to pixels](docs/ocr.md) and see how [privacy verification](docs/privacy.md) handles an accession missing from OCR. |
| DICOM CT and SEG | Check [geometry, overlapping masks and privacy](docs/imaging.md). The local TCIA check measures existing annotations. It supplies no diagnosis or registry evidence. |

Run the default tests with `uv run --offline --no-sync pytest -q`. See [optional setup and data credits](docs/day1.md) and the [implementation scope](docs/implementation.md). Real records and private review traces stay local. This prototype provides no production privacy or clinical safety guarantee.

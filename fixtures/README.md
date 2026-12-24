# Fixture Suites

All public fixtures are synthetic. Real TCGA-COAD pathology PDFs, TCIA CT/SEG archives, and private review traces stay local under `.local/` and are never committed.

> **Frozen evaluation contract:** The five `v1` suites marked **Frozen** below—together with `fixtures/cea.json`, `docs/annotation.md`, and `docs/holdout.sha256`—are SHA-256 pinned in `fixtures/evaluation/v1/scoring.json` and must remain byte-identical.

## Evaluation & Clinical Extraction

| Directory | Cases | Contract | Purpose |
|---|---:|---|---|
| `evaluation/v1/` | — | **Frozen** | Master scoring contract (`scoring.json`), 27 scorer worked examples, and event-identity pair labels. |
| `challenges/v1/` | 12 | **Frozen** | Core clinical NLP, assertion, relation, and OCR numeric challenges (rules vs. hybrid NER). |
| `development/v1/` | 24 | Checksummed | Pathology header, nodal composition, and specimen-ownership cases built from DEV error analysis. |
| `readiness/v1/` | 28 | Checksummed | Pre-holdout safety regressions preventing cross-specimen bleeding and false primary assertions. |
| `repairs/v1/` | 24 | Checksummed | Post-holdout `specimen-v3` repair cases (`RPR01–RPR24`) covering coordinated bowel headers, counts 21–99, and adversarial boundaries. |
| `safety/v1/` | 28 | Checksummed | Post-repair pathology and privacy regressions outside the locked evaluation scorecard. |

## Modalities & Privacy

| Directory | Cases | Contract | Purpose |
|---|---:|---|---|
| `privacy/v1/` | 12 | **Frozen** | Text and scanned-PDF de-identification controls, including OCR-miss band clearing (`P10`) and quarantines (`P11–P12`). |
| `imaging/v1/` | 14 | **Frozen** | Synthetic DICOM CT/SEG geometry, oblique planes, overlapping tumor unions, UID remapping, and pixel privacy. |

## Harmonization, Publication & Drift

| Directory / file | Cases | Contract | Purpose |
|---|---:|---|---|
| `cea.json`, `expected.json` | 1 | **Frozen** | Single-patient synthetic serum CEA lab record and expected shifted OMOP/FHIR values. |
| `reconciliation/v1/` | 18 | **Frozen** | Multi-source amendment, copy-forward, stale replay, and registry eligibility history cases. |
| `publication/v1/` | 20 | **Frozen** | Joint OMOP CDM 5.4 / FHIR R4 read-back verification, fault injection, and atomic `CURRENT` rollback cases. |
| `drift/v1/`, `drift/v2/` | 19 | Checksummed | Baseline vs. drifted templates across pathology, OCR lab, JSON lab, and workbook schemas (`v1` pre-repair, `v2` post-`specimen-v3`). |

# Architecture & system contract

**Question.** When did evidence for a colorectal cancer registry first qualify, and how should a later pathology correction change the answer? The registry requires signed positive liver pathology establishing colorectal origin. This local research definition makes no clinical diagnosis.

## Boundaries and authority

Run one local Python 3.12 batch with bounded memory. Use a single DuckDB writer. The source revisions are immutable. Recompute the accepted events for a fixed input manifest and policy. Only those events feed the analytical tables and the exchange bundle. Store registry eligibility separately. Never let a consumer change one export independently.

1. Restricted input → allowlisted source revision. Namespace identifiers by cohort and issuer. Match only a trusted crosswalk. Quarantine unknown identities, conflicting revision hashes and unsupported formats. Keep raw text, pixels, lookup keys and date shifts inside the restricted boundary.
2. Source revision → evidence. Retain origin (synthetic, observed or derived), clinical time and precision, issue and first availability, sanitized field path, text offsets, OCR box or segment reference, and extractor version. Preserve relative timing and uncertainty. Apply the clock policy below.
3. Evidence → mapping and assertions. Record polarity, certainty, experiencer, temporality and treatment intent independently. Link an observation to its specimen and result, a finding to anatomy and primary origin, and measurements to the right finding and time. A plan alone cannot produce an administration. A segmentation alone cannot establish histology.
4. Mapping → event. Match exact, context-compatible codes against versioned references. Retain source edition, code, target domain, mapping evidence and disposition. Review ambiguity, unsupported one-to-many mappings and unit gaps. Never derive an OMOP integer from a terminology code. A missing concept may use 0 with explicit unresolved status. Unknown units block numeric release in this project.
5. Event → candidate release. Link evidence as supporting, contradicting or superseded. Match by patient, source identity, specimen and event type. Suppress transport replays and stale revisions. A copied note adds no independent support. Equal values on different specimens remain separate. A conflicting identity goes to review. Apply an amendment only to its stated scope.
6. Validate → publish. Stage an immutable directory per release containing DuckDB, FHIR R4 collection, lineage and manifest. Check required fields, references, units, patient, dates, numeric values and provenance. Run privacy checks before publication. Replace one current pointer atomically only on success. A broken reference must leave the previous version readable. Pin input hashes, mapping, code, model and policy revisions. Keep restricted input hashes and shift assignments inside the restricted boundary. Export only an opaque reference to that private manifest. Day 1 creates a synthetic candidate only. Its two hashes cover the exact public fixture and mapping file bytes. The date policy is versioned separately.

## Which clock answers the question?

1. **Select evidence on the source clock.** For Day 3, include a revision when its first availability falls on or before the unshifted `as_of` day (UTC). Collection and signature alone cannot establish availability. Retain the original first availability on replay. Cap observation coverage at the cutoff before shifting. Never extend coverage from a message arrival.
2. **Shift patient dates together.** Apply one per-patient offset to collection, clinical events, issue, first availability and both coverage bounds. Check intervals before and after. The synthetic demo fixes `synthetic-v1` at +7 days in code. The source cannot supply the offset. Year of birth is a year-only demographic. Processing and publication timestamps stay on their original wall clock.
3. **Check the example.** The [fixture](../fixtures/cea.json) declares coverage through January 19, 2025, including the amendment and replay. Day 1 has no cutoff, so its shifted coverage ends January 26. R1 closes January 17 and R2 January 18, producing shifted coverage ends of January 24 and 25. Only R2 sees the January 18 amendment. The January 19 replay is a subsequent idempotence test. It cannot change either snapshot.

## Sources and proof

|Input|Permitted evidence|Boundary|
|---|---|---|
|Synthetic structured, note, radiology, pathology and raster PDF|Dated CEA, coded diagnosis, actual versus planned oxaliplatin, lesion size and uncertainty, specimen-specific findings|Freeze expected answers first. Verify scrubbed pixels, hidden content, text, logs and outputs.|
|TCIA colorectal liver metastases workbook|197 cases, missingness and selected fields|No medication inference from a flag, no fabricated dates or CEA unit.|
|TCGA-COAD pathology PDFs|One development and three unseen reports, manually annotated sections|Freeze labels before predictions. Report individual errors. No linkage to TCIA.|
|TCIA CT with referenced SEG|Geometry, annotated lesion count and volume|Check references, spacing and mask union. Any synthetic overlay is visibly simulated. No lesion detection.|

Keep real inputs outside Git. Only publish synthetic fixtures and reviewed aggregates. Rebuild raster-only PDFs after masking and recheck by OCR. Test private tags, nested references, remapped instance UIDs and a planted burned-in identifier on synthetic DICOM. Block uncertain pixel safety. Pseudonymized data remains controlled. No compliance or clinical safety claim.

## Oncology mapping constraint

In this fixture, retain ICD-10-CM C78.7 as source evidence under review in both releases. Neither C78.7 nor SNOMED CT 94381002 supplies a standard Condition target in the [reviewed snapshot](setup-and-provenance.md#terminology-decisions). Both lead to Measurement modifiers. Expect zero CONDITION_OCCURRENCE rows from these codes. A primary diagnosis needs independent evidence and a reviewed Condition mapping.

## Verified pipeline capabilities

* **Structured lab to OMOP/FHIR:** Query a synthetic serum CEA through `PERSON`, `OBSERVATION_PERIOD`, and `MEASUREMENT` and resolve FHIR `Patient` and `Observation` to the same evidence; reject missing units, out-of-coverage dates, and broken references.
* **Clinical NLP, OCR & privacy:** Compare rules against pretrained NER + rules, verify 6-axis assertion scope and OCR decimal safety, freeze labels before running predictions, and block unsafe text/PDF/DICOM inputs.
* **Reconciliation & atomic publication:** Project `CONDITION_OCCURRENCE`, `DRUG_EXPOSURE`, `Condition`, `DiagnosticReport`, and `MedicationAdministration` where supported; trace `R1 -> R2` amended liver biopsy while preserving history and part B; verify replay idempotence and rollback.
* **Evaluation, drift & economics:** Separate synthetic and real-report metrics, lock primary holdout runs, detect template drift with zero silent corruptions, benchmark cold/warm runtime and process-tree RSS against a 6 GiB target, and model peak arrivals and human review costs.

No server, distributed queue, broad oncology coverage, full vocabulary redistribution, model fine-tuning or autonomous real-data release. Structural validation alone cannot establish semantic accuracy.

# Implementation contract · 0.1

**Question.** When did evidence for a colorectal cancer registry first qualify, and how should a later pathology correction change the answer? The registry requires signed positive liver pathology establishing colorectal origin. This local research definition makes no clinical diagnosis.

## Boundaries and authority

Run one local Python 3.12 batch with bounded memory. Use a single DuckDB writer. The source revisions are immutable. Recompute the accepted events for a fixed input manifest and policy. Only those events feed the analytical tables and the exchange bundle. Store registry eligibility separately. Never let a consumer change one export independently.

1. Restricted input → allowlisted source revision. Namespace identifiers by cohort and issuer. Match only a trusted crosswalk. Quarantine unknown identities, conflicting revision hashes and unsupported formats. Keep raw text, pixels, lookup keys and date shifts inside the restricted boundary.
2. Source revision → evidence. Retain origin (synthetic, observed or derived), clinical time and precision, issue and first availability, sanitized field path, text offsets, OCR box or segment reference, and extractor version. Keep process and publication times separate. Preserve relative timing and uncertainty. Use a consistent per-patient shift for clinical dates and check intervals. The public case has an explicit artificial shift for reproducibility.
3. Evidence → mapping and assertions. Record polarity, certainty, experiencer, temporality and treatment intent independently. Link an observation to its specimen and result, a finding to anatomy and primary origin, and measurements to the right finding and time. A plan alone cannot produce an administration. A segmentation alone cannot establish histology.
4. Mapping → event. Match exact, context-compatible codes against versioned references. Retain source edition, code, target domain, mapping evidence and disposition. Review ambiguity, unsupported one-to-many mappings and unit gaps. Never derive an OMOP integer from a terminology code. A missing concept may use 0 with explicit unresolved status. Unknown units block numeric release in this project.
5. Event → candidate release. Link evidence as supporting, contradicting or superseded. Match by patient, source identity, specimen and event type. Suppress transport replays and stale revisions. A copied note adds no independent support. Equal values on different specimens remain separate. A conflicting identity goes to review. Apply an amendment only to its stated scope.
6. Validate → publish. Stage an immutable directory per release containing DuckDB, FHIR R4 collection, lineage and manifest. Check required fields, references, units, patient, dates, numeric values and provenance. Run privacy checks before publication. Replace one current pointer atomically only on success. A broken reference must leave the previous version readable. Pin input hashes, mapping, code, model and policy revisions. Day 1 creates a candidate only.

## Sources and proof

|Input|Permitted evidence|Boundary|
|---|---|---|
|Synthetic structured, note, radiology, pathology and raster PDF|Dated CEA, coded diagnosis, actual versus planned oxaliplatin, lesion size and uncertainty, specimen-specific findings|Freeze expected answers first. Verify scrubbed pixels, hidden content, text, logs and outputs.|
|TCIA colorectal liver metastases workbook|197 cases, missingness and selected fields|No medication inference from a flag, no fabricated dates or CEA unit.|
|TCGA-COAD pathology PDFs|One development and three unseen reports, manually annotated sections|Freeze labels before predictions. Report individual errors. No linkage to TCIA.|
|TCIA CT with referenced SEG|Geometry, annotated lesion count and volume|Check references, spacing and mask union. Any synthetic overlay is visibly simulated. No lesion detection.|

Keep real inputs outside Git. Only publish synthetic fixtures and reviewed aggregates. Rebuild raster-only PDFs after masking and recheck by OCR. Test private tags, nested references, remapped instance UIDs and a planted burned-in identifier on synthetic DICOM. Block uncertain pixel safety. Pseudonymized data remains controlled. No compliance or clinical safety claim.

## Observable outcomes

* Day 1. Query a single synthetic serum CEA through PERSON, OBSERVATION_PERIOD and MEASUREMENT and resolve Patient and Observation to the same evidence. Check missing units, out-of-coverage dates and references. Report access gaps.
* Day 2. Compare rules with pretrained NER plus rules. Test assertion scope and OCR decimal errors. Freeze labels and an adversarial set before tuning. Block a planted unsafe input and accept its safe control.
* Day 3. Add CONDITION_OCCURRENCE, DRUG_EXPOSURE, Condition, DiagnosticReport and MedicationAdministration where supported. R1 qualifies. R2 loses support from part A only. Preserve coded evidence and part B. Insufficient tissue leaves disease unresolved. A second independent positive specimen preserves eligibility in a separate case. Test replay and failed publication.
* Day 4. At least 12 distinct synthetic challenges. Separate real and synthetic counts, precision, recall, abstentions, false merges and downstream errors. Compare cold and warm time, CPU, throughput and process-tree memory to a 6 GiB default target. Trigger template drift. Model peak arrivals, utilization, hardware and review costs with explicit assumptions. Reserve four hours for repairs or a sanitized local LLM specimen-linking comparison. Stop setup after 45 minutes.
* Day 5. Freeze features. Reproduce in a clean environment. Review a release diff, reproducible query, limitations and failures from the README. Preserve four hours for defects.

No server, distributed queue, broad oncology coverage, full vocabulary redistribution, model tuning or autonomous real-data release. Structural validation alone cannot establish semantic accuracy.

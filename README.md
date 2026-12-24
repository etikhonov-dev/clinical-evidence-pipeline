# Clinical Evidence Pipeline

[![CI](https://github.com/etikhonov-dev/clinical-evidence-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/etikhonov-dev/clinical-evidence-pipeline/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB.svg)](pyproject.toml)

A local, offline-reproducible multimodal clinical pipeline that ingests **structured EHR records, clinical/pathology text, scanned PDFs, and DICOM CT/SEG studies**, applies modality-specific de-identification and evidence reconciliation, and publishes versioned, jointly validated **OMOP CDM 5.4** (DuckDB) and **FHIR R4** releases.

---

## The clinical case: when eligibility changes while row counts stay flat

A single-patient colorectal cancer registry demo traces what happens when a pathologist amends one of two liver biopsy findings. The [registry rule](docs/reconciliation.md) requires a current, signed, positive liver pathology interpretation establishing colorectal origin. In release **R2**, an amendment changes part A to insufficient tissue while part B remains negative.

| Question | Release R1 (as of Jan 17) | Release R2 (as of Jan 18) |
|---|---|---|
| Supporting evidence for part A | Positive, revision 1 | Insufficient tissue, revision 2 |
| Supporting evidence for part B | Negative, revision 1 | Negative, revision 1 |
| Current registry eligibility | **Yes** | **No** (first qualification preserved in history) |
| OMOP CDM 5.4 rows | 1 CEA measurement, 1 oxaliplatin exposure, **0 condition rows** | Same row counts |
| FHIR R4 bundle | 7 resources (incl. coded `Condition`) | 7 resources (part A `Observation` status → `amended`) |

**Why zero OMOP `CONDITION_OCCURRENCE` rows?** The independent `ICD-10-CM C78.7` code stays in FHIR and audit lineage, but in the [reviewed OHDSI vocabulary snapshot](src/clinical_evidence/publication/mappings.json) its [two standard OMOP targets](docs/publication.md#3-understand-the-split) (`36770544`, `35226180`) are **Measurement modifiers**, not a Condition concept. Rather than silently inventing a condition row, the pipeline queues the 1-to-2 mapping for review and preserves the pathology evidence in the `audit` schema.

---

## Pipeline architecture

```mermaid
flowchart TD
    T["Notes & pathology revisions"] --> N["Mentions, 6-axis assertions & relation links"]
    S["Structured lab, MAR & coded diagnosis"] --> E["Immutable evidence (source, revision, offsets/boxes)"]
    M["Scanned PDF (OCR) & DICOM CT/SEG"] --> E
    N --> E
    E --> R["Reconcile events at source as-of cutoff"]
    R --> P["Registry eligibility, terminology review & date shift"]
    P --> D["OMOP CDM 5.4 + audit schema (DuckDB)"]
    P --> F["FHIR R4 collection bundle"]
    D --> V["Independent read-back & audit replay"]
    F --> V
    V -->|Pass| A["Atomic CURRENT switch"]
    V -->|Fail| B["Keep previous release intact"]
```

The single-patient [release demo](#run-it) runs the text extraction rules, reconciliation, dual projection, and publication gates directly on [synthetic journey inputs](fixtures/reconciliation/v1/inputs.json) (with prepared OCR text and segmentation volumes). PDF rendering/OCR, DICOM CT/SEG geometry, privacy verification, model comparisons, drift checks, and benchmarks each run through dedicated reproducible harnesses below.

---

## Key architectural decisions & tradeoffs

| Area | Decision | Tradeoff / why it matters | Deep dive |
|---|---|---|---|
| **Evidence vs. events vs. exports** | Separate immutable source revisions, reconciled `clinical_event` rows, and dual OMOP/FHIR projections in one DuckDB `audit` schema; publish via staging + atomic `CURRENT` pointer switch and rollback. | Recomputing at each `as_of` cutoff is heavier than mutating rows in place, but prevents row-count drift, copy-forward resurrection, and stale replay corruption. | [reconciliation.md](docs/reconciliation.md), [publication.md](docs/publication.md) |
| **Terminology & unit governance** | Pin exact OHDSI vocabulary editions ([mappings.json](src/clinical_evidence/publication/mappings.json)) and ontology-bound [LinkML schema](schemas/linkml/clinical_evidence.yaml); block 1-to-many or domain-mismatched codes (`C78.7`) and missing units (e.g., 168 unitless CEA values and 29 `-999` sentinels audited in the 197-case TCIA workbook). | Trades automated row coverage for semantic fidelity—no fabricated `concept_id`s, guessed units, or inferred administrations from treatment plans. | [setup-and-provenance.md](docs/setup-and-provenance.md#terminology-decisions), [LinkML schema](schemas/linkml/README.md) |
| **Clinical NLP & assertions** | Represent mentions, 6-axis ConText-inspired assertions (polarity, certainty, experiencer, temporality, intent, adequacy), and typed relations in one validated graph shared by rules and hybrid NER. | Explicit `Review` abstention lowers headline recall when templates drift, but prevents silent specimen swaps or false positives from negated/planned/family mentions. | [clinical.md](docs/clinical.md), [assertions.md](docs/assertions.md), [relations.md](docs/relations.md) |
| **Rules vs. pretrained NER** | Run `d4data/biomedical-ner-all` as an optional proposal source merged through the same deterministic resolver and normalization layer. | Matched rules (`13/13`) on synthetic challenges at **~51× higher latency** and **13.6× higher RSS** (`526.6` vs `38.6 MiB`), isolating exactly where neural NER does (and does not) add value. | [ner.md](docs/ner.md), [operations.md](docs/operations.md) |
| **Modality-specific privacy** | Keep raw text, pixel boxes, and shift offsets in a restricted boundary; preserve character offsets after masking; wipe full non-clinical raster bands even when OCR misses an identifier (`P10`); rebuild DICOM from allowlisted tags with one-to-one UID remapping. | Narrower template support than generic redactors, but eliminates hidden PDF text layers, private DICOM tags, and OCR-miss leakage; rules outperformed standalone `obi/deid_bert_i2b2` (`16/16` vs `5/16` covered, `0.037` vs `37 ms`). | [privacy.md](docs/privacy.md), [ocr.md](docs/ocr.md), [imaging.md](docs/imaging.md#4-verify-a-separate-synthetic-privacy-boundary) |
| **DICOM CT/SEG geometry** | Project `ImagePositionPatient` onto the `ImageOrientationPatient` cross-product normal instead of subtracting Z coordinates; compute overlapping lesion unions per plane without allocating a dense 3D volume per tumor. | Handles oblique scans, nominal vs. center slice-spacing differences, and overlapping binary SEG masks within bounded memory; no silent resampling on irregular grids. | [imaging.md](docs/imaging.md) |

---

## Run it

From a fresh checkout with Python 3.12 and `uv`, install the locked dependencies once. The default demo and test suite run completely offline without model weights, credentials, or external datasets.

```sh
uv sync --frozen
uv run --offline --no-sync python -m clinical_evidence.demos.publication_demo --out runs/publication
uv run --offline --no-sync pytest -q
```

Expect **20/20 publication checks** to pass and `runs/publication/CURRENT` to point to `R2`. The external Java HL7 R4 validator is [optional](docs/publication.md#1-run-the-demonstration) (0 errors when enabled offline). Compare the two immutable snapshots by joining only currently supporting evidence:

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

Both releases retain `2025-01-22` as `first_qualified` (`2025-01-15` source clock + 7-day shift). In `R2`, both `eligible` and `refuted` are `false`. See [publication.md](docs/publication.md#2-inspect-a-pinned-release) to verify FHIR resource references and superseded lineage, or [exercise failed publication and rollback](docs/publication.md#5-exercise-the-failure-paths).

---

## Evaluation, held-out failure analysis & subsequent repairs

### Verified results across synthetic suites and real-data audits

| Evaluation surface | Scope | Key result | Details |
|---|---|---|---|
| **Frozen synthetic scorecard** | 76 cases across 5 suites (clinical text 12, privacy 12, imaging 14, reconciliation 18, publication 20) | **76/76 passed**; rules and hybrid tied `13/13` linked facts; `0` false merges/splits | [evaluation.md](docs/evaluation.md), [evaluation-post-repair.json](examples/evaluation-post-repair.json) |
| **Real data audits (TCIA & OHDSI/FHIR)** | 197-case TCIA workbook, 21-slice CT + 82-frame SEG, 85-column OHDSI CDM 5.4 DDL, HL7 FHIR R4 validator | 3 tumor volumes (`15.484 mL` union, 0 overlap); 85/85 DDL columns matched; 0 HL7 validator errors | [setup-and-provenance.md](docs/setup-and-provenance.md), [imaging.md](docs/imaging.md) |
| **Held-out real pathology (`H1–H3`)** | 3 unseen TCGA-COAD scanned PDFs (6 manually marked regions, 10 gold facts, frozen pre-lock) | **0/10 recall, 0 FP** for both rules & hybrid; **3/3 reports raised review flags** (39 reviews) | [evaluation.md](docs/evaluation.md#held-out-primary-evaluation-h1h3) |
| **Post-holdout repairs (`specimen-v3`)** | 24 newly frozen synthetic repair cases (`RPR01–RPR24`) + 28 safety regressions + 6 OCR-rendered PDFs | Baseline `7/24` → **`24/24`** (rules & hybrid); fixed silent `"Hepatic flexure"` → `liver` bug; locked `H1–H3` untouched | [evaluation.md](docs/evaluation.md#post-holdout-reserve-repairs-post-lock), [safety protocol](fixtures/safety/v1/protocol.md) |
| **Template drift monitor (`drift v2`)** | 6 baseline vs. 13 drifted templates across pathology, OCR lab, JSON lab, and workbook headers | **19/19 passed**; `drift_detected: true` (all 3 alerts fired); **0 silent corruptions** | [operations.md](docs/operations.md#template-drift-detection), [drift-v2.json](examples/drift-v2.json) |

### What broke on held-out real pathology (`H1–H3`) — and what was repaired

Visual comparison against original PDF pixels confirmed **zero clinical OCR errors** caused the 10 held-out misses. Four overlapping causes accounted for the failure:
1. **Specimen-header grammar drift (10/10 misses; sole blocker on 4/10):** Real surgical headers used coordinated multi-subsite headings, procedure words outside `biopsy|resection`, and attached-organ modifiers—so zero `SPECIMEN` anchors resolved and findings routed to `ambiguous_part`.
2. **Spelled-out nodal counts > 20 (2/10 misses):** Fell outside the initial `0–20` parser and triggered `uncertain_context`.
3. **Unsupported phrasing (3/10 misses):** Unlisted cancer synonyms and implicit benign non-colorectal diagnoses.
4. **Reference & region-scope ambiguity (4/10 tuples; 25 measurement reviews):** Single-reviewer coding divergences and non-diagnosis gross/synoptic measurements inside the cropped boxes.

Keeping the primary `H1–H3` lock and `0/10` record intact without retuning, post-holdout repairs (`specimen-v3`) generalized surgical subsite/procedure headers, same-organ bowel coordination with benign attachments, spelled counts `21–99`, and organ-procedure mismatch guards—verified on [24 frozen synthetic cases](fixtures/repairs/v1/cases.json) (`7/24` → `24/24`) and [drift v2](fixtures/drift/v2/protocol.md).

---

## Runtime, memory & on-premise cost economics

Measured on Apple M2 (8 cores, 16 GiB RAM, Python 3.12) across isolated child processes sampling live worker + `pdftoppm`/`tesseract` process-tree RSS against a **6 GiB** memory target ([benchmark-v1.json](examples/benchmark-v1.json), [capacity-v1.json](examples/capacity-v1.json)):

| Workload | Cold wall | Warm mean | Warm throughput | Live tree peak RSS |
|---|---:|---:|---:|---:|
| `clinical_rules` (12 docs) | 0.108 s | 0.0027 s | 262,173 docs/min | 38.6 MiB |
| `clinical_hybrid` (12 docs, DistilBERT NER) | 2.930 s | 0.140 s | 5,135 docs/min | 526.6 MiB |
| `ocr_hybrid` (1 cropped lab page) | 2.405 s | 0.186 s | 323.4 pages/min | 552.8 MiB |
| `reconcile_publish` (R1 + R2 releases) | 0.422 s | 0.239 s | 501.1 rel/min | 91.3 MiB |

**Key operational finding:** In the on-premise capacity model (1 workstation at $1,200/yr amortized, $65/hr clinical abstractor, 4 min/flagged review), **human review accounts for 97.5%–99.96% of total modeled cost** across single-center (`65k docs/yr`: $47k–$282k/yr, 0.38–2.26 FTE) and 10× regional network scenarios. Compute stays under 31% of a single 8-core node even under 10,000 docs/day backlog replay. **Reducing unnecessary review flags without introducing silent errors—not speeding up inference—is the dominant economic lever.**

---

## What I would validate next

1. **Fresh multi-reviewer held-out pathology split:** Evaluate `specimen-v3` on an independent, dual-adjudicated pathology set (measuring inter-annotator agreement) since `H1–H3` is permanently spent and post-repair scores are synthetic-only.
2. **Targeted LLM / VLM comparison on the real bottleneck:** Benchmark a local structured-output LLM (and section-discovery step) specifically on surgical specimen linking and multi-page diagnosis localization against `specimen-v3`, measuring recall lift, hallucination/silent-corruption rate, and cost per avoided human review.
3. **Production-scale timing & cohort validation:** Re-benchmark OCR on full 300 dpi pathology pages (the synthetic lab proxy is ~1/19 the pixel area), measure DuckDB write scaling on multi-thousand-patient cohorts, run OHDSI Data Quality Dashboard checks, and time clinician-assisted vs. manual abstraction to replace the assumed 4 min/review parameter.

---

## Repository layout

```text
src/clinical_evidence/
├── extraction/      # Typed clinical graph, rules, optional NER, 6-axis assertions, relation linking
├── modalities/      # Scanned PDF OCR alignment, decimal safety, DICOM CT/SEG geometry & volumes
├── privacy/         # Text/PDF/DICOM de-identification and optional OBI PHI comparison
├── reconciliation/  # Multi-source evidence ledger, amendment chains, registry history
├── publication/     # OHDSI vocabulary mappings, OMOP CDM 5.4 + FHIR R4 projection, atomic CURRENT release
├── evaluation/      # Annotation freeze, locked scoring, cold/warm benchmarks, drift monitor, cost model
└── demos/           # Offline CLI demos and synthetic fixture generators
schemas/linkml/      # Declarative LinkML biomarker & pathology schema with ontology bindings
fixtures/            # Checksummed & frozen synthetic evaluation suites (see fixtures/README.md)
docs/                # Architecture contract, subsystem walkthroughs, error analysis, and operations
```

---

## Documentation map

| Pillar | Guides |
|---|---|
| **Architecture & setup** | [Architecture & system contract](docs/architecture.md) · [Setup, prerequisites, real data provenance & OHDSI vocabulary](docs/setup-and-provenance.md) · [Single-lab walkthrough](docs/lab.md) · [Fixture suite index](fixtures/README.md) |
| **Clinical NLP & extraction** | [Typed clinical graph](docs/clinical.md) · [Rules recognizer](docs/rules.md) · [Optional pretrained NER](docs/ner.md) · [Assertion scope (ConText)](docs/assertions.md) · [Relation & specimen linking](docs/relations.md) |
| **Modalities & privacy** | [Scanned PDF OCR & decimal safety](docs/ocr.md) · [Text/PDF privacy & OBI PHI comparison](docs/privacy.md) · [DICOM CT/SEG geometry & privacy](docs/imaging.md) |
| **Harmonization, LinkML & publication** | [LinkML ontology-bound schema](schemas/linkml/README.md) · [Amendment reconciliation & registry history](docs/reconciliation.md) · [OMOP CDM 5.4 / FHIR R4 publication, audit & rollback](docs/publication.md) |
| **Evaluation & operations** | [Pathology annotation SOP](docs/annotation.md) · [Evaluation suites, H1–H3 error analysis & repairs](docs/evaluation.md) · [Benchmarks, template drift & capacity/cost model](docs/operations.md) |

---

## Scope & non-claims

- **Synthetic vs. real boundary:** All public fixtures, demo releases, and benchmarks use synthetic data. Real TCGA-COAD PDFs, TCIA archives, and private review traces stay local under ignored `.local/` paths and are never exported or committed.
- **No production safety or compliance guarantee:** This repository is a single-patient/research engineering prototype. Synthetic regression suites measure contract conformance, not hospital accuracy; de-identification controls are narrow demonstrations, not HIPAA/GDPR certification.

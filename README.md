# Clinical evidence pipeline

**Can you trace a clinical result back to its source after harmonization?** This local research project follows synthetic colorectal cancer evidence into OMOP CDM 5.4 and FHIR R4. A signed pathology result qualifies a fictional patient on January 15. A correction on January 18 removes that support while the independent diagnosis code remains. [Trace the change from R1 to R2 in DuckDB](docs/reconciliation.md) or inspect the [implementation contract](docs/implementation.md).

| Source | Accepted evidence | OMOP | FHIR |
|---|---|---|---|
| [Synthetic lab](fixtures/cea.json), revision 1, field `/value` | 9.8 ng/mL on 2025-01-11 after a seven-day shift | MEASUREMENT 1, concept 3003785, unit 8842 | [Observation obs-1](examples/bundle.json), LOINC 2039-6 |

The real research workbook has 168 numeric CEA values without a declared unit. None enter this example. The synthetic source explicitly supplies the specimen, result status, dates and unit.

## Inspect the release that changed the registry

R1 and R2 each contain seven FHIR resources, one OMOP measurement and one drug exposure. A signed correction changes part A from positive to insufficient. Part B stays negative. The independent C78.7 code stays under mapping review. [Trace both parts through DuckDB and FHIR](docs/publication.md) and see why a failed replacement leaves R1 readable.

After [setup](#run-it), run the [20 frozen publication challenges](fixtures/publication/v1/protocol.md) and build both releases in a fresh directory.

```sh
uv run --no-sync python -m clinical_evidence.publication_demo --out runs/publication
```

## What should extraction get right?

Inspect the [12 invented inputs](fixtures/challenges/v1/inputs.json) and [expected answers](fixtures/challenges/v1/answers.json). The [scoring protocol](fixtures/challenges/v1/protocol.md) explains why a planned infusion yields zero administrations and why two cases require explicit review. Both rules and hybrid recovered all 13 linked facts and made all 12 decisions on these visible examples. [Reproduce the comparison](docs/evaluation.md) or inspect the [synthetic scorecard](examples/evaluation-v1.json). These results describe regression coverage only. On one scanned development report (0/2) and three locked held-out reports (0/10, 0 false positives), both variants abstained to review because real specimen headers went unrecognized. [Trace the DEV misses and held-out primary results](docs/evaluation.md#held-out-primary-evaluation-h1h3).

Follow [one note through the typed evidence model](docs/clinical.md) to see how a suspected finding can have two reported sizes and why a treatment plan supplies no proof of administration. The graph is hand-built. [Run the rules baseline](docs/rules.md) on the same passage to recover its seven mentions and inspect the overlap policy. [Inspect the optional local NER comparison](docs/ner.md) to see how four model proposals agree with the baseline and why a high-scoring fragment of “metastasis” is withheld. [Trace the four assertions](docs/assertions.md) to see why uncertainty affects the diagnosis while the two sizes retain different times. [Build the five links](docs/relations.md) and see when specimen or measurement ownership goes to review.

[Trace a scanned CEA result to its pixels](docs/ocr.md) with local Poppler and Tesseract. The synthetic scan reads 9.8 ng/mL. A separate injected decimal error produces a review and zero resolved measurements.

[See what happens when OCR misses an identifier](docs/privacy.md). A synthetic scan loses every accession word from OCR. The privacy check still clears the identifying pixels and verifies the preserved CEA result. Two unsafe text controls are quarantined.

[Measure a tumor mask from CT and SEG](docs/imaging.md). Fourteen synthetic cases exercise geometry, overlapping masks and privacy. A separate local check measures three existing tumor annotations in a TCIA study. Real images stay local and supply no diagnosis or registry eligibility.

## Reconcile a patient journey

Run the [18 frozen challenges](fixtures/reconciliation/v1/protocol.md) and compare the two internal snapshots, a stale replay and an independent positive biopsy. The demo uses unshifted synthetic dates. The [walkthrough](docs/reconciliation.md) includes the SQL to inspect the evidence behind each decision.

```sh
uv run --no-sync python -m clinical_evidence.reconciliation_demo
```

## Run it

From the checkout root, use Python 3.12 and uv. The first sync needs package access. The synthetic path then runs offline without a model, server, credentials or research files.

```sh
uv sync --frozen
uv run --offline --frozen clinical-evidence demo --out runs/first
uv run --offline --frozen python scripts/trace.py runs/first
uv run --offline --frozen pytest -q
```

Choose a fresh output directory for each run. To retain installed research dependencies while running the example, use `uv run --no-sync` after the optional setup in [the local checks](docs/day1.md). A successful build writes a DuckDB file, a FHIR collection and a [candidate manifest](examples/manifest.json). This single-result example stops before publication. The release demo above switches CURRENT after joint validation.

Verify the two SHA-256 values in the manifest against the files as read, including whitespace. The public date policy is recorded separately as `synthetic-v1`.

```sh
shasum -a 256 fixtures/cea.json src/clinical_evidence/mappings.json
cat runs/first/manifest.json
```

## Pathology reference labels

The [local worksheet and annotation protocol](docs/annotation.md) guide a single reviewer through one development report and three held-out reports. The worksheet renders page images without OCR. Reference labels and traces stay private. The locked primary run on H1–H3 yielded 0/10 linked facts and 0 false positives for both variants, with all misses routed to review; see [the reviewed aggregates and error attribution](docs/evaluation.md#held-out-primary-evaluation-h1h3).

For cold vs. warm throughput, process-tree memory against the 6 GiB target, synthetic template-drift detection and peak-arrival capacity and review cost modeling, see [runtime, memory, template drift and cost](docs/operations.md).

## Walk through the code

1. Read [expected results](fixtures/expected.json) independently of [source input](fixtures/cea.json). The demo reads the source. Tests read the expected results.
2. Follow [Lab → Evidence → Event](src/clinical_evidence/demo.py). A missing unit, out-of-coverage date or unsupported specimen stops processing. The fictional seven-day shift preserves intervals. The source must state that the result is final.
3. Inspect the [reviewed codes](src/clinical_evidence/mappings.json). A LOINC code describes the test. The OMOP identifier is an integer from a particular vocabulary snapshot. A nonstandard oncology code may map to multiple domains or targets and requires review.
4. Compare the [DuckDB schema](src/clinical_evidence/schema.sql) with the [example bundle](examples/bundle.json). Both projections consume one event. The [trace script](scripts/trace.py) prints the path from the source field to the measurement and Observation ID. Its validator also joins PERSON and OBSERVATION_PERIOD and checks the database against `bundle.json` in the run directory you supplied.
5. Read the [negative tests](tests/test_demo.py). A tenfold result error, a broken patient reference or missing evidence must fail validation.

See [measured feasibility, data credits, reproducibility and warnings](docs/day1.md). This is a single-patient engineering demonstration. Real records are excluded from exports. It provides no production privacy, accuracy or clinical safety guarantee.

# Clinical evidence pipeline

**Can you trace a clinical result back to its source after harmonization?** This local research project follows synthetic colorectal cancer evidence into OMOP CDM 5.4 and FHIR R4. The first working example is a serum CEA result. The [implementation contract](docs/implementation.md) describes the planned pathology amendment, privacy gates and multimodal evaluation.

| Source | Accepted evidence | OMOP | FHIR |
|---|---|---|---|
| [Synthetic lab](fixtures/cea.json), revision 1, field `/value` | 9.8 ng/mL on 2025-01-11 after a seven-day shift | MEASUREMENT 1, concept 3003785, unit 8842 | [Observation obs-1](examples/bundle.json), LOINC 2039-6 |

The real research workbook has 168 numeric CEA values without a declared unit. None enter this example. The synthetic source explicitly supplies the specimen, result status, dates and unit.

## What should extraction get right?

Inspect the [12 invented inputs](fixtures/challenges/v1/inputs.json) and [expected answers](fixtures/challenges/v1/answers.json). The [scoring protocol](fixtures/challenges/v1/protocol.md) explains why a planned infusion yields zero administrations and why two cases require explicit review. These are frozen regression cases. No extraction scores are claimed yet.

## Run it

From the checkout root, use Python 3.12 and uv. The first sync needs package access. The synthetic path then runs offline without a model, server, credentials or research files.

```sh
uv sync --frozen
uv run --offline --frozen clinical-evidence demo --out runs/first
uv run --offline --frozen python scripts/trace.py runs/first
uv run --offline --frozen pytest -q
```

Choose a fresh output directory for each run. To retain installed research dependencies while running the example, use `uv run --no-sync` after the optional setup in [the local checks](docs/day1.md). A successful build writes a DuckDB file, a FHIR collection and a [candidate manifest](examples/manifest.json). There is no current release yet.

Verify the two SHA-256 values in the manifest against the files as read, including whitespace. The public date policy is recorded separately as `synthetic-v1`.

```sh
shasum -a 256 fixtures/cea.json src/clinical_evidence/mappings.json
cat runs/first/manifest.json
```

## Walk through the code

1. Read [expected results](fixtures/expected.json) independently of [source input](fixtures/cea.json). The demo reads the source. Tests read the expected results.
2. Follow [Lab → Evidence → Event](src/clinical_evidence/demo.py). A missing unit, out-of-coverage date or unsupported specimen stops processing. The fictional seven-day shift preserves intervals. The source must state that the result is final.
3. Inspect the [reviewed codes](src/clinical_evidence/mappings.json). A LOINC code describes the test. The OMOP identifier is an integer from a particular vocabulary snapshot. A nonstandard oncology code may map to multiple domains or targets and requires review.
4. Compare the [DuckDB schema](src/clinical_evidence/schema.sql) with the [example bundle](examples/bundle.json). Both projections consume one event. The [trace script](scripts/trace.py) prints the path from the source field to the measurement and Observation ID. Its validator also joins PERSON and OBSERVATION_PERIOD and checks the database against `bundle.json` in the run directory you supplied.
5. Read the [negative tests](tests/test_demo.py). A tenfold result error, a broken patient reference or missing evidence must fail validation.

See [measured feasibility, data credits, reproducibility and warnings](docs/day1.md). This is a one-result engineering demonstration. Real records are excluded from exports. It provides no production privacy, accuracy or clinical safety guarantee.

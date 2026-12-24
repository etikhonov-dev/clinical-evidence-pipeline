# Setup, data provenance & vocabulary cache

Recorded 2026-12-21. Apple M2, eight CPU cores, 16 GiB RAM, arm64, Python 3.12.6 and uv 0.6.14. Dependency versions are locked in the repository. The local working area is ignored by Git and restricted to the owner. It is not a hospital security boundary.

## What the evidence supports

| Check | Observation | Consequence |
|---|---|---|
| Structured import | 197 distinct cases. CEA has 29 values marked −999 (not applicable), zero blanks and 168 other numbers. Preoperative chemotherapy has 122 yes and 75 no. Recurrence has 131 yes and 66 no. | Read four fields by header. Leave units unknown. The workbook opens read-only with an unsupported-extension warning. No changes were saved to it. |
| CT and SEG | Decoded 21 CT slices at 512 × 512 and 82 binary SEG frames. All 20 referenced CT instances exist. Each frame's referenced image position agrees within 0.001 mm on each axis (zero relative tolerance). Three segment labels start with Tumor_. | Referenced slices can be a subset. This checks linkage, dimensions and positions. Orientation, spacing, volume and pixel privacy are still open. |
| Pathology PDF | Poppler 26.09.0 rendered the first page at 2200 px. Tesseract 5.5.1 returned 489 bytes. Eight PDF stream diagnostics. | Flag for visual review. Nonempty output alone says nothing about accuracy. |
| Local NER | A local DistilBERT token classifier ran on two CPU threads. One sentence yielded logits of shape 1 × 15 × 84, administration and medication labels, and no disease label. | This is an execution check. Compare against rules before choosing a system. A restricted process crashed in the native ARM backend. The same locked environment ran under the normal laptop account. |
| OMOP | Matched 18 PERSON, 5 OBSERVATION_PERIOD and 23 MEASUREMENT columns against the upstream DuckDB DDL, including order, physical types and nullability. | Three tables only. No full CDM constraint or Data Quality Dashboard run. |
| FHIR | The Python R4 parser and local patient-reference checks passed. Independent HL7 validator 7.0.10, Java 21.0.8, R4 4.0.1, HTTP disabled, returned zero errors and two warnings. | No performer was supplied. UCUM could not be checked by a remote terminology service. Keep the missing performer absent. The independent OHDSI code lookup is separate. |

The [recorded probe output](../examples/probes.jsonl) contains the workbook, imaging, PDF and NER aggregates. The retained macOS `/usr/bin/time -l` log for that run reports 15.90 s elapsed and 606,846,976 bytes maximum resident set size (about 579 MiB). This measures the sequential Python probe, excludes Java and does not sum concurrent child memory. It establishes neither full-pipeline memory use nor hospital throughput.

## Verify the local checks

The [synthetic example](../README.md#run-it) runs independently of these optional checks. Run the following from the checkout root. Keep research files in the ignored, owner-only `.local/` directory. After the prerequisites, acquire the [inputs](#inputs-and-provenance) and prepare the [vocabulary cache](#vocabulary-cache) before running the corresponding checks.

### Prerequisites

Use Python 3.12 and uv. The PDF probe also requires Poppler's `pdftoppm` and Tesseract with English data (`eng`) on PATH. The independent FHIR validator requires Java 21. The commands below use the tested Homebrew path on Apple Silicon. Elsewhere, substitute the absolute path to your Java 21 executable in both commands.

```sh
mkdir -p -m 700 .local
uv sync --frozen --extra probes
pdftoppm -v
tesseract --list-langs
/opt/homebrew/opt/openjdk@21/bin/java -version
```

### Seed the FHIR cache once online

Save the verified CLI as `.local/validator_cli.jar`. This step downloads packages into `.local/home/.fhir/packages`. Use only the synthetic Patient below. The package resolver may choose newer versions, so compare the logged package summary with the [recorded versions](#inputs-and-provenance).

```sh
mkdir -p .local/home
printf '%s\n' '{"resourceType":"Patient","id":"synthetic"}' > .local/seed-patient.json
/opt/homebrew/opt/openjdk@21/bin/java -Xmx1g -Duser.home="$PWD/.local/home" -jar .local/validator_cli.jar \
  "$PWD/.local/seed-patient.json" -version 4.0.1 -tx n/a \
  -output "$PWD/.local/seed-outcome.json"
```

The seed Patient may trigger a missing-narrative warning in `seed-outcome.json`. The two warnings in the results table refer to the bundle validation below.

### Run the checks offline

Use a fresh output directory. The validator needs absolute paths for its input and output. Inspect the issues in `outcome.json` even on a successful exit. The validator logs blocked update checks before falling back to cached packages.

```sh
uv run --no-sync clinical-evidence demo --out runs/review
uv run --no-sync python scripts/trace.py runs/review
uv run --no-sync python scripts/check_schema.py .local/pinned.sql
uv run --no-sync python scripts/check_mappings.py .local/vocabulary
HF_HUB_OFFLINE=1 HF_HOME="$PWD/.local/hf-cache" /usr/bin/time -l \
  .venv/bin/python -m clinical_evidence.evaluation.probes .local \
  > runs/review/probes.jsonl 2> runs/review/resource.log
/opt/homebrew/opt/openjdk@21/bin/java -Xmx1g -Duser.home="$PWD/.local/home" -jar .local/validator_cli.jar \
  "$PWD/runs/review/bundle.json" -version 4.0.1 -tx n/a -no-http-access \
  -output "$PWD/runs/review/outcome.json"
```

Compare `runs/review/probes.jsonl` with the recorded aggregates. Rendering diagnostics and OCR byte counts may vary with system tool versions. Each run keeps its own timing log.

## Inputs and provenance

* Simpson et al. (2023), [Colorectal-Liver-Metastases, version 2](https://doi.org/10.7937/QXK2-QG03), The Cancer Imaging Archive, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). [Study](https://doi.org/10.1038/s41597-024-02981-2). Derived counts above. No patient linkage to other cohorts. Save the [clinical download](https://www.cancerimagingarchive.net/collection/colorectal-liver-metastases/) as clinical.xlsx (the CSV link serves an Excel workbook). SHA-256 `5bf16bf1baba8ce0f60e80a920365da8a0907e0ed4db561b0690ad6c952af38b`.
* The pathology development input is from [TCGA-COAD via GDC](https://portal.gdc.cancer.gov/files/d0e8d5d9-6297-4999-8359-7d8a8fab5561), saved as `dev.pdf`. SHA-256 `37b185c6f0361dd9456f9b4e2362558287237eef5c09a5a66eafabd83a42876b`. Research data were generated by [The Cancer Genome Atlas](https://www.cancer.gov/tcga). Observe [GDC data access terms](https://gdc.cancer.gov/access-data/data-access-processes-and-tools). Keep reports private. Three separate cases were selected by sorting open COAD case identifiers and taking the first three, excluding development. Do not run OCR or model predictions on these before annotation.
* [d4data/biomedical-ner-all](https://huggingface.co/d4data/biomedical-ner-all/tree/015a4050c9ac99722e61c547aa9b4282bcbedc7f), Apache 2.0. Store config, tokenizer assets and model.safetensors under ner/. Weight SHA-256 `d744b846a71ce6ccdb49d7bfe5097eadc41e766ffd28481e1636ed796e820165`. No pickle weights or remote model code. The optional probe uses a synthetic sentence.
* [OHDSI DuckDB CDM 5.4 DDL](https://raw.githubusercontent.com/OHDSI/CommonDataModel/b90ae94430e9a266891890a549ac188137fd7f00/inst/ddl/5.4/duckdb/OMOPCDM_duckdb_5.4_ddl.sql) saved as pinned.sql. The schema check verifies its digest before execution.
* [HL7 validator CLI 7.0.10](https://github.com/hapifhir/org.hl7.fhir.core/releases/tag/7.0.10), SHA-256 `ffbde7e60e6a949a0bc6f73461732f06f47fad96e2df13bd95094c83e5143e37`. Cache packages using only a synthetic Patient during setup. This run used hl7.fhir.r4.core 4.0.1, hl7.fhir.xver-extensions 0.1.0, hl7.terminology.r4 6.2.0, hl7.fhir.uv.extensions.r4 5.2.0, hl7.terminology and hl7.terminology.r5 7.5.0, and hl7.fhir.uv.extensions 5.4.1.

### CT and SEG selection

The [NBIA metadata](https://services.cancerimagingarchive.net/nbia-api/services/v1/getSeries?Collection=Colorectal-Liver-Metastases&format=json) contained exactly one CT and one SEG series for each of 197 cases. The pair with the smallest summed `FileSize` (13,812,260 bytes) was selected for a small memory check. Use these exact public Series Instance UIDs for reproduction, even if the collection grows. The SEG must reference the selected CT. If a future selection has multiple CT series, match that reference before ranking pairs.

| Save under `.local/` | NBIA getImage by Series Instance UID | SHA-256 of the downloaded archive |
|---|---|---|
| CT.zip | [1.3.6.1.4.1.14519.5.2.1.9203.8273.339838224353777400737733509919](https://services.cancerimagingarchive.net/nbia-api/services/v1/getImage?SeriesInstanceUID=1.3.6.1.4.1.14519.5.2.1.9203.8273.339838224353777400737733509919) | `8cb06de5b9f10751cd6b893c2261982bd1f76591b8f82e3a1fc5bc6972c91784` |
| SEG.zip | [1.3.6.1.4.1.14519.5.2.1.9203.8273.173324183138629234104904608832](https://services.cancerimagingarchive.net/nbia-api/services/v1/getImage?SeriesInstanceUID=1.3.6.1.4.1.14519.5.2.1.9203.8273.173324183138629234104904608832) | `33f36b3962bc70c23596246b829876469b6c9042c9226b04df46666e3322c647` |

Archive hashes identify the exact downloads used here. If a hash changes, inspect archive packaging and DICOM contents before accepting a replacement. Series identity alone cannot establish byte equality.

## Terminology decisions

The direct Athena request returned HTTP 403. The [OHDSI ATLAS demo vocabulary endpoint](https://atlas-demo.ohdsi.org/WebAPI/vocabulary/vocabularies) identified its historical release as **v5.0 27-FEB-25**. The project keeps small reviewed code examples, with no vocabulary distribution. Confirm current licensing and revalidate against an institution's authorized release before reuse. The demo WebAPI does not expose a complete relationship validity history.

| Input | OHDSI evidence | Policy |
|---|---|---|
| [LOINC 2039-6](https://loinc.org/2039-6), 2.78 | [3003785](https://atlas-demo.ohdsi.org/WebAPI/vocabulary/concept/3003785), standard Measurement | Explicitly coded serum or plasma CEA only |
| UCUM ng/mL, 1.8.2 | [8842](https://atlas-demo.ohdsi.org/WebAPI/vocabulary/concept/8842), standard Unit | Require source unit |
| RxNorm 32592, 20241202 | [1318011](https://atlas-demo.ohdsi.org/WebAPI/vocabulary/search/32592), standard Drug | Ingredient alone gives no administration status |
| SNOMED CT 94381002, mixed 2024 editions | [198700 → 36770544](https://atlas-demo.ohdsi.org/WebAPI/vocabulary/concept/198700/related) | Review Measurement modifier context |
| ICD-10-CM C78.7, FY2025 | [35206332 → 36770544 and 35226180](https://atlas-demo.ohdsi.org/WebAPI/vocabulary/concept/35206332/related) | Keep both candidate targets under review. The code alone cannot establish one specific site or two simultaneous metastases. |

The structured example assumes documented EHR coverage (type 32817) and laboratory provenance (32856). Unknown demographics use zero. This demo cannot decide clinical onset, registry eligibility or correction precedence yet.

### Vocabulary cache

For one-time online setup, save the public WebAPI responses from `https://atlas-demo.ohdsi.org/WebAPI/vocabulary/` under `.local/vocabulary/`. The following runs in a subshell and stops if the cache directory already exists. The offline check rejects release drift. Review a new snapshot separately before updating examples.

```sh
(
  set -e
  mkdir .local/vocabulary
  base=https://atlas-demo.ohdsi.org/WebAPI/vocabulary
  for endpoint in vocabularies concept/3003785 concept/8842 concept/32817 concept/32856 search/94381002 search/C78.7 search/32592
  do
    curl -fsSL "$base/$endpoint" -o ".local/vocabulary/${endpoint##*/}.json"
  done
  for id in 198700 35206332
  do
    curl -fsSL "$base/concept/$id/related" -o ".local/vocabulary/$id-related.json"
  done
)
```

### Held-out report lock

[Three public GDC file accessions and checksums](holdout.sha256) were frozen before reading the reports. From the repository root, run `(cd .local/holdout && shasum -a 256 -c ../../docs/holdout.sha256)`. Only file format and hashes were inspected. The documents are excluded from Git. Hashes identify the downloaded public files, not private clinical identifiers.

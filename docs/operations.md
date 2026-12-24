# Runtime, memory, template drift and cost

Start with the recorded synthetic outputs: [benchmark-v1.json](../examples/benchmark-v1.json),
[drift-v2.json](../examples/drift-v2.json) (post-repair; pre-repair snapshot preserved in
[drift-v1.json](../examples/drift-v1.json)) and [capacity-v1.json](../examples/capacity-v1.json).
All measurements below use synthetic inputs only on Apple M2 (8 cores, 16 GiB RAM,
arm64, Python 3.12.6, Poppler 26.09.0, Tesseract 5.5.1). No real patient files,
OCR transcripts or private traces appear in these runs.

## Cold vs. warm time, CPU, throughput and process-tree memory

These are historical Day 4 measurements. The two rows labeled `end_to_end_*`
in the saved file are **composite workloads**. Current CLI names are
`composite_rules` and `composite_hybrid`. Each pass runs OCR on one lab crop,
processes 12 short clinical inputs, measures one synthetic segmentation and
publishes two releases from a separate frozen journey. Publication does
not consume the preceding extraction outputs. The timing cannot establish
patient-level latency. The capacity reader accepts either naming convention.

Five warm passes give descriptive percentiles only. On these short clinical
inputs the hybrid took about 51 times as long per document as rules alone,
with identical linked-fact scores. The workload provides no basis for a
hospital tail-latency target or a general model ranking.

The [benchmark runner](../src/clinical_evidence/evaluation/benchmark.py) executes each
workload in an isolated child Python process. Cold runs measure full process
launch, imports, model loading and one pass. Warm runs execute one unmeasured
warmup pass and five timed passes inside the same worker. A background thread
samples live RSS across the worker and all live descendants (`pdftoppm` and
`tesseract`) every 10 ms via `libproc` on macOS (or `/proc` on Linux). We also
report the sum of self and child peak RSS. The recorded field
`rusage_upper_bound_bytes` assumes sequential children. It cannot bound the
memory of arbitrary concurrent process trees. All seven
workloads stayed far below the **6 GiB** default target.

| Workload (items/iter) | Cold wall | Warm mean (p95) | Speedup | Warm CPU cores | Warm throughput | Live tree peak RSS | `rusage` upper bound | Headroom vs. 6 GiB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `clinical_rules` (12 docs) | 0.108 s | 0.0027 s (0.0029 s) | 39.4× | 1.00 | 262,173 docs/min | 38.6 MiB | 38.6 MiB | 5.962 GiB |
| `clinical_hybrid` (12 docs) | 2.930 s | 0.140 s (0.141 s) | 20.9× | 1.02 | 5,135 docs/min | 526.6 MiB | 526.6 MiB | 5.486 GiB |
| `ocr_rules` (1 page) | 0.277 s | 0.164 s (0.164 s) | 1.69× | 1.01 | 366.5 pages/min | 78.1 MiB | 78.9 MiB | 5.923 GiB |
| `ocr_hybrid` (1 page) | 2.405 s | 0.186 s (0.186 s) | 12.96× | 1.00 | 323.4 pages/min | 552.8 MiB | 553.8 MiB | 5.459 GiB |
| `reconcile_publish` (2 rel) | 0.422 s | 0.239 s (0.241 s) | 1.76× | 1.05 | 501.1 rel/min | 91.3 MiB | 91.4 MiB | 5.911 GiB |
| `end_to_end_rules` (1 batch) | 0.677 s | 0.419 s (0.422 s) | 1.62× | 1.03 | 143.1 batches/min | 144.5 MiB | 145.8 MiB | 5.858 GiB |
| `end_to_end_hybrid` (1 batch) | 2.898 s | 0.575 s (0.576 s) | 5.04× | 1.03 | 104.4 batches/min | 607.8 MiB | 609.2 MiB | 5.405 GiB |

* **What dominates cold start.** Importing PyTorch/Transformers and loading the
  pinned DistilBERT checkpoint accounts for ~2.3–2.8 s of cold wall time and
  ~490 MiB of resident memory. Keeping one warm worker amortizes model loading
  completely (20.9× faster on clinical text, 13.0× faster on OCR + hybrid).
* **Child process memory.** OCR workloads observed `max_live_processes: 2`
  (Python worker plus sequential `pdftoppm` or `tesseract` child at ~38.9 MiB
  peak RSS). Live tree peak RSS (`607.8 MiB`) and the conservative sum
  (`609.2 MiB`) agree closely, leaving 5.405 GiB below the 6 GiB cap.
* **Scope limit.** The synthetic raster PDF is a 1,500 × 300 px single-row lab
  crop. Dense full-page 300 dpi pathology scans (~2,550 × 3,300 px) require more
  OCR time per page (for context, the private H1–H3 primary run processed six
  manually cropped diagnosis regions across both variants in ~11 s end-to-end).
  The publication benchmark writes a single-patient R1→R2 DuckDB/FHIR pair;
  multi-patient cohorts scale write duration with row count.

### Reproduce the benchmark

```sh
export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false
.venv/bin/python -m clinical_evidence.evaluation.benchmark --ner .local/ner --warm-iterations 5 --out runs/benchmark.json
```

Omit `--ner` to benchmark the rules-only workloads without PyTorch. The
composite also requires NumPy and pydicom. Missing stage results stop the run.
Use the separate evaluation suite to check correctness.

## Template drift detection

The [frozen drift suite v2](../fixtures/drift/v2/protocol.md) tests six baseline
inputs (`B01–B06`) against thirteen drifted templates (`TD01–TD13`) across all
four intake surfaces under the post-repair `specimen-v3` contract: pathology
narratives, scanned lab rows, structured JSON lab payloads and tabular workbook
headers. The pre-repair [v1 suite](../fixtures/drift/v1/protocol.md) and
[drift-v1.json](../examples/drift-v1.json) remain preserved unchanged.

| Split | Cases passed | Text/OCR review rate | Pathology abstention | Linked facts / pathology doc | Schema rejection rate | Silent corruptions |
|---|---:|---:|---:|---:|---:|---:|
| Baseline (`B01–B06`) | 6/6 | 0.0% (0/4) | 0.0% (0/3) | 2.00 | 0.0% (0/2) | 0 |
| Drifted (`TD01–TD13`) | 13/13 | 100.0% (9/9) | 83.3% (5/6) | 0.17 | 100.0% (4/4) | 0 |

* **Per-case fail-safe behavior.** Spelled part delimiters (`TD01`),
  cross-organ combined resection headers (`TD02`), unmarked tabular synoptic
  blocks (`TD03`), replaced arrow delimiters (`TD04`) and blank-line header
  splits (`TD06`) routed to explicit review with zero wrong specimen links.
  `TD05` demonstrated partial containment: a valid colon resection header
  retained its primary carcinoma fact while an approximate nodal quantifier
  (`Approximately twenty-two pericolic lymph nodes...`) routed to
  `uncertain_context`. Drifted lab rows (`TD07–TD09`) triggered
  `identity_conflict`, `unknown_unit` and `ambiguous_link` with zero resolved
  numbers. Renamed JSON keys, unknown units, preliminary statuses and renamed
  workbook headers (`TD10–TD13`) were rejected before projection.
* **Batch monitor trigger.** Comparing the drifted batch against the baseline in
  [drift.py](../src/clinical_evidence/evaluation/drift.py) set `drift_detected: true` and
  fired all three operational alerts (`review_rate_spike`, `extraction_yield_drop`,
  `schema_rejection_spike`) with `silent_corruption_count: 0` on both `rules`
  and `hybrid`.

Silent corruption is measurable on labeled examples. The guard checks for
lost reviews even when supported facts survive, surplus or duplicated facts,
unreviewed omissions and wrong OCR results. Unlabeled batch telemetry reports
an unknown corruption count (`null`). Changes in review rate, extraction
yield and schema rejection rate can prompt investigation on their own.

### Reproduce the drift suite

```sh
(cd fixtures/drift/v2 && shasum -a 256 -c SHA256SUMS)
HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false \
  .venv/bin/python -m clinical_evidence.evaluation.drift --ner .local/ner --out runs/drift.json
```

## Peak arrivals, utilization, hardware and review costs

The [capacity model](../src/clinical_evidence/evaluation/capacity.py) reads measured warm
timings and peak memory directly from `examples/benchmark-v1.json` and pairs
them with illustrative hardware and labor assumptions. The model rejects a
node if the larger of measured worker memory and reserved memory exceeds its
RAM, or one worker requires more CPU threads than available vCPUs. The
scenarios omit storage, redundancy, queueing and other hospital services.
The OCR proxy has about 1/19 the pixels of a full 300 dpi page. Actual
page time must be measured on representative scans before sizing a deployment.

* **Node profile:** 8 vCPU / 16 GiB RAM local workstation or single CPU VM,
  6 GiB worker memory cap (2 workers/node under the cap; measured RSS fits 26+
  hybrid workers or 112 rules workers in 16 GiB), 2 threads per hybrid worker
  (1 per rules worker), 70% peak utilization target.
* **Hardware cost assumptions:** $1,200/yr amortized on-prem workstation
  ($3,600 over 3 years) or $0.38/hr cloud 8 vCPU / 16 GiB CPU VM ($988/yr at
  10 h × 260 weekdays batch operation; $3,329/yr always-on).
* **Review cost assumptions:** 4 min per flagged review resolution, 12 min per
  full manual abstraction without pipeline assistance, $65/hr fully loaded
  clinical abstractor/registrar rate, 1,920 hours/FTE-year.
* **Arrival pattern:** 260 operating weekdays/yr, 10 clinic hours/day, 3.0×
  peak arrival burst multiplier, 2.0 diagnosis pages per scanned PDF (matching
  the H1–H3 mean of 6 cropped regions across 3 reports).

| Scenario (`hybrid` warm timings) | Docs/day (peak/hr) | Scanned % | Review rate | Nodes (peak extract util) | DuckDB writer peak util | Annual hardware (on-prem) | Annual human review (FTE) | Review share of total | Total $/doc |
|---|---:|---:|---:|---|---:|---:|---:|---:|---:|
| Single center, in-template | 250 (75/hr) | 25% | 16.7% | 1 (0.21%) | 0.004% | $1,200 | $46,956 (0.38 FTE) | 97.5% | $0.74 |
| Single center, all reports reviewed | 250 (75/hr) | 100% | 100.0% | 1 (0.77%) | 0.004% | $1,200 | $281,667 (2.26 FTE) | 99.6% | $4.35 |
| Regional network (10×) | 2,500 (750/hr) | 25% | 25.0% | 1 (2.12%) | 0.010% | $1,200 | $704,167 (5.64 FTE) | 99.8% | $1.09 |
| Backlog replay stress | 10,000 (3,000/hr) | 100% | 25.0% | 1 (30.92%) | 0.024% | $1,200 | $2,816,667 (22.57 FTE) | 99.96% | $1.08 |

* **Compute vs. review economics.** The model assigns a small cost share to CPU hardware across all
  four scenarios (even `backlog_replay_stress` stays under 31% single-worker peak
  utilization on one 8-core machine for `hybrid` and 27.3% for `rules`). Human
  review accounts for **97.5%–99.96%** of the two modeled cost categories combined.
* **Single DuckDB writer constraint.** Serializing 4 to 24 atomic releases/day
  consumes 0.48–2.87 s/day on the synthetic single-patient fixture (<0.03% peak
  utilization). Re-measure release write time before extrapolating to large
  multi-thousand-patient cohort rebuilds.
* **Review-rate sensitivity (single center, 65,000 docs/yr, $845,000/yr baseline full manual abstraction):**

| Review rate | Reviewed docs/yr | Reviewer hours/yr | FTE | Annual review cost | Total $/doc (on-prem + review) |
|---:|---:|---:|---:|---:|---:|
| 0.0% | 0 | 0.0 | 0.000 | $0 | $0.02 |
| 10.0% | 6,500 | 433.3 | 0.226 | $28,167 | $0.45 |
| 16.7% (synthetic S) | 10,836 | 722.4 | 0.376 | $46,956 | $0.74 |
| 30.0% | 19,500 | 1,300.0 | 0.677 | $84,500 | $1.32 |
| 50.0% | 32,500 | 2,166.7 | 1.128 | $140,833 | $2.19 |
| 100.0% (observed H1–H3) | 65,000 | 4,333.3 | 2.257 | $281,667 | $4.35 |

The three held-out reports all generated review flags. They do not establish
the review rate or minutes required in a hospital. If all 65,000 reports
require review, annual labor cost at $65/hour depends on time per report.

| Minutes per report | Reviewer FTE | Annual labor cost |
|---:|---:|---:|
| 4 | 2.26 | $281,667 |
| 8 | 4.51 | $563,333 |
| 12 | 6.77 | $845,000 |

These estimates use 1,920 hours per FTE. No reviewer time savings were
measured. Establishing savings requires timed abstraction with and without
assistance and an independent check for missed findings.

### Reproduce the capacity model

```sh
.venv/bin/python -m clinical_evidence.evaluation.capacity --benchmark examples/benchmark-v1.json --out runs/capacity.json
```

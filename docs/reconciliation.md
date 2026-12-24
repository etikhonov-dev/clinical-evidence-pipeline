# Why did eligibility change while the diagnosis code stayed?

The fictional registry requires a current, signed, definite positive liver
pathology interpretation for the patient with explicit colorectal origin.
The first such report became available on January 15, three days after the
biopsy. An amendment changed the interpretation of one specimen on January 18.

| Internal snapshot | A | B | Current qualifying specimens | Eligible |
|---|---|---|---|---|
| R1, January 17 | Positive | Negative | PATH-101/A | Yes |
| R2, January 18 | Insufficient | Negative | None | No |
| Stale delivery, January 19 | Insufficient | Negative | None | No |
| Alternative R2 with independent biopsy | Insufficient | Negative | PATH-202/A | Yes |

All dates here are fictional, unshifted UTC days in 2025. C78.7 remains a recorded
code under mapping review. A copied note cites the withdrawn interpretation.
Neither independently establishes the required pathology. Insufficient tissue
leaves disease unresolved. No supported input can refute disease at the patient
level, so this policy explicitly fixes `refuted` to false.

## Reproduce the decision

Run from the checkout after [setup](../README.md#run-it). The first command
verifies the frozen files. The demo needs no external services or model weights.
Omit `--out` for JSON only. Choose a fresh directory for each database.

```sh
(cd fixtures/reconciliation/v1 && shasum -a 256 -c SHA256SUMS)
uv run --no-sync python -m pytest -q tests/test_reconciliation.py
uv run --no-sync python -m clinical_evidence.demos.reconciliation_demo --out runs/reconciliation
```

Open the file read-only. This query follows the current interpretation of
both parts back to its source revision and character offsets.

```sh
uv run --no-sync python - <<'PY'
import duckdb
with duckdb.connect("runs/reconciliation/journey.duckdb", read_only=True) as db:
    db.sql("""
        select v.snapshot, v.part, v.state, e.revision, e.locator, d.eligible
        from clinical_event v
        join event_evidence l using (snapshot, event_id)
        join clinical_evidence e using (snapshot, evidence_id)
        join registry_decision d using (snapshot)
        where v.kind = 'pathology' and l.role = 'supports'
          and v.snapshot in ('R1', 'R2')
        order by v.snapshot, v.part
    """).show()
    db.sql("""
        select role, evidence_id, related
        from event_evidence
        where snapshot = 'R2' and event_id = 'SYN/PATH-101/A'
        order by role
    """).show()
PY
```

In R2, follow the citation to v1/A and its supersession to v2/A. Part B still
points to v1/B. R1 and R2 each contain eight events and nine supporting links.
The scan and structured CEA result share one event. The number of rows alone
would miss the effect of this correction.

## Walk through the implementation

1. **Freeze the question.** Inspect the [delivery recipes](../fixtures/reconciliation/v1/inputs.json),
   [handwritten answers](../fixtures/reconciliation/v1/answers.json) and
   [comparison rules](../fixtures/reconciliation/v1/protocol.md).
   The [runner](../src/clinical_evidence/demos/reconciliation_demo.py) verifies the
   manifest and Day 1 lab bytes, predicts every case, then parses the answers.
   No case IDs reach the engine. These developer-visible cases test regressions.
2. **Resolve source identity.** [select](../src/clinical_evidence/reconciliation/reconcile.py)
   accepts one trusted patient per batch. Only a unique issuer and local alias
   mapping to that patient can participate. An identity conflict or two payloads
   or metadata records for the same issuer, report and revision quarantine the
   report. Original payload bytes remain outside the snapshot. A transport
   receipt changes only replay counts. The trusted first availability determines
   visibility, even when only a retained repeat remains. The history function
   rebuilds at each relevant day to recover first qualification and lost roots.
3. **Separate claims from events.** An [evidence record](../src/clinical_evidence/reconciliation/journey.py)
   retains the claim, extractor, revision and locator. The event key is local to
   the patient and excludes the value, interpretation and revision. Pathology
   uses issuer, accession and part for one diagnostic interpretation per part.
   An administration uses its own MAR occurrence. The synthetic MAR adapter
   accepts only documented administrations. An order or plan never enters it.
4. **Reconcile measurements.** The [measurement adapters](../src/clinical_evidence/reconciliation/journey_measurements.py)
   match issuer, accession, specimen, result and analyte, then check clinical
   date, issue, revision, unit and the actual transcript via Day 2's CEA checker.
   R03 has two supporting links. R04 retains both equal-valued specimens. R05
   preserves 9.8 and 98 as withheld and contradicting claims with no accepted
   measurement. The test uses injected OCR text. R17 uses synthetic derived
   segment volumes, cross-checked against the actual CT/SEG renderer and
   measurement code when the imaging extras are installed.
5. **Replace only the named part.** The [narrative adapter](../src/clinical_evidence/reconciliation/journey_text.py)
   runs the existing rules, assertions and relation linker. It stages the entire
   chain before accepting any interpretation. A patch must name its predecessor,
   match the collection date, name existing parts and supply exactly those
   replacement interpretations. It replaces the full claim including origin.
   A broken chain, ambiguous scope or unsupported extraction withholds the
   affected report. Separate reports survive. Explicit citation metadata links
   a dependent copy to the exact historical pathology revision and part.
   A citation through another copy goes to missing_parent review regardless
   of which source sorts first.
6. **Recompute and inspect.** Registry membership follows current independent
   support. The [snapshot validator](../src/clinical_evidence/reconciliation/journey.py)
   checks links and recomputes roots. The [DuckDB writer](../src/clinical_evidence/reconciliation/journey_store.py)
   stages all four snapshots in one transaction. Join on snapshot as well as ID.
   Withheld candidates have lineage but no clinical event row. Source hashes
   and unshifted dates are restricted. This internal database is separate from
   the shifted OMOP and FHIR release process.

## Where the boundary is

The [tests](../tests/test_reconciliation.py) cover all 18 cases, five shuffles,
corrupt inputs, multiple corrections, provenance damage and read-back.
The adapter assumes trusted synthetic identifiers, statuses, copy links and
amendment scopes. It supports one initial final report and a linear chain
of explicit patches. A preliminary report or branching chain goes to review.
Non-pathology inputs currently support a single version. The text adapter
handles the narrow journey vocabulary and withholds complex reports.
Independent accessions require trusted assignment. No similarity-based
matching, real patient linkage, automatic copy detection or clinical validation
is claimed. Rebuilding every cutoff favors inspectability on this small case.


## Adversarial checks after the freeze

The registry adapter accepts an optional final diagnosis heading and one
complete, lettered liver or colon biopsy interpretation per line. Each printed
part must have exactly one corresponding interpreted claim. Extra diagnostic
sentences, withdrawals, unrecognized parts or conflicting scopes put that
report into review. Text offsets still refer to the unchanged source. This
deliberately trades coverage for safety in the narrow registry demonstration.
The general extraction engine can still surface mentions for manual review.
The patient journey withholds family findings. A double modifier such as
“possible metastatic” and a measured lesion with ambiguous linkage also
require review. Count these abstentions explicitly in evaluation.

A quarantine preserves the earlier internal qualification history. The
current publication contract excludes quarantined reports. Supporting them
would require carrying the historical witness into the shifted audit and
checking it independently of current evidence links.

Structured inputs reject duplicate JSON keys at every level. The CEA adapter
checks unsigned decimal tokens before conversion, with up to nine whole digits
and three fractional digits. Exponents, signed zero and excess precision cause
a local review. A failed result cannot take an unrelated MAR entry with it.

The internal first_support table keeps the first observed UTC day per
qualifying event. A later quarantine retains that historical witness.
For accepted reports every amended part needs the preceding interpretation
and its exact supersession link. A replacement available on the original day
gives the old interpretation no interval of daily eligibility. The store
validates the full history before opening a file.

```sh
uv run --no-sync pytest -q tests/test_pathology_guard.py tests/test_measurement_guard.py tests/test_history_guard.py
```

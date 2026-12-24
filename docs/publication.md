# Follow a correction into both exports

Both releases have one measurement, one drug exposure, zero OMOP condition
occurrences and seven FHIR resources. **Only R1 qualifies.** A row-count
dashboard would miss the correction. The pathology interpretation and its
supporting revision show why the decision changed.

| Shifted patient day | R1 | R2 |
|---|---|---|
| Jan 11, 2025 | Serum CEA 9.8 ng/mL, two supporting records | Same |
| Jan 17 | One documented oxaliplatin administration | Same |
| Jan 19 | Liver biopsy collected, parts A and B | Same |
| Jan 22 | Signed A positive with colorectal origin, B negative. First qualified | First qualification retained in history |
| Jan 23 | Independent C78.7 recorded, mapping review | Same |
| Jan 25 | Outside R1 coverage | A amended to insufficient tissue. B still negative from v1 |
| Registry | One qualifying specimen | No current support, disease unresolved |

## 1. Run the demonstration

From the checkout after [setup](../README.md#run-it), use a fresh destination.
The first command verifies the freeze. The second runs the 20 cases in
temporary directories and then publishes R1 and R2 locally.

```sh
(cd fixtures/publication/v1 && shasum -a 256 -c SHA256SUMS)
uv run --no-sync python -m clinical_evidence.demos.publication_demo --out runs/publication
```

Omit `--out` for the regression suite alone. With the
[Day 1 CLI and package cache](setup-and-provenance.md#verify-the-local-checks), add
`--hl7 .local` to a run with a fresh `--out`. Override `JAVA21` with an
absolute Java 21 path outside the tested Homebrew setup. This makes the
pinned HL7 validator an additional mandatory gate on both demo releases.
HTTP and external terminology are disabled. The baseline uses the Python
R4 parser and local semantic checks and records `hl7: not_run`.
The external run had four warnings per bundle, three missing observation
performers and one unavailable UCUM terminology check. No performers were
invented. Local checks separately require the reviewed UCUM code.

The [inputs](../fixtures/publication/v1/inputs.json),
[expected outcomes](../fixtures/publication/v1/answers.json) and
[protocol](../fixtures/publication/v1/protocol.md) were frozen before the
writers. The [harness](../src/clinical_evidence/demos/publication_demo.py) hashes
the inputs and answer bytes, collects all predictions and only then parses
answers. These are visible regression cases. They cannot estimate clinical
accuracy.

## 2. Inspect a pinned release

A reader resolves CURRENT once, verifies its manifest and artifacts, then
uses the returned directory for both formats. This query traces the two
parts to their exact current observation, owning report and evidence.

```sh
uv run --no-sync python - <<'PY'
import json
from pathlib import Path
import duckdb
from clinical_evidence.publication.publication.publication import current

release = current(Path("runs/publication"))
bundle = json.loads((release / "bundle.json").read_bytes())
resources = {x["fullUrl"]: x["resource"] for x in bundle["entry"]}
with duckdb.connect(release / "clinical.duckdb", read_only=True) as db:
    db.sql("select * from audit.registry_decision").show()
    rows = db.sql("""
        select part, state, revision, locator, target, report
        from audit.clinical_event
        join audit.event_evidence using (event_id)
        join audit.evidence using (evidence_id)
        join audit.projection using (event_id)
        where kind='pathology' and role='supports' and format='fhir'
        order by part
    """).fetchall()
    for part, state, revision, locator, target, report in rows:
        base = "https://example.invalid/fhir/"
        observation = resources[base + target]
        assert {"reference": base + target} in resources[base + report]["result"]
        print(release.name, part, state, revision, locator, observation["status"])
    db.sql("""
        select event_id, evidence_id, role, related
        from audit.event_evidence where event_id='e8' order by role
    """).show()
PY
```

Expect A to show insufficient, revision 2, chars/73/82, amended.
B shows negative, revision 1, chars/124/133, final. The dependent copy
still points to the original A claim, which points to its replacement.
Historical positives remain traceable in the audit schema. Filtering
`role='supports'` selects current evidence. Withheld claims can have
an event key without an accepted event. Never count them as current facts.

## 3. Understand the split

The [planner](../src/clinical_evidence/publication/release.py) accepts only exact
synthetic deliveries from the pinned reconciliation inventory. It rebuilds
[history](reconciliation.md), clips coverage at the inclusive source cutoff,
then shifts clinical, issue, availability, coverage and first qualification
days once. Birth year stays year-only. Build time uses actual UTC.
A small assigned ID crosswalk is scoped to this fictional cohort.
The two exporters never need the private source keys or dates.

| Evidence | OMOP CDM 5.4 | FHIR R4 collection |
|---|---|---|
| Demographics and coverage | PERSON, unknown demographic concepts 0, OBSERVATION_PERIOD type 32817 | Patient, birth year 1961 |
| Serum CEA | MEASUREMENT 3003785, unit 8842, type 32856 | Final Observation, LOINC 2039-6, UCUM ng/mL |
| Completed MAR occurrence | DRUG_EXPOSURE 1318011, type 32818, same-day end by local convention | MedicationAdministration, completed, RxNorm 32592 |
| Recorded C78.7 | Review both Measurement modifier targets, zero CONDITION_OCCURRENCE rows | Condition with ICD-10-CM and recordedDate, no inferred onset or verification |
| Liver pathology | Audit only pending a reviewed mapping | One DiagnosticReport per accession references one current Observation per part |
| Uncertain findings, SEG and treatment plan | Retained in lineage, plan excluded from administration | Same policy |

A day cannot supply a precise issue instant. The audit keeps the day and the
[FHIR report](https://hl7.org/fhir/R4/diagnosticreport.html) omits issued.
Pathology descriptions are controlled text. The report keeps its ID and
references across amendments. An independent positive report has its own ID
and preserves eligibility. No dose, route, new diagnosis or refutation is inferred.

Use [the schema check](../scripts/check_schema.py) with the pinned OHDSI DDL
to compare 85 columns across five CDM tables. These are a subset of the CDM.
The separate audit schema records events, evidence, links, mapping decisions,
reviews, both projection dispositions and registry state. See the
[reviewed vocabulary](setup-and-provenance.md#terminology-decisions) and
[OHDSI drug provenance types](https://ohdsi.github.io/ETL-LambdaBuilder/JMDC/JMDC_Drug_Exposure.html).
For an existing Day 1 cache, add the public type response before requiring
the expanded check. The live vocabulary versions matched the Day 1 cache
including Type Concept 20221030. The verified response for 32818 has SHA-256
`96a002b51504208d97f826cfb0a91ef9ada105728c24d74ff7ca0e6b1a183c60`.
Keep the cache local. The expanded check requires a valid standard Type Concept
named EHR administration record.

```sh
uv run --no-sync python scripts/check_schema.py .local/pinned.sql
curl -fsSL https://atlas-demo.ohdsi.org/WebAPI/vocabulary/concept/32818 -o .local/vocabulary/32818.json
uv run --no-sync python scripts/check_mappings.py .local/vocabulary --publication
```

## 4. Decide whether to publish

The [writers](../src/clinical_evidence/publication/projection.py) build a fresh DuckDB
file in a transaction and serialize a bundle and shifted lineage.
[Read-back](../src/clinical_evidence/publication/release_validation.py) checks clinical
fields against the plan, including omitted fields, decimal values, units,
dates, report ownership, references and audit links. A separate check
reconstructs the permitted XHTML from validated facts for each resource.
It rejects a stale diagnosis or an added identifier even if the writer would
reproduce the same damaged narrative. Exact field lists restrict the bundle,
entries and resources. Canonical bytes also catch appended content and
duplicate keys. This is a closed synthetic privacy boundary. It assumes
trusted code and local storage. It cannot certify arbitrary databases or PHI.

The [independent audit](../src/clinical_evidence/publication/release_audit.py) replays
the submitted deliveries to check the plan, including source revisions and
locators. It checks birth year and shifted coverage against the pinned lab
fixture, which also supplies registration data for batches without a CEA.
Coverage stops at the earlier of the source cutoff and coverage end.
The audit requires every review, mapping and format decision, even for
events withheld from both exports. FHIR read-back independently requires a
collection and rejects inferred verification, onset, issue instant or dose.
The audit compares all seven persisted audit tables without using the
writer’s row generator. A full join tests event support in both directions.
A separate SQL policy reads signed pathology claims, excludes dependent
copies and recomputes current and lost eligibility. A planner that omits an
entire amendment fails the source comparison even if its outputs agree.
Replay adds work and shares the extraction engine. These checks cannot
independently establish NLP accuracy.

The DuckDB check compares catalog objects against a fresh reference database,
including comments, defaults and macros. It assumes the trusted local writer
and does not inspect arbitrary bytes for deleted data. Staging and restricted
directories must belong to the process owner with mode 0700. The publisher
sets mode 0600 on receipts and release files and rejects unsafe existing receipts.
Use a dedicated local directory with trusted parents and cooperating processes.

The [publisher](../src/clinical_evidence/publication/publication.py) uses one advisory
writer lock and same-filesystem staging. It seals validated bytes with hashes,
syncs files, finalizes a new directory, then atomically replaces CURRENT.
The manifest pins code, mappings, extractor and policy versions. Source
hashes, aliases and unshifted cutoff live in the owner-only restricted
receipt referenced by a random ID. Never distribute the entire run root.
Hashes detect accidental corruption. They provide no writer authentication.

| Failure | Result and action |
|---|---|
| Bad reference, wrong unit, modified candidate, failed required CLI | No switch. Correct the cause and rebuild from the input ledger. |
| Receipt write, sync or directory rename raises before finalization | With successful cleanup the uncommitted receipt is removed and the same release ID can be retried. |
| Writer dies after finalization but before the switch | CURRENT still resolves to R1. An orphan may reserve R2. Retry with a fresh ID. Never select by directory order. |
| Missing pointer with older artifacts, corrupt active data or damaged receipt | Stop. Investigate and restore from trusted storage or rebuild in a fresh root. |
| Directory sync fails after replacement | The switch was visible. Re-read CURRENT before any retry. Power-loss durability is uncertain. |
| Valid release needs withdrawal | An operator can call `rollback(root, "R1")` for a verified ancestor under the same code and mapping pins. It rebuilds the plan, validates the artifacts and marks CURRENT as a rollback. R2 stays intact. |

CURRENT contains both the serving release and the latest committed head, with
a manifest hash for each. Only ordinary publication advances the head. Rollback
selects a verified member of that chain and sets the rollback flag when serving
an older release. An orphan cannot enter the chain by directory discovery.
Readers verify both pinned releases on rollback. A malformed pointer fails
with invalid_current. A well-formed ID outside the chain yields unknown_release.
Legacy pointers without either head field remain readable. Rebuild in a fresh root from
the complete ledger before writing with this version.

For example, after R2 corrects R1, a rollback serves R1 and retains R2 as head.
R3 must meet R2’s cutoff and include its amendment. The continuity check uses
reconciliation’s visible revisions, ignoring only the transport timestamp,
and separately counts every receipt already observed. A retained replay can
establish an original revision before the replay’s own receipt day.

After rollback, the historical decision may be stale. Use a fresh release ID
and a complete source ledger to republish. An ordinary rebuild cannot silently
drop visible deliveries or move the cutoff backwards. This demonstration
assumes a local POSIX filesystem and cooperating writers. It tests abrupt
process exit. Hardware power loss, remote object storage and distributed
coordination remain outside scope. See [publication tests](../tests/test_publication.py) and
[projection tests](../tests/test_release.py).


## 5. Exercise the failure paths

```sh
uv run --no-sync pytest -q tests/test_continuity.py tests/test_release_guard.py tests/test_release_privacy.py
```

These additional regressions leave the original 20 publication cases frozen.
They cover rollback followed by incomplete and complete rebuilds, a missing
receipt, damaged plans, rows omitted by a shared helper, and unexpected catalog
metadata. Check the pointer after a rejection to see which release survived.

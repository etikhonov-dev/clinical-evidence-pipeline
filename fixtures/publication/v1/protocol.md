# Publication v1

Developer-visible synthetic regression suite. Verify the SHA256SUMS pin and each
file before evaluation. Resolve aliases against the independently pinned
reconciliation v1 inputs. Never send case IDs, faults or answers into the
projection rules. Collect all predictions before parsing the answer file.
Each case uses a fresh publication root. Days are January 2025, UTC inclusive.
Baseline means first publish the full journey at day 17 as R1, then attempt R2.
Otherwise publish R1. The same fixture supplies demographics and coverage.

Success tuples in order: current ID, eligible, measurement count, drug exposure
count, condition occurrence count, bundle entries, diagnostic reports, sorted
part:state:status strings, supporting links, superseded links, sorted review
reasons, shifted period end. Read back committed artifacts. Require exact
equality, full clinical validation and no patient-level refutation.

Fault cases use baseline and the full day 18 journey. Mutate actual staged
artifacts before validation. Substitute RxNorm's Drug ID for the measurement
concept, break a subject reference, remove one report result, set CEA to 98,
change its unit code to mg/mL, undo its date shift, restore the historical
positive part A observation, insert LAB-234 in Patient.identifier, or remove
lineage.json. For interruption terminate a separate writer process immediately
before replacing CURRENT. For reuse attempt to write R2 under R1's ID.
Failure tuples are current ID, rejection class, and integrity. Require all
prior release files byte-identical and independently readable. Any unexpected
exception, skip, extra or missing case fails. Do not edit v1 to accommodate
implementation changes. Version policy changes separately.

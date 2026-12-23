# Synthetic reconciliation v1

Freeze before writing the engine. All inputs are invented and visible to developers.
These are regression checks, with no estimates of clinical accuracy. Source dates
are unshifted UTC days. Each case is isolated. Resolve delivery aliases, including
the repeat received January 19, and select visible deliveries through as_of.
First availability stays fixed on replay. The lab reference @cea denotes exact
bytes of fixtures/cea.json, pinned in inputs. Other payloads are UTF-8 bytes.
Delivery names and case IDs are harness details. Never pass them to the engine.
The crosswalk and issuer-scoped specimen, result, copy and amendment links are
trusted synthetic metadata. A source number identifies one report or occurrence.
Only final or amended pathology is signed in this interface. A scope is a list of
complete specimen diagnostic interpretations replaced by this amendment.
An empty scope means unknown. A copy identifies one upstream part explicitly.
The OCR input is an injected transcript. SEG is a fixture of two derived mL
values from the synthetic imaging baseline. No real data are linked.

Predict every case before parsing answers. Compare every field exactly, including
sorted lists with multiplicity. For display, project events to specimen/value
(CEA in ng/mL), report/part/interpretation, segmentation/segment/mL, or
source/state. Roots are current independent signed positive liver specimens with
definite patient malignancy and explicit colorectal origin. An empty set means
ineligible. Insufficiency leaves disease unresolved. Reviews contain reason codes.
C78.7 remains a recorded code under mapping review. Count supporting links,
dependent copies, superseded evidence and duplicate deliveries separately.
A conflicted result has no support. No automatic reinstatement from copies.
R18 must also have exactly equal complete snapshots under each seeded shuffle.
Score one pass per exact case out of 18. A missing output, extra event or wrong
review fails that case. No partial credit. Compare the full journey separately
with fixtures/expected.json. Never tune on held-out clinical reports.

# Template drift suite v1

Completely synthetic baseline and drifted report templates exercising all four
upstream intake surfaces: pathology narratives, scanned lab rows, structured
JSON lab payloads and tabular workbook headers.

## Invariants

1. **No silent corruption.** Every drifted template must either emit an explicit
   review reason or be rejected at schema validation before projection. Emitting
   a wrong linked fact, resolving an unsupported unit, accepting a broken schema
   or dropping a drifted report without a review/rejection counts as silent
   corruption and fails the suite.
2. **Partial-drift containment.** When one valid specimen statement coexists
   with a drifted sub-statement (`TD05`), the supported fact may survive only if
   the drifted statement explicitly routes to review.
3. **Batch drift detection.** Comparing the drifted batch summary against the
   frozen baseline summary must trigger `drift_detected: true` via explicit
   thresholds on review-rate jump, linked-fact yield drop and schema-rejection
   rate jump.
4. **Synthetic only.** No real clinical text, OCR transcript or identifier
   appears in this fixture.

# Post-holdout reserve repair suite v1

Twenty-four invented synthetic pathology cases (`RPR01–RPR24`) frozen before
implementing targeted post-holdout repairs in the optional Day 4 reserve. These
cases remain strictly separate from the 76 frozen synthetic evaluation cases
(`fixtures/evaluation/v1`), the pre-holdout development and readiness suites
(`fixtures/development/v1`, `fixtures/readiness/v1`), and the immutable locked
primary held-out evaluation (`.local/evaluation-v1/primary/`).

## Scope

1. **RPR01–RPR08 — Specimen-header coverage.** Coordinated same-organ bowel
   subsites (`cecum`, `hepatic flexure`, `splenic flexure`, `rectosigmoid
   junction`) with benign surgical attachments (`terminal ileum`, `appendix`),
   and unambiguous colorectal or hepatic surgical procedure headings
   (`hemicolectomy`, `low anterior resection`, `sigmoidectomy`, `partial
   hepatectomy`, `right hepatic lobectomy`, `wedge resection`).
2. **RPR09–RPR16 — Spelled-out nodal counts and local cancer synonyms.**
   Spelled-out counts `21–99` (hyphenated or space-separated), anatomical
   regional node modifiers (`pericolic`, `mesenteric`, `ileocolic`), single-count
   negative nodal totals, and `tumor` / `malignancy` in pathology margin and
   nodal status phrases.
3. **RPR17–RPR24 — Safety boundaries.** Cross-organ coordination (`cecum and
   liver`), standalone attachment tissue (`terminal ileum and appendix`),
   unsupported organs (`gallbladder`), unqualified `lobectomy`, organ-procedure
   mismatches, disjunction (`or`), approximate quantifiers (`over twenty-two`),
   and invalid ratios (`24 of 21`) must continue routing to explicit review with
   zero false definite calls.

## Privacy

Synthetic only. No real report text, OCR transcript, or identifier appears in
this fixture.

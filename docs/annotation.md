# Pathology reference protocol · v1

**Question.** Given the diagnosis section of a scanned report, can OCR and extraction recover the finding, its specimen and the report's assertion together? A single reader labels the original images before seeing holdout predictions. This is a small engineering reference, with no clinical adjudication.

## Start the worksheet

From the checkout root after [local setup](day1.md#prerequisites), use Python with Tk 8.6 and Poppler. No Tesseract, model, server or network is needed for review. Work privately, without screen sharing. Keep page images, labels and any review notes local.

```sh
.venv/bin/python scripts/annotate.py check
.venv/bin/python scripts/annotate.py review
```

The [development PDF](day1.md#inputs-and-provenance) is already known. Use it to learn the workflow. The [holdout pins](holdout.sha256) are in worksheet order. If reproducing locally, save each open GDC file from `https://api.gdc.cancer.gov/data/<UUID>` as `.local/holdout/<UUID>.pdf`. The UUID is the filename without its extension. Never substitute a different report to improve coverage.

| Order | Pages | Use |
|---|---:|---|
| DEV | 1 | Practice, then development only. Day 1 already ran OCR here. |
| H1 | 4 | Independent report, no predictions before lock |
| H2 | 5 | Independent report, same protocol |
| H3 | 2 | Independent report, same protocol |

## First pass · locate the section

1. Read the original pages in order. **Fit / Zoom** switches scale. Use the scrollbars when zoomed. A render warning calls for comparison with the local original. Stop if a page renders incorrectly.
2. Select the **first final diagnosis** section, including a heading such as *Final pathologic diagnosis* or *Final surgical pathology diagnosis*. If there is no final heading anywhere, use the first standalone *Diagnosis* or *Pathologic diagnosis* section. Exclude clinical history, preoperative diagnoses, gross and microscopic descriptions, comments, separate synoptic sections, addenda and signatures. Skip contents pages. Stop at the next main heading or end of the report.
3. In fit view, drag one rectangle per relevant page. Include the heading, part labels and complete diagnostic lines. Include continuations on later pages. Avoid headers, footers and identifiers. Redraw to replace a box. A green border confirms selection. Page coordinates are normalized to 0–1000 from top left. A box defines the evaluation region and offers no privacy guarantee.

## Second pass · one row per distinct assertion

Add each fact on the page containing its result. Read the whole part before labeling a line. Use only explicit statements in the selected section. Never fill gaps from the cohort, another report or the synthetic journey.

| Choice | How to decide |
|---|---|
| Printed part | Use the printed specimen letter A–Z or number 1–26. Use `unmarked` for no part label. Never create letters from order. An unsupported or ambiguous part uses `unmarked` with `reviewer_unclear`. |
| Specimen | Use the parent specimen for that part. Colon, sigmoid, rectum and colorectal resection map to `bowel`. Use `liver`, `node` or `margin` when the part itself is that tissue. Use `other` for a known different site, `unspecified` for no stated site. A node count under a bowel resection belongs to that bowel part. |
| Finding | `carcinoma` covers explicit carcinoma including adenocarcinoma in the specimen. Use `nodal_spread` for carcinoma involvement of lymph nodes and `margin_involvement` for involvement of margins by carcinoma. Use only the specific finding for a margin or node statement. Exclude dysplasia, grade, stage, sizes, marker results, history and plans. |
| Assertion | `present` for definite involvement, `absent` for explicit absence, `uncertain` for hedges such as “suspicious for” or “cannot exclude”, `insufficient` for expressly inadequate material for this finding. `reviewer_unclear` means the reader cannot reliably assign the fact, for example because a critical word is illegible. |

**Practice on invented text.** “A. Sigmoid resection. Adenocarcinoma. Margins free of carcinoma. Zero of eight nodes involved. B. Liver biopsy. Cannot exclude carcinoma.”

| Part | Specimen | Finding | Assertion |
|---|---|---|---|
| A | bowel | carcinoma | present |
| A | bowel | margin_involvement | absent |
| A | bowel | nodal_spread | absent |
| B | liver | carcinoma | uncertain |

Count repeated statements once per tuple, even across pages. Keep different parts separate. For a node group, any explicitly involved node makes the group present, zero of a positive total makes it absent, and no nodes examined supplies no result. For several margins within one part, any involved margin makes the group present. Use absent only when all described margins are clear. A genuine unresolved contradiction gets `reviewer_unclear`. Missing mention gives no row. A negative margin never negates the tumor.

## Finish, verify and keep private

Set a status for each report. Choose `labeled` for a selected section with facts, `no_target` for a readable selected section without targets, `no_section` if no eligible section exists, or `unreadable` if the section cannot be reliably reviewed at all. The last two have no boxes or facts. Report these exclusions. Do not silently drop difficult pages. A readable section with some uncertain rows remains labeled.

Changes save under the ignored `.local/annotation-v1/`. Closing and reopening resumes the draft. Recheck every report, especially negatives and part boundaries. Edits return a report to draft. **Review and freeze all four** asks for confirmation that review preceded holdout predictions. Then run

```sh
.venv/bin/python scripts/annotate.py verify
```

The tool checks pinned PDF bytes and binds the protocol, split, page counts, review timestamp and labels in a checksummed snapshot. It refuses to overwrite an existing freeze. This detects incidental drift, with no protection against a person rewriting both data and digest. Keep the private snapshot. If an error is discovered later, preserve the original score and document a separately versioned correction and its effect.

## Scoring contract

* Supply only the marked page regions to OCR. Both variants receive identical OCR. Keep reference facts separate from extraction. This measures **manually localized sections**. Automatic section discovery and whole-report performance remain untested.
* Compare sets of (report, printed part, specimen, finding, assertion). Page is an audit locator. A wrong part or assertion costs one miss and one false positive. An abstention leaves a scorable fact missed. Count abstentions separately. Include `no_target` regions in false-positive accounting.
* For `reviewer_unclear`, set aside that report/part/specimen/finding key for both variants and count excluded keys and predictions separately. A clinically uncertain assertion remains scorable. Exclude reports without readable sections from extraction denominators and show the reasons.
* Report exact counts by held-out report and pooled precision and recall with denominators. Undefined ratios stay undefined. Keep DEV and synthetic scores separate. Inspect errors against the original pixels only after scoring. Attribute errors to OCR, recognition, linkage or assertion when supported. With three held-out reports, avoid population claims. Do not retune on H1–H3.

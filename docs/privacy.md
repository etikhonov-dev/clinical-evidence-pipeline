# What if OCR misses the identifier?

The scanner sees a laboratory result. It misses the accession next to it. A text detector cannot mask a word it never received. In P10 we deliberately remove those OCR words and leave the identifying pixels intact. The policy still clears the entire nonclinical area. The remaining clinical pixels must match a separately drawn, approved row exactly.

## Reproduce the experiment

From the checkout root after [setup](setup-and-provenance.md#prerequisites), use Poppler (`pdfinfo`, `pdftoppm`, `pdftotext`) and Tesseract with English data. The default experiment needs no model weights. Inputs are synthetic. The command keeps documents in memory and prints counts, reason codes and timings.

```sh
(cd fixtures/privacy/v1 && shasum -a 256 -c SHA256SUMS)
.venv/bin/python -m clinical_evidence.demos.privacy_demo
TEST_OCR=1 .venv/bin/python -m pytest -q tests/test_privacy*.py tests/test_phi_model.py
```

All 12 dispositions matched. Seven text controls and three scans passed. The two remaining cases withheld the derivative. P11 puts an MRN inside a measurement. P12 appends an identifier after masking. A failed check ends the demonstration without publishing a file. The held-out pathology reports and the 12 clinical NLP challenges are separate.

## Follow the tests

1. **Freeze the experiment.** The [inputs](../fixtures/privacy/v1/inputs.json), [reference answers](../fixtures/privacy/v1/answers.json) and [protocol](../fixtures/privacy/v1/protocol.md) have a pinned [checksum manifest](../fixtures/privacy/v1/SHA256SUMS). The [runner](../src/clinical_evidence/demos/privacy_demo.py) hashes the bytes first and interprets the answers only after collecting predictions. The [tampering test](../tests/test_privacy_demo.py) changes each file in isolation. Hashes detect accidental drift. The cases are visible during development.
2. **Detect and transform.** [Text tests](../tests/test_privacy.py) start with original Python character intervals. The [policy](../src/clinical_evidence/privacy/privacy.py) combines issuer-provided literals and contextual English patterns. Intersecting spans take their union. Conflicting categories become [PHI] except that DOB overrides DATE. Touching spans stay separate. Known identifiers support case-insensitive bounded literals. A caller must supply alternative spellings. Unrecognized names and OCR substitutions can survive.
3. **Keep the evidence usable.** A patient's 16-character name becomes the nine-character placeholder [PATIENT]. In the offset test, the original measurement at [33, 38) maps to [26, 31). The original text stays immutable. Projection through replaced content is prohibited. Recognized measurements and any caller-supplied clinical intervals must survive exactly. The detector cannot protect clinical facts it never recognized. Use both the extraction graph and independent utility checks.
4. **Preserve linkage and time.** Two trusted (issuer, local ID) keys resolve to one predeclared synthetic identity. Unknown or conflicting mappings block processing. The demo reuses the [existing patient clock](architecture.md#which-clock-answers-the-question). January 4, 5 and 6 become January 11, 12 and 13. Only valid ISO calendar dates shift. Recognized full DOBs, ISO timestamps with a T separator and ambiguous numeric dates are masked. Only calendar-day precision is supported for shifting. Relative expressions survive. The date detector does not cover every format. In deployment, a restricted crosswalk would hold random project-specific IDs and their stable offsets, separately from the derivatives. This demonstration has no live identity service.
5. **Verify the staged text.** Compare against the plan, check independently supplied identifiers after Unicode NFKC normalization, case folding and punctuation removal, and check broad residual patterns. Only generated placeholders are exempt from the inventory. Ignore approved shifted date digits in the phone check so an adjacent measurement cannot complete a false phone number. A shifted date is allowed only at its mapped position. The runner also compares the entire output with the frozen answer at scoring. Candidate equality alone cannot detect an identifier missed by every detector. The synthetic answers never enter the transformation.
6. **Mask the raster.** The [fixture](../src/clinical_evidence/demos/privacy_fixture.py) draws a single 5 by 1 inch lab page. The [sanitizer](../src/clinical_evidence/privacy/privacy_pdf.py) checks the source digest, transcript reconstruction, full-page geometry, diagnostics and page count. It maps sensitive spans to complete words, adds 0.02 inches of padding and blocks any overlap with the clinical area. It overwrites columns [0, 660) of the 1,500 by 300 raster in white even if no identifier was detected. An unexpected pixel in the approved area blocks the derivative. The independent clean drawing contains only the fixed synthetic CEA row. This is intentionally a very narrow template.
7. **Inspect the derivative.** Build a fresh PDF from the masked grayscale pixels. Require canonical bytes, independently decompress the image with a size bound, check its stream terminator, reject unexpected PDF names, confirm page count and metadata with pdfinfo, require empty selectable text and re-OCR the output as a single line. The expected reading is `Serum CEA 9.8 ng/mL`. The [PDF tests](../tests/test_privacy_pdf.py) confirm that the original P09 contains searchable hidden text and an author. They check a one-pixel error even when the same defective writer generates both PDFs, plus tampered geometry or source, extra content and a changed decimal. This inspector only understands this writer's output. Re-OCR can repeat an earlier error.

The [privacy regressions](../tests/test_privacy_regressions.py) include missed labeled fields, composed and decomposed names, split identifiers and a writer that adds a hidden author using alternate PDF delimiters. A mask count records distinct padded word boxes. Overlapping detections of one word count once. Invalid spans and reader failures block the derivative with fixed reason codes.

## Optional offline PHI comparison

The pinned [OBI model](https://huggingface.co/obi/deid_bert_i2b2/tree/d2c629e162c16be3a8ccc6e8e4a61405dde93cc2) has a separate label vocabulary from clinical NER. For initial setup only, install the probe extra and download the six public files into a dedicated ignored directory. The [adapter](../src/clinical_evidence/privacy/phi_model.py) verifies the exact files and hashes before loading the PyTorch checkpoint with restricted weights-only loading, remote code disabled and local files only. No clinical data is sent.

```sh
uv sync --frozen --extra probes
mkdir -p .local/deid-v1
base=https://huggingface.co/obi/deid_bert_i2b2/resolve/d2c629e162c16be3a8ccc6e8e4a61405dde93cc2
for file in config.json tokenizer.json tokenizer_config.json special_tokens_map.json vocab.txt pytorch_model.bin
do
  curl -fsSL "$base/$file" --output ".local/deid-v1/$file" || break
done
HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false .venv/bin/python -m clinical_evidence.demos.privacy_demo --model .local/deid-v1
HF_HUB_OFFLINE=1 TEST_PHI_DIR="$PWD/.local/deid-v1" .venv/bin/python -m pytest -q tests/test_phi_model.py
```

The [upstream configuration](https://github.com/obi-ml-public/ehr_deidentification/blob/main/steps/forward_pass/run/i2b2/predict_i2b2.json) disables labels on continuation subtokens. The [word alignment code](https://github.com/obi-ml-public/ehr_deidentification/blob/main/src/robust_deid/sequence_tagging/dataset_builder/dataset_tokenizer.py) explains why. We project the first subtoken's label across the word, decode BILOU and keep incomplete sensitive fragments. The [decoder tests](../tests/test_phi_model.py) include a year split into two pieces. This experiment uses the fast tokenizer's word boundaries. It does not reproduce the authors' clinical pretokenization or document context. Reject input exceeding one 512-token window. A model failure stops the requested comparison.

| Detector on nine short texts | Exact matches | Missed exact matches | Extra spans | Fully covered intervals | Median per text |
|---|---:|---:|---:|---:|---:|
| Rules and known identifiers | 16 | 0 | 0 | 16/16 | 0.037 ms |
| OBI adapter | 2 | 14 | 20 | 5/16 | 37.0 ms |
| Union | 10 | 6 | 6 | 16/16 | 36.8 ms |

One M2 run with two PyTorch CPU threads. Each variant is timed once per input including detection and merging, excluding model load, OCR and verification. The model runs before the union on every input. Small timing differences between these variants are uninformative. The full command took 4.70 seconds and the process reached 726,695,936 bytes maximum RSS as reported by macOS time. These observations are descriptive. No sustained throughput or generalization estimate is implied.

Exact matching requires both the category and interval. A generic ID can protect a complete MRN while missing its exact label. Full coverage counts all sensitive characters including internal spaces, regardless of type. Extra spans include mislabeled intervals. The union recovered no additional complete intervals here. The optional model runs only in the comparison. The ten accepted derivatives use the deterministic policy. The rules were developed against these visible controls and more diverse data could change the choice.

## Boundary

Neither real reports nor arbitrary PDF layouts are approved for disclosure. Handwriting, unexpected templates, changing fonts and incomplete identifier inventories require separate review. The pathology annotation crop defines a clinical evaluation region only. Pseudonymized data remains controlled. The demo writes no patient artifacts and makes no regulatory claim. The joint OMOP/FHIR publication gate and DICOM checks are separate work.

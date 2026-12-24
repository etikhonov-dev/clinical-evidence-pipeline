# Follow a pretrained prediction into the clinical graph

The two paths read the same immutable text. The rules baseline requires no neural packages. Hybrid mode runs an independent token classifier, checks its proposals against a small clinical vocabulary, then passes supported candidates to the same resolver. A model failure stops the hybrid run.

## Reproduce the synthetic example

Use Python 3.12 and the locked environment. The first setup needs package and model access. The six [pinned checkpoint files](../src/clinical_evidence/extraction/inference.py) come from [d4data/biomedical-ner-all](https://huggingface.co/d4data/biomedical-ner-all/tree/015a4050c9ac99722e61c547aa9b4282bcbedc7f) (Apache 2.0). Skip setup if the Day 1 assets are present. Use a dedicated directory containing only these files.

```sh
uv sync --frozen --extra probes
mkdir -p .local/ner
base=https://huggingface.co/d4data/biomedical-ner-all/resolve/015a4050c9ac99722e61c547aa9b4282bcbedc7f
for name in config.json model.safetensors special_tokens_map.json tokenizer.json tokenizer_config.json vocab.txt
do
  curl -fLsS "$base/$name" -o ".local/ner/$name" || break
done
```

From the project root, run the following offline. Printing source slices is appropriate only for this invented passage. Never print real text or traces to application logs.

```sh
export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false
export TEST_NER_DIR="$PWD/.local/ner"
.venv/bin/python - <<'PY'
from pathlib import Path
from clinical_evidence.extraction.clinical import Source
from clinical_evidence.extraction.hybrid import recognize_hybrid
from clinical_evidence.extraction.inference import LocalClinicalNER
from clinical_evidence.extraction.rules import recognize

text = ("The patient has a suspected 18 mm liver metastasis, previously measuring 12 mm. "
        "Oxaliplatin is planned for next week.")
source = Source(document_id="syn-note", revision=1, origin="synthetic", kind="note",
                text_length=len(text), extractor_version="hybrid-v1")
model = LocalClinicalNER.load(Path(".local/ner"), threads=2, batch_size=4)
baseline = recognize(text, source.model_copy(update={"extractor_version": "rules-v1"}))
run = recognize_hybrid(text, source, model)
for decision in run.decisions:
    p = decision.proposal
    print(p.span.start, p.span.end, text[p.span.start:p.span.end],
          p.label, round(p.min_score, 3), decision.reason)
print("Mention counts", len(baseline.mentions), len(run.recognition.mentions))
for m in run.recognition.mentions:
    print(m.id, text[m.span.start:m.span.end], m.detectors)
print("Pending reviews", len(run.recognition.reviews))
PY
.venv/bin/python -m pytest -q tests/test_ner.py tests/test_normalization.py tests/test_inference.py tests/test_hybrid.py
```

The two tests requiring weights are opt-in via TEST_NER_DIR. The remaining tests use constructed predictions to isolate behavior from the model. The real-model tests cover batch order, a long synthetic input with three windows, the short passage and the hybrid result.

## Read the evidence

| Source slice | Model label | Result |
|---|---|---|
| 18 mm | Distance | Merge with the parsed scalar |
| liver | Biological_structure | Merge with the dictionary |
| meta | Sign_symptom | Withhold the fragment at [40, 44). The dictionary supplies metastasis at [40, 50). |
| 12 mm | Distance | Merge despite the lower score on the unit |
| Oxaliplatin | Medication | Join four pieces and merge with the dictionary |

The [rules baseline](rules.md) also supplies previously and next week. Expect seven mentions in each path, four with joint provenance and zero pending reviews. Detector agreement supplies one mention from one source. This familiar passage establishes neither a recall gain nor generalization. [Follow the assertion decisions](assertions.md) for these mentions. [Build the target graph](relations.md) with the same linker on either recognition path.

## Decisions and failure modes

1. [Decode BIO](../src/clinical_evidence/extraction/ner.py). B starts a span, I extends the same category, O closes it. Keep orphan and mismatched continuations in the restricted trace. The tokenizer supplies Python character offsets for the original source. Special tokens and padding close an open span. Only content offsets determine window edges. Gaps may contain whitespace, controls, formatting characters and nonspacing marks removed by normalization. A visible gap is an error. The [input regressions](../tests/test_input_regressions.py) check original offsets and window clipping. Minimum and mean token scores are diagnostic only.
2. [Normalize](../src/clinical_evidence/extraction/normalization.py). Account for all 43 categories. Require a supported identity matching the category. A complete neural phrase can match an existing multiword alias with inter-word hyphens, such as sigmoid-colon. This extra spelling rule is tested with constructed predictions. Any measured difference between paths includes this normalization choice. Parse dates, quantities and units in the full source so a proposed substring cannot hide an inequality or range. Context labels alone cannot establish administration or family history. Unknown identities stay in the discovery trace. There is no automatic PHI removal or coding.
3. [Run offline](../src/clinical_evidence/extraction/inference.py). Verify all six digests and the ordered 84 labels. Load once per CPU worker. The thread setting applies to the process. Each window contains up to 510 content tokens plus two special tokens. Adjacent windows overlap by 64 tokens. Withhold spans touching artificial edges. For identical surviving spans and labels, keep the vote farther from the nearest artificial edge in source characters, breaking ties by earlier window. Different proposals survive for normalization. An entity too long to fit intact can be missed. Windows retain all token votes, so memory for traces grows with input length. Supply bounded document groups.
4. [Resolve](../src/clinical_evidence/extraction/hybrid.py). Use recognize_batch with ordered (text, source) pairs to share inference across documents. Keep the matching source revision and extractor version with each result. The caller must bind the exact text. Length checks alone cannot prove identity. Use ocr=True for a selected pathology section from OCR. Page alignment is upstream. Pass both recognition.mentions and recognition.reviews to graph construction. Incompatible normalized candidates remain pending. A rejected fragment is recorded in decisions before the shared resolver sees it, so it will not appear twice in recognition.suppressed.

Keep predictions, decisions, rejected tokens, clipped spans, clinical mentions and all alignment data restricted. No model is downloaded during inference. Neither variant reads challenge answers or held-out reports.

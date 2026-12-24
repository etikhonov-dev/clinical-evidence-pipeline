"""Opt-in real Poppler and Tesseract on a synthetic, image-only document."""

import os
import subprocess

import pytest


@pytest.mark.skipif(
    os.getenv("TEST_OCR") != "1", reason="requires Poppler and English Tesseract"
)
def test_image_only_pdf_to_positioned_cea():
    from clinical_evidence.demos.ocr_demo import FULL, synthetic_pdf
    from clinical_evidence.modalities.alignment import extract_page
    from clinical_evidence.modalities.ocr import read_page

    pdf = synthetic_pdf()
    assert b"9.8" not in pdf and b"/Font" not in pdf
    assert not subprocess.run(
        ["pdftotext", "-", "-"], input=pdf, capture_output=True, check=True
    ).stdout.strip()
    a = read_page(pdf, FULL)
    result = extract_page(
        a, document_id="sim-scan", revision=1, origin="synthetic", kind="ocr"
    )
    graph = result.extraction
    (target,) = [
        r.target for f in graph.facts for r in f.relations if r.kind == "HAS_RESULT"
    ]
    value = next(m for m in graph.mentions if m.id == target)
    assert a.text[value.span.start : value.span.end] == "9.8 ng/mL"
    assert len(value.span.boxes) == 2
    assert 0 < value.span.boxes[0].right < value.span.boxes[1].left < 1000


def test_dev_projection_uses_only_regions_and_checks_integrity(tmp_path, monkeypatch):
    from clinical_evidence.demos import ocr_demo
    from clinical_evidence.evaluation.annotation import encode, sha
    from clinical_evidence.extraction.clinical import OCRBox

    pdf = b"%PDF-invented"
    monkeypatch.setattr(ocr_demo, "DEV_SHA", sha(pdf))
    fake = {
        "protocol_sha256": "arbitrary",
        "study": {
            "reports": {
                "DEV": {
                    "regions": [{"page": 1, "box": [10, 20, 30, 40]}],
                    "facts": ["secret"],
                },
                "H1": {},
            }
        },
    }
    frozen = tmp_path / "frozen.json"
    frozen.write_bytes(encode(dict(fake, sha256=sha(encode(fake)))))
    assert ocr_demo.dev_region(frozen, pdf) == OCRBox(
        page=1, left=10, top=20, right=30, bottom=40
    )
    with pytest.raises(ValueError):
        ocr_demo.dev_region(frozen, pdf + b"!")
    frozen.write_bytes(frozen.read_bytes().replace(b"secret", b"private"))
    with pytest.raises(ValueError):
        ocr_demo.dev_region(frozen, pdf)


@pytest.mark.skipif(
    os.getenv("TEST_OCR") != "1", reason="requires Poppler and English Tesseract"
)
def test_real_synthetic_accept_and_injected_conflict(capsys):
    from clinical_evidence.demos import ocr_demo

    ocr_demo.demo()
    out = capsys.readouterr().out
    assert "9.8 ng/mL" in out and "value_conflict" in out and "LAB-234" not in out


@pytest.mark.skipif(
    os.getenv("TEST_OCR") != "1" or not os.getenv("TEST_NER_DIR"),
    reason="requires English OCR and local NER",
)
def test_real_hybrid_alignment():
    from pathlib import Path

    from clinical_evidence.demos.ocr_demo import FULL, synthetic_pdf
    from clinical_evidence.extraction.inference import LocalClinicalNER
    from clinical_evidence.modalities.numeric import StructuredCEA, compare_cea
    from clinical_evidence.modalities.ocr import read_page

    model = LocalClinicalNER.load(Path(os.environ["TEST_NER_DIR"]))
    a = read_page(synthetic_pdf(), FULL)
    row = StructuredCEA(
        accession="LAB-234", test="Serum CEA", value="9.8", unit="ng/mL"
    )
    check = compare_cea(
        a,
        row,
        model=model,
        trusted_pair=True,
        document_id="sim",
        revision=1,
        origin="synthetic",
    )
    assert check.review is None
    assert all(m.span.boxes for m in check.linked.extraction.mentions)

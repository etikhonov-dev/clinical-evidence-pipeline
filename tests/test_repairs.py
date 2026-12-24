"""Post-holdout reserve repair regressions, separate from locked primary H1-H3."""

import json
import os
from hashlib import sha256
from pathlib import Path

import pytest

from clinical_evidence.evaluation.evaluation_adapter import FIELDS, predict

FOLDER = Path(__file__).resolve().parents[1] / "fixtures/repairs/v1"
CASES = json.loads((FOLDER / "cases.json").read_bytes())


def test_repairs_freeze():
    digest = sha256((FOLDER / "cases.json").read_bytes()).hexdigest()
    assert digest == "3fb80467ad52f24d429d885412fb5e86ed3bb9e28eeb5da1468c9fa91493d560"
    assert (FOLDER / "SHA256SUMS").read_text() == f"{digest}  cases.json\n"
    assert [c["id"] for c in CASES] == [f"RPR{i:02}" for i in range(1, 25)]


def check_case(case, model=None):
    out, trace = predict("pathology", case["text"], model=model)
    assert sorted([[f[k] for k in FIELDS] for f in out["facts"]]) == sorted(
        case["facts"]
    )
    errors = {r["reason"] for r in trace["graph"]["reviews"]}
    assert errors == ({case["review"]} if case["review"] else set())


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_repairs(case):
    check_case(case)


def test_hepatic_flexure_never_emits_liver_anatomy():
    out, trace = predict(
        "pathology", "A. Hepatic flexure, right hemicolectomy: Invasive adenocarcinoma."
    )
    assert out["facts"] == [
        {
            "part": "A",
            "specimen": "bowel",
            "finding": "carcinoma",
            "assertion": "present",
        }
    ]
    sites = [
        m["entity"]["site"]
        for m in trace["graph"]["mentions"]
        if m["entity"]["kind"] == "ANATOMY"
    ]
    assert "liver" not in sites
    assert "colon" in sites


@pytest.mark.parametrize(
    ("phrase", "state"),
    [
        ("Twenty one pericolic lymph nodes are negative for carcinoma.", "absent"),
        ("Ninety-nine regional lymph nodes, negative for carcinoma.", "absent"),
        ("Three of forty-two mesenteric lymph nodes positive for tumor.", "present"),
        ("Zero of fifty lymph nodes involved by malignancy.", "absent"),
        ("Tumor involves the margin.", "present"),
    ],
)
def test_spelled_counts_and_margin_nodal_synonyms(phrase, state):
    out, trace = predict("pathology", "A. Right hemicolectomy: " + phrase)
    assert [(f["assertion"],) for f in out["facts"]] == [(state,)]
    assert not trace["graph"]["reviews"]


@pytest.mark.parametrize(
    "phrase",
    [
        "Approximately thirty pericolic lymph nodes are negative for carcinoma.",
        "More than twenty-four lymph nodes are negative for carcinoma.",
        "One hundred and two lymph nodes are negative for carcinoma.",
        "0 lymph nodes are negative for carcinoma.",
        "2 of 24 pericolic lymph nodes are negative for carcinoma.",
    ],
)
def test_approximate_and_invalid_nodal_counts_route_to_review(phrase):
    out, trace = predict("pathology", "A. Right hemicolectomy: " + phrase)
    assert out == {"facts": [], "decision": {"review": "uncertain_context"}}
    assert not trace["graph"]["facts"]


def test_inline_numbered_surgical_procedure_headers():
    text = (
        "1. Right hemicolectomy: Invasive adenocarcinoma. "
        "2. Partial hepatectomy: Negative for carcinoma."
    )
    out, trace = predict("pathology", text)
    assert [(f["part"], f["specimen"], f["assertion"]) for f in out["facts"]] == [
        ("1", "bowel", "present"),
        ("2", "liver", "absent"),
    ]
    assert not trace["graph"]["reviews"]


def test_paired_local_model_repairs():
    from clinical_evidence.extraction.inference import LocalClinicalNER

    if not (folder := os.environ.get("TEST_NER_DIR")):
        pytest.skip("set TEST_NER_DIR for the pinned local model")
    model = LocalClinicalNER.load(Path(folder))
    for case in CASES:
        check_case(case, model)


def _wide_pdf(lines: list[str]) -> bytes:
    from clinical_evidence.demos.ocr_demo import _pdf

    body = " 0 -16 Td ".join(f"({line}) Tj" for line in lines)
    raw = _pdf(
        b"/Font << /F 5 0 R >>",
        f"BT /F 10 Tf 12 72 Td {body} ET".encode("ascii"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    )
    return raw.replace(b"/MediaBox [0 0 360 72]", b"/MediaBox [0 0 612 96]")


def test_repairs_through_rendering_and_ocr():
    from clinical_evidence.demos.ocr_demo import FULL
    from clinical_evidence.evaluation.evaluation_pathology import extract
    from clinical_evidence.extraction.inference import LocalClinicalNER

    if not os.environ.get("TEST_OCR") or not (folder := os.environ.get("TEST_NER_DIR")):
        pytest.skip("set TEST_OCR and TEST_NER_DIR for paired PDF extraction")
    model = LocalClinicalNER.load(Path(folder))
    for case in CASES:
        if case["id"] not in {"RPR01", "RPR03", "RPR06", "RPR09", "RPR14", "RPR17"}:
            continue
        pdf = _wide_pdf(case["text"].splitlines())
        results, _ = extract(pdf, [FULL], model)
        expected_reviews = [case["review"]] if case["review"] else []
        for engine in ("rules", "hybrid"):
            assert results[engine]["facts"] == sorted(map(tuple, case["facts"])), (
                case["id"],
                engine,
            )
            assert sorted(set(results[engine]["reviews"])) == expected_reviews, (
                case["id"],
                engine,
            )
            assert results[engine]["failed_pages"] == 0

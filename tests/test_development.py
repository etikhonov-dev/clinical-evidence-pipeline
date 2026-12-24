"""Invented development regressions, separate from the frozen evaluation suites."""

import json
import os
from hashlib import sha256
from pathlib import Path

import pytest

from clinical_evidence.evaluation.evaluation_adapter import FIELDS, predict

FOLDER = Path(__file__).resolve().parents[1] / "fixtures/development/v1"
CASES = json.loads((FOLDER / "cases.json").read_bytes())


def test_development_freeze():
    digest = sha256((FOLDER / "cases.json").read_bytes()).hexdigest()
    assert digest == "c06c570e5e410bf337082f06dd3fa89cf597b66ec087d7b152165603fa68cdaa"
    assert (FOLDER / "SHA256SUMS").read_text() == f"{digest}  cases.json\n"
    assert [c["id"] for c in CASES] == [f"D{i:02}" for i in range(1, 25)]


def check_case(case, model=None):
    out, trace = predict("pathology", case["text"], model=model)
    assert sorted([[f[k] for k in FIELDS] for f in out["facts"]]) == sorted(
        case["facts"]
    )
    errors = {r["reason"] for r in trace["graph"]["reviews"]}
    assert errors == ({case["review"]} if case["review"] else set())


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_development(case):
    check_case(case)


@pytest.mark.parametrize(
    "text",
    [
        "Colon,\n\nresection: carcinoma.",
        "Liver biopsy margin: carcinoma.",
        "The liver biopsy was planned. Carcinoma.",
        "Resection of the colon and liver: carcinoma.",
        "A. Colon and liver biopsies: carcinoma.",
        "A. Liver biopsy and colon resection: carcinoma.",
        "Liver biopsy or colon resection: carcinoma.",
        "Liver biopsy, colon resection: carcinoma.",
        "Resection of the liver margin: carcinoma.",
        "A. Colon biopsy.\nB?. Liver biopsy: carcinoma.",
    ],
)
def test_unresolved_specimen_review(text):
    out, _ = predict("pathology", text)
    assert out == {"facts": [], "decision": {"review": "ambiguous_part"}}


@pytest.mark.parametrize(
    ("text", "span"),
    [
        ("  B. Core biopsy of the liver: carcinoma.", "B. Core biopsy of the liver"),
        (
            "  Resection of the sigmoid colon: carcinoma.",
            "Resection of the sigmoid colon",
        ),
        ("  Transverse colon,\r\n resection: carcinoma.", "Transverse colon"),
    ],
)
def test_specimen_support_stays_in_original_coordinates(text, span):
    out, trace = predict("pathology", text)
    graph = trace["graph"]
    assert out["facts"] and not graph["reviews"]
    (parent,) = [m for m in graph["mentions"] if m["entity"]["kind"] == "SPECIMEN"]
    pos = parent["span"]
    assert text[pos["start"] : pos["end"]] == span
    assert any(
        r["kind"] == "FOUND_IN_SPECIMEN" and r["target"] == parent["id"]
        for r in graph["facts"][0]["relations"]
    )


@pytest.mark.parametrize(
    ("phrase", "state"),
    [
        ("Metastasis to the regional lymph nodes.", "present"),
        ("Nodal metastases not identified.", "absent"),
        ("No metastatic carcinoma in lymph nodes.", "absent"),
        ("Lymph nodes negative for metastasis.", "absent"),
        ("No lymph-node metastases.", "absent"),
        ("No evidence of lymph node\nmetastasis.", "absent"),
        ("Possible metastasis in lymph nodes.", "uncertain"),
    ],
)
def test_one_nodal_target_with_no_leaked_generic_fact(phrase, state):
    text = "B. Colon resection: " + phrase
    out, trace = predict("pathology", text)
    assert out["facts"] == [
        {
            "part": "B",
            "specimen": "bowel",
            "finding": "nodal_spread",
            "assertion": state,
        }
    ]
    assert len(trace["graph"]["facts"]) == 1
    assert not trace["graph"]["reviews"]


@pytest.mark.parametrize(
    "phrase",
    [
        "0 of 8 lymph node metastases.",
        "0/0 nodes positive for metastasis.",
        "0 lymph node metastases.",
        "Nodal metastasis not excluded.",
    ],
)
def test_unsupported_counts_and_ambiguity_never_become_definite(phrase):
    out, trace = predict("pathology", "A. Colon biopsy: " + phrase)
    assert not trace["graph"]["facts"] and not out["facts"]
    assert out["decision"] == {"review": "uncertain_context"}


def test_nodal_composition_is_pathology_only():
    out, _ = predict("note", "No lymph node metastasis.")
    assert [row["finding"] for row in out["facts"]] == ["metastasis"]


@pytest.mark.parametrize(
    "header", ["?. Liver biopsy", "Liver biopsy", "Core biopsy of the liver"]
)
def test_mixed_or_damaged_header_stops_previous_part(header):
    out, _ = predict(
        "pathology", f"A. Colon resection: carcinoma.\n{header}: carcinoma."
    )
    assert [f["part"] for f in out["facts"]] == ["A"]
    assert out["decision"] == {"review": "ambiguous_part"}


@pytest.mark.parametrize(
    "phrase",
    [
        "absent nodal metastasis",
        "absent lymph node metastasis",
        "lymph node metastasis not found",
        "nodal metastasis: none",
    ],
)
def test_local_negative_cannot_negate_the_primary(phrase):
    out, _ = predict("pathology", "A. Colon resection: carcinoma with " + phrase + ".")
    assert [(f["finding"], f["assertion"]) for f in out["facts"]] == [
        ("carcinoma", "present"),
        ("nodal_spread", "absent"),
    ]


def test_marked_bowel_with_margin_result():
    out, _ = predict("pathology", "A. Colon, margins clear.")
    assert out["facts"] == [
        {
            "part": "A",
            "specimen": "bowel",
            "finding": "margin_involvement",
            "assertion": "absent",
        }
    ]


@pytest.mark.parametrize("count", ["0", "zero", "0 of 2", "0/0", "9/8"])
def test_unsupported_reverse_counts_never_make_a_primary(count):
    out, _ = predict(
        "pathology", f"A. Colon resection: metastatic carcinoma in {count} lymph nodes."
    )
    assert out == {"facts": [], "decision": {"review": "uncertain_context"}}


def test_paired_local_model():
    from clinical_evidence.extraction.inference import LocalClinicalNER

    if not (folder := os.environ.get("TEST_NER_DIR")):
        pytest.skip("set TEST_NER_DIR for the pinned local model")
    model = LocalClinicalNER.load(Path(folder))
    for case in CASES + REPAIRS:
        check_case(case, model)


@pytest.mark.parametrize(
    "lead", ["A. Liver biopsy", "Liver biopsy", "Core biopsy of the liver"]
)
@pytest.mark.parametrize(
    ("result", "state"),
    [
        ("negative for carcinoma.", "absent"),
        ("positive for carcinoma.", "present"),
        ("suspicious for carcinoma.", "uncertain"),
    ],
)
def test_direct_specimen_predicate(lead, result, state):
    out, _ = predict("pathology", f"{lead} {result}")
    assert [(f["specimen"], f["assertion"]) for f in out["facts"]] == [("liver", state)]


@pytest.mark.parametrize(
    ("modifier", "state"),
    [("negative", "absent"), ("possible", "uncertain"), ("suspected", "uncertain")],
)
def test_local_nodal_modifier_scope(modifier, state):
    out, _ = predict(
        "pathology", f"A. Colon resection: carcinoma with {modifier} nodal metastasis."
    )
    assert [(r["finding"], r["assertion"]) for r in out["facts"]] == [
        ("carcinoma", "present"),
        ("nodal_spread", state),
    ]


def test_numbered_specimen_is_not_a_node_count():
    out, _ = predict("pathology", "1. Colon resection demonstrates nodal metastasis.")
    assert [(r["part"], r["finding"], r["assertion"]) for r in out["facts"]] == [
        ("1", "nodal_spread", "present")
    ]


SAFETY = FOLDER.parents[1] / "readiness/v1"
REPAIRS = json.loads((SAFETY / "cases.json").read_bytes())


def test_readiness_freeze():
    digest = sha256((SAFETY / "cases.json").read_bytes()).hexdigest()
    assert digest == "65ee5e8429ff504e2e162d4a6dbc14b840c3331e1a95aa64af819968bf7f9c98"
    assert (SAFETY / "SHA256SUMS").read_text() == f"{digest}  cases.json\n"
    assert [c["id"] for c in REPAIRS] == [f"SFT{i:02}" for i in range(1, 29)]


@pytest.mark.parametrize("case", REPAIRS, ids=lambda c: c["id"])
def test_readiness(case):
    check_case(case)


@pytest.mark.parametrize("marker", ["B.", "(B) ", "B - ", "2. "])
def test_inline_marker_offsets(marker):
    text = "A. Colon resection: margins clear. " + marker + "Liver biopsy: carcinoma."
    out, trace = predict("pathology", text)
    parents = [
        m["span"]
        for m in trace["graph"]["mentions"]
        if m["entity"]["kind"] == "SPECIMEN"
    ]
    assert [text[p["start"] : p["end"]] for p in parents] == [
        "A. Colon",
        marker + "Liver",
    ]
    assert [f["part"] for f in out["facts"]] == [
        "A",
        "2" if marker.startswith("2") else "B",
    ]


@pytest.mark.parametrize(
    "phrase", ["1. Invasive carcinoma.", "2.5 cm carcinoma.", "Grade B. Carcinoma."]
)
def test_non_specimen_enumeration(phrase):
    out, _ = predict("pathology", "A. Colon resection: margins clear. " + phrase)
    assert [(r["part"], r["finding"]) for r in out["facts"]] == [
        ("A", "margin_involvement"),
        ("A", "carcinoma"),
    ]


@pytest.mark.parametrize(
    "phrase",
    [
        "9/8 nodes contain metastatic carcinoma.",
        "2 of 6 lymph nodes, all negative for carcinoma.",
        "0 of 11 nodes show no carcinoma.",
        "Lymph nodes: 2/11 negative for carcinoma.",
        "No carcinoma in 0/12 lymph nodes.",
        "Several nodes show carcinoma.",
        "Lymph nodes: 0/0 positive for metastatic carcinoma.",
    ],
)
def test_unresolved_nodal_status_consumes_cancer(phrase):
    out, trace = predict("pathology", "A. Colon resection: " + phrase)
    assert out == {"facts": [], "decision": {"review": "uncertain_context"}}
    assert not trace["graph"]["facts"]


@pytest.mark.parametrize("heading", ["Margins:", "Lymph nodes:"])
def test_heading_does_not_consume_a_new_specimen(heading):
    text = (
        "A. Colon resection: " + heading + "\nB. Liver biopsy: negative for carcinoma."
    )
    out, _ = predict("pathology", text)
    assert [(r["part"], r["finding"], r["assertion"]) for r in out["facts"]] == [
        ("B", "carcinoma", "absent")
    ]


def test_same_line_primary_and_uncertain_margin():
    out, _ = predict(
        "pathology",
        "A. Colon resection: adenocarcinoma, margins: suspicious for carcinoma.",
    )
    assert [(r["finding"], r["assertion"]) for r in out["facts"]] == [
        ("carcinoma", "present"),
        ("margin_involvement", "uncertain"),
    ]


def test_unmarked_inline_header_ends_marked_scope():
    out, _ = predict(
        "pathology", "A. Colon resection: margins clear. Liver biopsy: carcinoma."
    )
    assert [r["finding"] for r in out["facts"]] == ["margin_involvement"]
    assert out["decision"] == {"review": "ambiguous_part"}


@pytest.mark.parametrize(
    ("phrase", "target", "status"),
    [
        ("Margins: no carcinoma.", "margin_involvement", "absent"),
        ("Margins: cannot exclude carcinoma.", "margin_involvement", "uncertain"),
        ("No carcinoma in the lymph nodes.", "nodal_spread", "absent"),
        ("0/12 nodes show evidence of carcinoma.", "nodal_spread", "absent"),
        ("0 of 11 nodes show possible metastatic carcinoma.", "nodal_spread", None),
    ],
)
def test_local_status_never_replaces_primary(phrase, target, status):
    out, _ = predict("pathology", "A. Colon resection: adenocarcinoma. " + phrase)
    expected = [("carcinoma", "present")]
    if status:
        expected.append((target, status))
    else:
        assert out["decision"] == {"review": "uncertain_context"}
    assert [(r["finding"], r["assertion"]) for r in out["facts"]] == expected


def test_readiness_through_rendering_and_ocr():
    from clinical_evidence.demos.ocr_demo import FULL, _pdf
    from clinical_evidence.evaluation.evaluation_pathology import extract
    from clinical_evidence.extraction.inference import LocalClinicalNER

    if not os.environ.get("TEST_OCR") or not (folder := os.environ.get("TEST_NER_DIR")):
        pytest.skip("set TEST_OCR and TEST_NER_DIR for paired PDF extraction")
    model = LocalClinicalNER.load(Path(folder))
    for case in REPAIRS:
        if case["id"] not in {"SFT03", "SFT04", "SFT14", "SFT15", "SFT17", "SFT22"}:
            continue
        lines = case["text"].splitlines()
        body = " 0 -19 Td ".join(f"({line}) Tj" for line in lines)
        pdf = _pdf(
            b"/Font << /F 5 0 R >>",
            f"BT /F 11 Tf 10 46 Td {body} ET".encode("ascii"),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        )
        results, _ = extract(pdf, [FULL], model)
        for engine in ("rules", "hybrid"):
            assert results[engine] == {
                "facts": sorted(map(tuple, case["facts"])),
                "reviews": [],
                "failed_pages": 0,
            }, (case["id"], engine)

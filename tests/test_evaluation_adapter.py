import json

import pytest

from clinical_evidence.evaluation import evaluation_adapter as a
from clinical_evidence.evaluation.evaluation import ROOT, synthetic


def test_all_synthetic_cases_without_ids():
    folder = ROOT / "fixtures/challenges/v1"
    rows = json.loads((folder / "inputs.json").read_bytes())
    outputs = []
    for row in reversed(rows):
        key = row.pop("id")
        pred, trace = a.predict(**row)
        assert trace["graph"]["source"]["document_id"] != "S01"
        outputs.append(dict(id=key, **pred))
    result = synthetic(json.loads((folder / "answers.json").read_bytes()), outputs)
    assert result["failed"] == []
    assert result["tp"] == 13 and result["safe_reviews"] == 2


def test_unseen_text_and_no_answer_arguments():
    out, _ = a.predict("radiology", "Liver metastasis.")
    assert out["decision"] == {"active_patient_diagnosis": True}
    out, _ = a.predict(
        "radiology",
        "The segment VI liver lesion previously measured 13 mm and now measures 21 mm.",
    )
    assert out["decision"] == {"current_diameter_mm": 21}
    with pytest.raises(TypeError):
        a.predict("note", "", id="S01")


def test_specimen_and_uncertainty():
    pred, _ = a.predict(
        "pathology",
        "D. Sigmoid colon, resection: Adenocarcinoma. Zero of eight nodes involved.\nE. Liver biopsy: Cannot exclude carcinoma.",
    )
    assert pred["decision"] == {"carcinoma_positive_parts": ["D"]}
    assert {
        (f["part"], f["specimen"], f["finding"], f["assertion"]) for f in pred["facts"]
    } == {
        ("D", "bowel", "carcinoma", "present"),
        ("D", "bowel", "nodal_spread", "absent"),
        ("E", "liver", "carcinoma", "uncertain"),
    }


def test_repeated_conflicting_and_grouped():
    ca = ("A", "bowel", "carcinoma")
    node = ("A", "bowel", "nodal_spread")
    margin = ("B", "bowel", "margin_involvement")
    facts, reviews = a.collapse(
        [
            (*ca, "present"),
            (*ca, "absent"),
            (*node, "absent"),
            (*node, "present"),
            (*margin, "uncertain"),
            (*margin, "absent"),
        ]
    )
    assert facts == [(*node, "present"), (*margin, "uncertain")]
    assert reviews == ["conflicting_assertions"]
    assert a.collapse([(*ca, "present")] * 2) == ([(*ca, "present")], [])


def test_no_guess_and_no_silent_fallback():
    pred, _ = a.predict("pathology", "Carcinoma.")
    assert pred == {"facts": [], "decision": {"review": "ambiguous_part"}}

    class Broken:
        def predict_batch(self, *args):
            raise RuntimeError("unavailable")

    with pytest.raises(RuntimeError):
        a.predict("pathology", "A. Liver biopsy: Carcinoma.", model=Broken())

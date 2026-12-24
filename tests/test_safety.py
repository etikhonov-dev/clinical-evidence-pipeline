"""Day 5 synthetic regressions. These are visible examples, outside the locked score."""

import json
import os
from hashlib import sha256
from pathlib import Path

import pytest

from clinical_evidence.evaluation.evaluation_adapter import FIELDS, predict
from clinical_evidence.privacy import privacy

FOLDER = Path(__file__).resolve().parents[1] / "fixtures/safety/v1"
CASES = json.loads((FOLDER / "cases.json").read_bytes())


def test_safety_freeze():
    digest = sha256((FOLDER / "cases.json").read_bytes()).hexdigest()
    assert digest == "5c8df8a1b5c3a9df2aed7f72c34d20bba0fda0283ecc46565218868dadb1df27"
    assert (FOLDER / "SHA256SUMS").read_text() == f"{digest}  cases.json\n"


def check_pathology(case, model=None):
    out, trace = predict("pathology", case["text"], model=model)
    assert [[f[k] for k in FIELDS] for f in out["facts"]] == case["facts"], case["id"]
    reviews = {r["reason"] for r in trace["graph"]["reviews"]}
    assert reviews == ({case["review"]} if case["review"] else set()), case["id"]
    if "flexure" in case["text"]:
        sites = {m["entity"].get("site") for m in trace["graph"]["mentions"]}
        assert "colon" in sites and "liver" not in sites


@pytest.mark.parametrize("case", CASES["pathology"], ids=lambda c: c["id"])
def test_pathology_safety(case):
    check_pathology(case)


def test_paired_model_safety():
    from clinical_evidence.extraction.inference import LocalClinicalNER

    if not (folder := os.environ.get("TEST_NER_DIR")):
        pytest.skip("set TEST_NER_DIR for the pinned local model")
    model = LocalClinicalNER.load(Path(folder))
    for case in CASES["pathology"]:
        check_pathology(case, model)


@pytest.mark.parametrize("case", CASES["privacy"])
def test_privacy_safety(case):
    plan = privacy.transform(case["text"], privacy.Identity(patient="syn-001", days=7))
    if case["expected"] is None:
        with pytest.raises(privacy.Blocked, match="residual_identifier"):
            privacy.verify_text(plan, plan.text, forbidden=())
    else:
        assert privacy.verify_text(plan, plan.text, forbidden=()) == case["expected"]


def test_independent_sentinel_catches_missed_equals_label():
    text = "Patient name = Alice Example"
    missed = privacy.Transformation(text, len(text), (), ())
    with pytest.raises(privacy.Blocked, match="residual_identifier"):
        privacy.verify_text(missed, text, forbidden=())


def test_abbreviation_is_not_a_new_specimen():
    out, _ = predict("pathology", "A. Colon biopsy: No lesion. e.g. Carcinoma.")
    assert [f["part"] for f in out["facts"]] == ["A"]


def test_disagreeing_fractions_require_review_even_when_both_positive():
    out, _ = predict(
        "pathology", "A. Colon: 2 of 12 nodes positive for carcinoma (3/12)."
    )
    assert out == {"facts": [], "decision": {"review": "uncertain_context"}}


def test_incomplete_provider_replacement_fails_verification():
    plan = privacy.transform(
        "Dr. Alice Marie", privacy.Identity(patient="syn-001", days=7)
    )
    text = plan.text + " Example called"
    missed = privacy.Transformation(
        text, plan.length + len(" Example called"), plan.regions, plan.replacements
    )
    with pytest.raises(privacy.Blocked, match="residual_identifier"):
        privacy.verify_text(missed, text, forbidden=())


def test_provider_does_not_consume_a_clinical_negation():
    plan = privacy.transform(
        "Dr. Alice Example No carcinoma", privacy.Identity(patient="syn-001", days=7)
    )
    with pytest.raises(privacy.Blocked, match="residual_identifier"):
        privacy.verify_text(plan, plan.text, forbidden=())


@pytest.mark.parametrize("gap", ["—", "–", "\n\n", " / "])
def test_unusual_flexure_spacing_never_falls_back_to_liver(gap):
    text = f"A. Hepatic{gap}flexure, right hemicolectomy: Carcinoma."
    out, trace = predict("pathology", text)
    assert not any(
        m["entity"].get("site") == "liver" for m in trace["graph"]["mentions"]
    )
    if "\n\n" in gap or "/" in gap:
        assert out == {"facts": [], "decision": {"review": "ambiguous_part"}}
    else:
        assert [f["specimen"] for f in out["facts"]] == ["bowel"]

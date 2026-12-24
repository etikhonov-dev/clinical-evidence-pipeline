from decimal import Decimal

import pytest

from clinical_evidence.extraction.clinical import Measurement, Span
from clinical_evidence.extraction.ner import ModelProposal
from clinical_evidence.extraction.normalization import POLICY, normalize


def proposal(text, label, part=None):
    part = part or text
    start = text.index(part)
    return ModelProposal(
        span=Span(start=start, end=start + len(part)),
        label=label,
        min_score=0.12,
        mean_score=0.32,
    )


def one(text, label, part=None):
    return normalize(text, [proposal(text, label, part)])[0]


@pytest.mark.parametrize(
    "text,label,kind",
    [
        ("hepatic", "Biological_structure", "ANATOMY"),
        ("liver segment IV", "Biological_structure", "ANATOMY"),
        ("lymph nodes", "Biological_structure", "ANATOMY"),
        ("adenocarcinoma", "Disease_disorder", "CONDITION"),
        ("lesion", "Sign_symptom", "CONDITION"),
        ("Oxaliplatin", "Medication", "DRUG"),
        ("biopsy", "Diagnostic_procedure", "PROCEDURE"),
        ("infusion", "Therapeutic_procedure", "PROCEDURE"),
        ("CEA", "Diagnostic_procedure", "TEST"),
        ("carcinoembryonic-antigen", "Diagnostic_procedure", "TEST"),
        ("12 mm", "Distance", "MEASUREMENT"),
        ("1.80 cm", "Distance", "MEASUREMENT"),
        ("2024-02-29", "Date", "TEMPORAL"),
        ("2024", "Date", "TEMPORAL"),
        ("previously", "Time", "TEMPORAL"),
    ],
)
def test_supported(text, label, kind):
    item = one(text, label)
    assert item.reason == "supported"
    assert item.candidate.entity.kind == kind
    assert item.candidate.span == item.proposal.span
    assert item.candidate.detector == "d4data-v1"


def test_precision_and_original_position():
    item = one("CEA 9.80 ng/mL", "Lab_value", "9.80 ng/mL")
    assert item.candidate.entity == Measurement(value=Decimal("9.80"), unit="ng/mL")
    assert str(item.candidate.entity.value) == "9.80"
    assert item.candidate.span.start == 4


@pytest.mark.parametrize(
    "text,label,part,reason",
    [
        ("metastasis", "Sign_symptom", "meta", "partial_token"),
        ("pancreas", "Biological_structure", None, "unresolved"),
        ("fluorouracil", "Medication", None, "unresolved"),
        ("liver", "Medication", None, "unresolved"),
        ("liver and colon", "Biological_structure", None, "unresolved"),
        ("mother", "Family_history", None, "context"),
        ("administered", "Administration", None, "context"),
        ("white", "Color", None, "unsupported_label"),
        ("< 18 mm", "Distance", "18 mm", "invalid_value"),
        ("12 x 18 mm", "Distance", "18 mm", "invalid_value"),
        ("12 mm", "Lab_value", None, "invalid_value"),
        ("9 ng/mL", "Distance", None, "invalid_value"),
        ("CEA 98", "Lab_value", "98", "invalid_value"),
        ("2025-02-29", "Date", None, "invalid_value"),
        ("today", "Date", None, "invalid_value"),
        ("2025", "Time", None, "unresolved"),
    ],
)
def test_withheld(text, label, part, reason):
    item = one(text, label, part)
    assert item.reason == reason and item.candidate is None


def test_policy_is_explicit_and_unknown_labels_fail():
    assert len(POLICY) == 43
    with pytest.raises(ValueError, match="label"):
        one("liver", "Unknown_new_type")
    with pytest.raises(ValueError, match="outside"):
        normalize("a", [proposal("long", "Medication")])


@pytest.mark.parametrize(
    "text,label,kind",
    [
        ("sigmoid-colon", "Biological_structure", "ANATOMY"),
        ("lymph‐nodes", "Biological_structure", "ANATOMY"),
        ("carcinoembryonic‑antigen", "Diagnostic_procedure", "TEST"),
    ],
)
def test_model_can_normalize_hyphenated_multiword_aliases(text, label, kind):
    decision = one(text, label)
    assert decision.candidate.entity.kind == kind
    assert decision.candidate.span.end == len(text)


@pytest.mark.parametrize(
    "text",
    [
        "liver-colon",
        "sigmoid/colon",
        "sigmoid--colon",
        "colon-sigmoid",
        "sigmoid-\ncolon",
    ],
)
def test_hyphen_is_no_license_to_infer_a_new_alias(text):
    assert one(text, "Biological_structure").reason == "unresolved"


@pytest.mark.parametrize("gap", ["-", "\n", "‑", "-\r\n"])
def test_partial_flexure_proposal_cannot_invent_liver(gap):
    assert (
        one("Hepatic" + gap + "flexure", "Biological_structure", "Hepatic").reason
        == "unresolved"
    )

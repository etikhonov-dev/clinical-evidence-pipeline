from datetime import date

import pytest

from clinical_evidence.demos.reconciliation_demo import load_inputs
from clinical_evidence.reconciliation.reconcile import reconcile


@pytest.mark.parametrize(
    "ending",
    [
        ". Diagnosis withdrawn.",
        ". Insufficient tissue for diagnosis.",
        ". Immunostains do not support this diagnosis.",
        " was excluded.",
        " is not demonstrated.",
        " is not supported.",
        ".\nB. Liver: MALIGNANT.",
    ],
)
def test_unaccounted_text_cannot_certify_positive(ending):
    data = load_inputs()
    row = data.documents["independent"]
    altered = row.model_copy(update={"payload": row.payload[:-1] + ending.encode()})
    s = reconcile([altered], date(2025, 1, 19), data.crosswalk)
    assert not s.events and s.reviews


@pytest.mark.parametrize(
    "scope,text",
    [
        (
            ("B",),
            b"A. Liver, core biopsy: Diagnosis withdrawn.\nB. Liver, wedge biopsy: Insufficient tissue to assess for carcinoma.",
        ),
        (
            ("A",),
            b"A. Liver biopsy: Insufficient tissue to assess for carcinoma.\nB. Liver: MALIGNANT.",
        ),
    ],
)
def test_uninterpreted_part_quarantines_only_affected_report(scope, text):
    data = load_inputs()
    patch = data.documents["amend"].model_copy(
        update={"scope": scope, "payload": b"Final diagnosis\n" + text}
    )
    s = reconcile(
        [*data.select(["path", "independent"]), patch],
        date(2025, 1, 19),
        data.crosswalk,
    )
    assert s.qualifying == ("SYN/PATH-202/A",)
    assert len(s.events) == 1 and s.reviews[0].target == "SYN/PATH-101"


def test_supported_non_fixture_report_keeps_original_offsets():
    data = load_inputs()
    text = b"C. Liver biopsy: Metastatic carcinoma of colorectal origin."
    row = data.documents["path"].model_copy(update={"payload": text})
    s = reconcile([row], date(2025, 1, 19), data.crosswalk)
    assert s.eligible and not s.reviews
    _, a, b = s.evidence[0].locator.split("/")
    assert text[int(a) : int(b)] == b"carcinoma"


@pytest.mark.parametrize(
    "name,text,reason",
    [
        ("note", b"Family history of liver metastasis.", "unresolved_narrative"),
        (
            "ct",
            b"Impression: 2.4 cm liver lesion suspicious for metastasis.",
            "unresolved_narrative",
        ),
        (
            "path",
            b"A. Liver biopsy: Possible metastatic adenocarcinoma of colorectal origin.",
            "unresolved_pathology",
        ),
    ],
)
def test_unsupported_claims_do_not_become_patient_events(name, text, reason):
    data = load_inputs()
    row = data.documents[name].model_copy(update={"payload": text})
    s = reconcile([row], date(2025, 1, 18), data.crosswalk)
    assert not s.eligible and not s.events
    assert [(r.target, r.reason) for r in s.reviews] == [(row.report, reason)]

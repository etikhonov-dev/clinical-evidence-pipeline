import json
from datetime import date
from pathlib import Path

import pytest

from clinical_evidence.extraction.clinical import Span
from clinical_evidence.privacy.privacy import (
    Blocked,
    Detection,
    Identity,
    detect,
    merge,
    resolve,
    transform,
    verify_text,
)

ROOT = Path(__file__).resolve().parents[1] / "fixtures/privacy/v1"
ROWS = json.loads((ROOT / "inputs.json").read_bytes())
GOLD = json.loads((ROOT / "answers.json").read_bytes())
TEXT = [i for i, r in enumerate(ROWS) if "text" in r]
PERSON = Identity(patient="syn-001", days=7)


def hit(start, end, kind="PATIENT"):
    return Detection(
        span=Span(start=start, end=end), category=kind, detector="model-v1"
    )


@pytest.mark.parametrize("i", TEXT)
def test_exact_intervals(i):
    row = ROWS[i]
    spans = merge(detect(row["text"], row.get("known", {})), len(row["text"]))
    assert [
        [r.span.start, r.span.end, r.category, row["text"][r.span.start : r.span.end]]
        for r in spans
    ] == GOLD[i]["spans"]


def test_overlaps_never_shrink_or_depend_on_order():
    hits = (hit(0, 5), hit(2, 7, "RELATIVE"), hit(6, 9), hit(9, 10))
    a = merge(hits, 10)
    assert a == merge(hits[::-1], 10)
    assert [(r.span.start, r.span.end, r.category) for r in a] == [
        (0, 9, "PHI"),
        (9, 10, "PATIENT"),
    ]
    with pytest.raises(Blocked):
        merge(hits, 9)
    with pytest.raises(ValueError):
        hit(0, 1, "RAW_TOKEN")
    with pytest.raises(ValueError):
        hit(0, 0)


@pytest.mark.parametrize("i", TEXT)
def test_final_derivative(i):
    row, answer = ROWS[i], GOLD[i]
    text = row["text"]
    protected = ()
    if "protected" in row:
        protected = (Span(start=text.index(row["protected"]), end=len(text)),)

    def run():
        plan = transform(text, PERSON, known=row.get("known", {}), protected=protected)
        return verify_text(
            plan,
            plan.text + row.get("inject", ""),
            forbidden=tuple(
                v for values in row.get("known", {}).values() for v in values
            ),
        )

    if answer["decision"] == "quarantine":
        with pytest.raises(
            Blocked, match="clinical_overlap" if i == 10 else "artifact_changed"
        ):
            run()
    else:
        derivative = run()
        assert derivative == answer["expected"]
        assert all(
            token.casefold() not in derivative.casefold()
            for _, _, _, token in answer["spans"]
        )


def test_map_preserves_coordinates_and_rejects_partial_intersections():
    text = "Michael Anderson has a suspected 18 mm liver metastasis."
    plan = transform(text, PERSON, known={"PATIENT": ["Michael Anderson"]})
    assert plan.project(Span(start=33, end=38)) == Span(start=26, end=31)
    for start, end in ((0, 1), (15, 17), (0, 56), (50, 99)):
        with pytest.raises(Blocked):
            plan.project(Span(start=start, end=end))
    assert "Michael" not in repr(plan)
    assert "metastasis" not in repr(plan)


def test_date_linkage_across_issuers_and_releases():
    a, b = map(tuple, ROWS[3]["sources"])
    crosswalk = {
        a: PERSON,
        b: PERSON,
        ("another", a[1]): Identity(patient="syn-002", days=-2),
    }
    assert resolve(crosswalk, *a) == resolve(crosswalk, *b)
    assert resolve(crosswalk, "another", a[1]) != PERSON
    with pytest.raises(Blocked):
        resolve(crosswalk, "unknown", a[1])
    dates = ["2024-02-26", "2024-03-01"]
    shifted = [
        date.fromisoformat(transform(t, resolve(crosswalk, *alias)).text)
        for t, alias in zip(dates, (a, b))
    ]
    assert (shifted[1] - shifted[0]).days == 4
    assert transform("2025-01-01", crosswalk["another", a[1]]).text == "2024-12-30"
    assert transform("Seen 2025-02-30", PERSON).text == "Seen [DATE]"
    assert transform("DOB: 2020-06-05", PERSON).text == "DOB: [DOB]"


def test_reviewer_catches_even_missed_detection():
    candidate = transform("Contact Unlisted", PERSON)
    with pytest.raises(Blocked, match="residual"):
        verify_text(candidate, candidate.text, forbidden=("UNLISTED",))
    with pytest.raises(Blocked):
        verify_text(candidate, "", forbidden=())
    with pytest.raises(Blocked):
        transform("abc", PERSON, protected=(Span(start=0, end=4),))


def test_model_only_adds_coverage():
    text = "Unlisted and MRN: 43568"
    assert (
        transform(text, PERSON, extra=(hit(0, 8),)).text == "[PATIENT] and MRN: [MRN]"
    )
    assert (
        transform("White blood cells", PERSON, known={"PATIENT": ["Whit"]}).text
        == "White blood cells"
    )
    assert transform("DOB: 03/04/2025", PERSON).text == "DOB: [DOB]"
    assert transform("MRN-88777 a@b.com", PERSON).text == "[MRN] [EMAIL]"


def test_independent_pattern_check_on_detector_miss():
    from clinical_evidence.privacy.privacy import Transformation

    for text in (
        "Contact me at one@example.org",
        "MRN: XY78282",
        "Call 212-555-0182",
        "Date 2025-02-14",
        "Accession: LAB-123",
    ):
        missed = Transformation(text, len(text), (), ())
        with pytest.raises(Blocked, match="residual"):
            verify_text(missed, text, forbidden=())


def test_independent_inventory_ignores_formatting():
    plan = transform("Call 617 555 0142", PERSON)
    from clinical_evidence.privacy.privacy import Transformation

    staged = Transformation("Name AnDerSon,   Jo", 18, (), ())
    with pytest.raises(Blocked, match="residual"):
        verify_text(staged, staged.text, forbidden=("Anderson Jo",))
    assert verify_text(plan, plan.text, forbidden=("6175550142",)) == "Call [PHONE]"


def test_unshifted_policy_and_unlabeled_measurement_are_blocked():
    with pytest.raises(ValueError):
        Identity(patient="syn-001", days=0)
    with pytest.raises(Blocked, match="clinical_overlap"):
        transform("Patient: Jamie Example, lesion 18 mm", PERSON)


def test_multiple_replacements_keep_utf8_character_offsets():
    text = "Patient: Zoë Miles\nMRN: 89372\nCEA 9.8 ng/mL"
    a = text.index("9.8")
    plan = transform(text, PERSON)
    projected = plan.project(Span(start=a, end=len(text)))
    assert plan.text[projected.start : projected.end] == "9.8 ng/mL"
    assert transform("Accession:ABC123", PERSON).text == "Accession:[ACCESSION]"

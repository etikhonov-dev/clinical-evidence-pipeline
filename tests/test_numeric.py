"""One trusted synthetic pairing, never a global accession join."""

from decimal import Decimal

import pytest


def compare(line="Accession LAB-234 Serum CEA 9.8 ng/mL", trusted=True, **changes):
    from clinical_evidence.modalities.numeric import StructuredCEA, compare_cea

    fields = {
        "accession": "LAB-234",
        "test": "Serum CEA",
        "value": "9.8",
        "unit": "ng/mL",
    }
    row = StructuredCEA(**(fields | changes))
    return compare_cea(
        line,
        row,
        trusted_pair=trusted,
        document_id="sim",
        revision=1,
        origin="synthetic",
    )


@pytest.mark.parametrize("reading", ["9.80", "9.8", "09.800"])
def test_agreement_preserves_lexical_evidence(reading):
    result = compare(f"Accession LAB-234   Serum CEA   {reading} ng/mL")
    assert result.resolved == Decimal("9.8") and result.review is None
    assert result.observed.as_tuple() == Decimal(reading).as_tuple()
    assert result.linked.extraction.facts and result.structured.value == "9.8"


@pytest.mark.parametrize("reading", ["98", "0.98", "9.81", "0", "980000"])
def test_conflicting_readings_never_repaired(reading):
    result = compare(f"Accession LAB-234 Serum CEA {reading} ng/mL")
    assert result.review == "value_conflict" and result.resolved is None
    assert result.observed == Decimal(reading)
    assert result.structured.value == "9.8"


@pytest.mark.parametrize(
    "options,reason",
    [
        ({"trusted": False}, "identity_conflict"),
        ({"trusted": 1}, "identity_conflict"),
        ({"accession": "LAB-235"}, "identity_conflict"),
        ({"test": "Plasma CEA"}, "ambiguous_link"),
        ({"unit": "mg/mL"}, "unknown_unit"),
        ({"line": "Serum CEA 9.8 ng/mL"}, "identity_conflict"),
        ({"line": "Accession LAB-234 Plasma CEA 9.8 ng/mL"}, "ambiguous_link"),
        ({"line": "Accession LAB-234 Serum CEA 9.8"}, "unknown_unit"),
        ({"line": "Accession LAB-234 Serum CEA 9.8 mg/mL"}, "unknown_unit"),
        ({"line": "Accession LAB-234 Serum CEA 9.B ng/mL"}, "unreadable_value"),
        ({"line": "Accession LAB-234 Serum CEA 9 . 8 ng/mL"}, "unreadable_value"),
        ({"line": "Accession LAB-234 Serum CEA <9.8 ng/mL"}, "unreadable_value"),
        ({"line": "Accession LAB-234 Serum CEA 9.8 ng/mL 99 ng/mL"}, "ambiguous_link"),
        (
            {
                "line": "Accession LAB-234 Serum CEA 9.8 ng/mL\nAccession LAB-235 Serum CEA 9.8 ng/mL"
            },
            "identity_conflict",
        ),
        (
            {"line": "Accession LAB-234 Serum CEA 9.8 ng/mL\nCEA 9.8 ng/mL"},
            "ambiguous_link",
        ),
        ({"line": "Accession LAB-234 Serum CEA 9.8 ng/mL negative"}, "ambiguous_link"),
    ],
)
def test_review_does_not_authorize_measurement(options, reason):
    result = compare(**options)
    assert result.review == reason and result.resolved is None


@pytest.mark.parametrize("value", [9.8, "NaN", "-1", "1e2", "9,8", ""])
def test_structured_decimal_must_be_unambiguous(value):
    with pytest.raises(ValueError):
        compare(value=value)


def test_wrong_accession_never_in_repr():
    assert "LAB-234" not in repr(compare(accession="LAB-123"))
    assert "LAB-123" not in repr(compare(accession="LAB-123"))


def scan(monkeypatch, readings, *, warn=False, pin=None):
    from hashlib import sha256

    from clinical_evidence.extraction.clinical import OCRBox
    from clinical_evidence.modalities import numeric
    from clinical_evidence.modalities.alignment import (
        OCRPage,
        OCRWord,
        PixelBox,
        reconstruct,
    )

    pdf = b"%PDF-invented"
    region = OCRBox(page=2, left=0, top=0, right=1000, bottom=1000)
    calls = []

    def read(data, box, *, dpi):
        assert data == pdf and box == region
        calls.append(dpi)
        value, score = readings[len(calls) - 1]
        if value is None:
            raise RuntimeError("private")
        words = tuple(
            OCRWord(
                text=t,
                order=(1, 1, 1, i),
                confidence=score if i == 5 else 95,
                box=PixelBox(left=i * 100, top=1, right=i * 100 + 80, bottom=30),
            )
            for i, t in enumerate(
                f"Accession LAB-234 Serum CEA {value} ng/mL".split(), 1
            )
        )
        return reconstruct(
            OCRPage(
                page=2,
                width=1000,
                height=1000,
                words=words,
                dpi=dpi,
                render_warning=warn,
            )
        )

    monkeypatch.setattr(numeric, "read_page", read)
    row = numeric.StructuredCEA(
        accession="LAB-234", test="Serum CEA", value="9.8", unit="ng/mL"
    )
    check = numeric.verify_scan(
        pdf,
        region,
        row,
        trusted_pair=True,
        document_id="sim",
        revision=1,
        origin="synthetic",
        expected_sha256=pin or sha256(pdf).hexdigest(),
    )
    return check, calls


def test_clear_agreement_needs_no_retry(monkeypatch):
    result, calls = scan(monkeypatch, [("9.8", 95)])
    assert calls == [300] and result.resolved == Decimal("9.8") and not result.review


@pytest.mark.parametrize(
    "first,second,expected",
    [
        (("98", 99), ("9.8", 99), "value_conflict"),
        (("9.8", 52), ("98", 98), "value_conflict"),
        (("9.8", 55), ("9.8", 51), None),
        (("9.8", 54), (None, 0), "retry_failed"),
        (("98", 99), (None, 0), "value_conflict"),
        (("9.B", 99), ("9.8", 99), "unreadable_value"),
    ],
)
def test_one_bounded_retry_cannot_erase_contradictions(
    monkeypatch, first, second, expected
):
    result, calls = scan(monkeypatch, [first, second])
    assert calls == [300, 400] and result.review == expected
    assert len(result.readings) == (2 if second[0] else 1)
    assert result.resolved == (None if expected else Decimal("9.8"))
    if first[0] == "98":
        assert result.readings[0].observed == Decimal(98)


def test_render_diagnostics_hold_agreement(monkeypatch):
    result, calls = scan(monkeypatch, [("9.8", 95)], warn=True)
    assert (
        result.review == "document_warning" and not result.resolved and calls == [300]
    )


def test_wrong_revision_pin_stops_before_ocr(monkeypatch):
    with pytest.raises(ValueError, match="revision"):
        scan(monkeypatch, [], pin="0" * 64)


@pytest.mark.parametrize("bad_box", [(100, 1, 160, 20), (500, 100, 540, 130)])
def test_wrong_physical_row_or_order_blocks_correct_text(monkeypatch, bad_box):
    from clinical_evidence.modalities.alignment import PixelBox, reconstruct
    from clinical_evidence.modalities.numeric import compare_cea

    result, _ = scan(monkeypatch, [("9.8", 99)])
    reading = result.readings[0]
    page = reading.transcript.page
    l, t, r, b = bad_box
    shifted = page.words[4].model_copy(
        update={"box": PixelBox(left=l, top=t, right=r, bottom=b)}
    )
    corrupted = reconstruct(
        page.model_copy(update={"words": (*page.words[:4], shifted, page.words[5])})
    )
    check = compare_cea(
        corrupted,
        reading.structured,
        trusted_pair=True,
        document_id="sim",
        revision=1,
        origin="synthetic",
    )
    assert check.review == "ambiguous_link" and check.resolved is None

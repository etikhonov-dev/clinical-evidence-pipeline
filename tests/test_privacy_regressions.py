"""Synthetic regressions for independent text and image release checks."""

import os

import pytest

from clinical_evidence.demos.ocr_demo import FULL
from clinical_evidence.demos.privacy_fixture import (
    CLINICAL,
    image_pdf,
    pixels,
    reference,
    scan,
)
from clinical_evidence.extraction.clinical import Span
from clinical_evidence.modalities.ocr import _run, read_page
from clinical_evidence.privacy import privacy_pdf
from clinical_evidence.privacy.privacy import (
    Blocked,
    Identity,
    Transformation,
    transform,
    verify_text,
)
from clinical_evidence.privacy.privacy_pdf import sanitize, verify_pdf

PERSON = Identity(patient="syn-001", days=7)
ocr = pytest.mark.skipif(
    os.getenv("TEST_OCR") != "1", reason="requires Poppler and English OCR"
)


@pytest.mark.parametrize("suffix", [" 18 mm", " (9.8 ng/mL)", " - 2025-01-05"])
def test_shifted_date_digits_do_not_join_adjacent_numbers(suffix):
    plan = transform("Seen 2025-01-04" + suffix, PERSON)
    assert verify_text(
        plan, plan.text, forbidden=()
    ) == "Seen 2025-01-11" + suffix.replace("01-05", "01-12")


def test_shifted_dates_do_not_disable_phone_detection():
    # Simulate a missed phone detection, leaving only the approved date span.
    plan = transform("Seen 2025-01-04", PERSON)
    missed = plan.text + " 617 555 0142"
    staged = Transformation(missed, len(missed), plan.regions, plan.replacements)
    with pytest.raises(Blocked, match="residual"):
        verify_text(staged, missed, forbidden=())


@pytest.mark.parametrize(
    "name,known", [("Zoë Miles", "Zoe\u0308 Miles"), ("Zoe\u0308 Miles", "Zoë Miles")]
)
def test_inventory_checks_canonical_equivalence(name, known):
    plan = transform("Contact " + name, PERSON)
    with pytest.raises(Blocked, match="residual_identifier"):
        verify_text(plan, plan.text, forbidden=(known,))


@pytest.mark.parametrize("entry", ["", "---"])
def test_inventory_rejects_empty_folded_entry(entry):
    plan = transform("Safe", PERSON)
    with pytest.raises(Blocked, match="invalid_dictionary"):
        verify_text(plan, plan.text, forbidden=(entry,))


def test_only_generated_placeholders_are_exempt_from_inventory():
    plan = transform("Called Pat today.", PERSON, known={"PATIENT": ["Pat"]})
    assert verify_text(plan, plan.text, forbidden=("Pat",)) == "Called [PATIENT] today."
    original = transform("Called [PATIENT] today.", PERSON)
    with pytest.raises(Blocked, match="residual"):
        verify_text(original, original.text, forbidden=("Pat",))


@pytest.mark.parametrize(
    "text,category,literal,expected",
    [
        ("Michael J.Anderson", "PATIENT", "Michael J.", "[PATIENT]Anderson"),
        ("Tel(617) 555-0142", "PHONE", "(617) 555-0142", "Tel[PHONE]"),
    ],
)
def test_literal_boundaries_follow_word_characters(text, category, literal, expected):
    plan = transform(text, PERSON, known={category: [literal]})
    assert verify_text(plan, plan.text, forbidden=(literal,)) == expected


@pytest.mark.parametrize(
    "text,tag,sensitive",
    [
        ("Accession number: XY9988", "[ACCESSION]", "XY9988"),
        ("MRN #: 847291", "[MRN]", "847291"),
        ("MRN: (847291)", "[MRN]", "847291"),
        ("Note - Patient name: Michael Anderson", "[PATIENT]", "Michael Anderson"),
        ("Date of birth: March 14, 1961", "[DOB]", "1961"),
        ("Date of birth:\n1961-03-14", "[DOB]", "1961"),
        ("DOB\n1961-03-14", "[DOB]", "1961"),
        ("Dr. Sarah J. Mitchell spoke", "[PROVIDER]", "Mitchell"),
    ],
)
def test_common_labeled_fields_do_not_leak(text, tag, sensitive):
    plan = transform(text, PERSON)
    safe = verify_text(plan, plan.text, forbidden=())
    assert tag in safe and sensitive not in safe
    if text.startswith("Dr."):
        assert safe == "[PROVIDER] spoke"


@pytest.mark.parametrize(
    "text",
    [
        "Accession number: XY9988",
        "MRN #: 847291",
        "MRN: (847291)",
        "Note - Patient name: Michael Anderson",
        "Date of birth: March 14, 1961",
        "DOB\n1961-03-14",
        "Collected 2025-01-04T09:30:00Z",
    ],
)
def test_sentinel_is_independent_of_label_detection(text):
    missed = Transformation(text, len(text), (), ())
    with pytest.raises(Blocked, match="residual"):
        verify_text(missed, text, forbidden=())


@ocr
def test_same_writer_cannot_export_author_after_pdf_whitespace(monkeypatch):
    dirty = image_pdf(reference(CLINICAL), author="AUTHOR-5732").replace(
        b"/Info 6", b"/Info\n6"
    )
    assert b"AUTHOR-5732" in _run("inspect", ["pdfinfo", "-"], dirty).stdout
    monkeypatch.setattr(privacy_pdf, "image_pdf", lambda _: dirty)
    with pytest.raises(Blocked):
        verify_pdf(dirty, CLINICAL)


@ocr
@pytest.mark.parametrize("suffix", [b"/Font<<>>", b"/Prev/Other", b"/Names\n<<>>"])
def test_forbidden_pdf_keys_respect_name_delimiters(monkeypatch, suffix):
    dirty = image_pdf(reference(CLINICAL)).replace(
        b"/Root 1 0 R", b"/Root 1 0 R " + suffix
    )
    monkeypatch.setattr(privacy_pdf, "image_pdf", lambda _: dirty)
    with pytest.raises(Blocked):
        verify_pdf(dirty, CLINICAL)


@ocr
def test_same_writer_must_terminate_image_stream(monkeypatch):
    original = image_pdf(reference(CLINICAL))
    prefix, end = original.rsplit(b"\nendstream\n", 1)
    dirty = prefix + b" endstream\n" + end
    monkeypatch.setattr(privacy_pdf, "image_pdf", lambda _: dirty)
    with pytest.raises(Blocked):
        verify_pdf(dirty, CLINICAL)


@pytest.fixture(scope="module")
def invented_scan():
    pdf = scan({"identifier": "LAB-234", "clinical": CLINICAL})
    return pdf, read_page(pdf, FULL)


@ocr
@pytest.mark.parametrize("invalid", [Span(start=7, end=8), Span(start=0, end=9999)])
def test_bad_extra_interval_returns_only_boundary_error(invented_scan, invalid):
    pdf, aligned = invented_scan
    with pytest.raises(Blocked, match="invalid_interval"):
        sanitize(pdf, aligned, clinical=CLINICAL, extra=(invalid,))


@ocr
def test_overlapping_detections_mask_each_word_once(invented_scan):
    pdf, aligned = invented_scan
    result = sanitize(pdf, aligned, clinical=CLINICAL, extra=(Span(start=0, end=3),))
    assert result.masks == 1


@ocr
def test_malformed_pdf_does_not_expose_tool_failure():
    with pytest.raises(Blocked):
        pixels(b"%PDF-1.4\ninvalid")


@ocr
def test_verification_tool_failure_is_blocked(monkeypatch):
    clean = image_pdf(reference(CLINICAL))

    def fail(*args, **kwargs):
        raise RuntimeError("sensitive diagnostic")

    monkeypatch.setattr(privacy_pdf, "read_page", fail)
    with pytest.raises(Blocked) as exc:
        verify_pdf(clean, CLINICAL)
    assert "sensitive" not in str(exc.value)


@ocr
@pytest.mark.parametrize("issue", ["page_count", "author"])
def test_verify_pdf_checks_external_page_metadata(monkeypatch, issue):
    clean = image_pdf(reference(CLINICAL))
    if issue == "page_count":
        dirty = clean.replace(b"/Count 1", b"/Count 2")
    else:
        # A PDF name can use hex escapes. A plain /Info search misses this.
        dirty = image_pdf(reference(CLINICAL), author="AUTHOR-5732").replace(
            b"/Info 6", b"/Inf#6F 6"
        )
        assert b"AUTHOR-5732" in _run("inspect", ["pdfinfo", "-"], dirty).stdout
    monkeypatch.setattr(privacy_pdf, "image_pdf", lambda _: dirty)
    with pytest.raises(Blocked):
        verify_pdf(dirty, CLINICAL)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("MRN No. 847291", "MRN No. [MRN]"),
        ("Accession no.: XY9988", "Accession no.: [ACCESSION]"),
        ("Dr. Sarah J Mitchell spoke", "[PROVIDER] spoke"),
        ("Collected 2025-01-04T09:30:00Z", "Collected [DATE]"),
        ("MRN: 123.12", "MRN: [MRN]"),
    ],
)
def test_field_extent(text, expected):
    plan = transform(text, PERSON)
    assert verify_text(plan, plan.text, forbidden=()) == expected


@pytest.mark.parametrize("text", ["MRN: 123 456", "Accession: AB 12345"])
def test_split_identifier_is_not_partially_released(text):
    plan = transform(text, PERSON)
    with pytest.raises(Blocked):
        verify_text(plan, plan.text, forbidden=())


def test_independent_metadata_check_without_structural_anomaly(monkeypatch):
    from types import SimpleNamespace

    contaminated = b"Pages: 1\nCustom Metadata: no\nMetadata Stream: no\nJavaScript: no\nForm: none\nEncrypted: no\nAuthor: secret\n"
    monkeypatch.setattr(
        privacy_pdf, "_run", lambda *a: SimpleNamespace(stdout=contaminated, stderr=b"")
    )
    with pytest.raises(Blocked):
        privacy_pdf._check_metadata(b"fixture")


def test_literal_nul_cannot_act_as_a_generated_placeholder():
    missed = "MRN: \x00847291"
    with pytest.raises(Blocked):
        verify_text(Transformation(missed, len(missed), (), ()), missed, forbidden=())


def test_date_near_identifier_does_not_look_like_a_split_identifier():
    p = transform("MRN: 12345 2025-01-04", PERSON)
    assert verify_text(p, p.text, forbidden=()) == "MRN: [MRN] 2025-01-11"

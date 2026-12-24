"""Synthetic regressions for real tokenizer and OCR output shapes, with no external data."""

from decimal import Decimal

import pytest

from clinical_evidence.extraction import rules
from clinical_evidence.extraction.clinical import Span
from clinical_evidence.extraction.inference import LocalClinicalNER, _combine
from clinical_evidence.extraction.ner import ModelProposal, TokenPrediction, decode
from clinical_evidence.extraction.normalization import normalize
from clinical_evidence.modalities import numeric
from clinical_evidence.modalities.alignment import (
    OCRPage,
    OCRWord,
    PixelBox,
    extract_transcript,
    reconstruct,
)
from clinical_evidence.modalities.ocr import HEADER, _words

SOURCE = {"document_id": "sim", "origin": "synthetic", "revision": 1}


def token(start, end, label="O"):
    return TokenPrediction(start=start, end=end, label=label, score=0.9)


@pytest.mark.parametrize(
    "first,gap,last",
    [
        ("18", "\u200b", "mm"),
        ("18", "\ufeff", "mm"),
        ("18", "\u00ad", "mm"),
        ("18", "\x00", "mm"),
        ("18", "\x7f", "mm"),
        ("oxali", "\u200b", "platin"),
        ("cafe", "\u0301 ", "liver"),
    ],
)
def test_bert_removed_characters_keep_original_offsets(first, gap, last):
    text = first + gap + last
    result = decode(
        text, [token(0, len(first), "B-X"), token(len(first + gap), len(text), "I-X")]
    )
    assert [p.span for p in result.proposals] == [Span(start=0, end=len(text))]


def test_bio_chain_stops_at_special_token():
    result = decode("ab", [token(0, 1, "B-X"), token(0, 0), token(1, 2, "I-X")])
    assert [p.span for p in result.proposals] == [Span(start=0, end=1)]
    assert [r.reason for r in result.rejected] == ["orphan"]


def test_window_edge_clipping_ignores_padding_offsets():
    special = token(0, 0)
    windows = (
        (token(0, 1), token(1, 2, "B-X"), special),
        (special, token(2, 3, "B-X"), token(3, 4)),
    )
    result = _combine("abcd", windows)
    assert not result.proposals
    assert [p.span.start for p in result.clipped] == [1, 2]


@pytest.mark.parametrize(
    "text,surface",
    [
        ("On 2024-05-01, 18 mm liver lesion.", "18 mm"),
        ("2024-05-01, 9.8 ng/mL", "9.8 ng/mL"),
        ("Scan from 2024. 18 mm liver lesion.", "18 mm"),
        ("1. 18 mm liver metastasis", "18 mm"),
        ("Lesion 1\n18 mm liver metastasis", "18 mm"),
        ("Series 5 18 mm liver lesion.", "18 mm"),
        ("CEA 9.8 ng\u00a0/\u00a0mL", "9.8 ng\u00a0/\u00a0mL"),
    ],
)
def test_scalar_and_model_proposal_survive_context(text, surface):
    start = text.index(surface)
    span = Span(start=start, end=start + len(surface))
    unit = "mm" if surface.endswith("mm") else "ng/mL"
    hits = [
        c
        for c in rules.specialized(text, pathology=False)
        if c.entity.kind == "MEASUREMENT"
    ]
    assert [(c.span, c.entity.unit) for c in hits] == [(span, unit)]
    proposal = ModelProposal(
        span=span,
        label="Distance" if unit == "mm" else "Lab_value",
        min_score=0.8,
        mean_score=0.8,
    )
    assert normalize(text, [proposal])[0].reason == "supported"


@pytest.mark.parametrize(
    "text",
    [
        "CEA 9.8 ng/mL to 12.1 ng/mL",
        "CEA 9.8 ng / mL by 12.1 ng / mL",
        "2 cm^2",
        "18 mm^3",
        "~18 mm",
        "≈18 mm",
        "CEA: 9.8 ng/mL/h",
        "CEA: 2 cm²",
        "< 2024\u00a0mm",
        "CEA < 2024",
        "CEA ≈ 2024",
    ],
)
def test_unsupported_values_never_salvaged_as_scalars_or_years(text):
    assert not list(rules.specialized(text, pathology=False))


@pytest.mark.parametrize(
    "site,expected",
    [
        ("Liver segment VI", "liver"),
        ("Hepatic segment IV", "liver"),
        ("Sigmoid-colon", "bowel"),
    ],
)
def test_specimen_header_contains_anatomy_and_retains_fact(site, expected):
    text = f"A. {site}, biopsy: carcinoma."
    model = None
    if "-" in site:

        def tokenize(text, **kwargs):
            return {"input_ids": [1], "offset_mapping": [(3, 3 + len(site))]}

        model = LocalClinicalNER(
            tokenize, lambda rows: [[("B-Biological_structure", 0.9)]], batch_size=1
        )
    graph = extract_transcript(text, kind="pathology", model=model, **SOURCE).extraction
    assert not graph.reviews
    (specimen,) = [m for m in graph.mentions if m.entity.kind == "SPECIMEN"]
    assert specimen.entity.site == expected
    assert text[specimen.span.start : specimen.span.end] == f"A. {site}"
    assert [
        r.target
        for f in graph.facts
        for r in f.relations
        if r.kind == "FOUND_IN_SPECIMEN"
    ] == [specimen.id]


@pytest.mark.parametrize("divider", ["", " ", "  "])
@pytest.mark.parametrize(
    "width,score", [(4, "95.000000"), (9, "95"), (4, "nan"), (4, "101")]
)
def test_tesseract_dividers_skipped_only_after_validation(divider, width, score):
    tsv = "\n".join(
        (
            "\t".join(HEADER),
            "1\t1\t0\t0\t0\t0\t0\t0\t5\t2\t-1\t",
            f"5\t1\t1\t1\t1\t1\t1\t0\t{width}\t2\t{score}\t{divider}",
            "5\t1\t2\t1\t1\t1\t1\t0\t4\t2\t96.8\tCEA",
        )
    ).encode()
    words = _words(tsv, PixelBox(left=0, top=0, right=5, bottom=2))
    if width > 4 or score != "95.000000":
        with pytest.raises(ValueError):
            tuple(words)
    else:
        assert [w.text for w in words] == ["CEA"]


def row(accession):
    return numeric.StructuredCEA(
        accession=accession, test="Serum CEA", value="9.8", unit="ng/mL"
    )


@pytest.mark.parametrize("accession", ["MOTHER-123", "PRIOR-234", "CEA-234"])
@pytest.mark.parametrize("scan", [False, True])
def test_accession_is_identity_only_and_preserves_clinical_offsets(accession, scan):
    text = f"Accession {accession} Serum CEA 9.8 ng/mL"
    transcript = text
    if scan:
        words = tuple(
            OCRWord(
                text=t,
                order=(1, 1, 1, i),
                confidence=95,
                box=PixelBox(left=100 * i, top=0, right=100 * i + 80, bottom=40),
            )
            for i, t in enumerate(text.split(), 1)
        )
        transcript = reconstruct(
            OCRPage(page=1, width=800, height=100, words=words, dpi=300)
        )
    result = numeric.compare_cea(
        transcript, row(accession), trusted_pair=True, **SOURCE
    )
    assert result.resolved == Decimal("9.8") and not result.review
    graph = result.linked.extraction
    assert len(graph.facts) == 2
    assert all(m.span.start >= text.index("Serum") for m in graph.mentions)
    assert all(bool(m.span.boxes) == scan for m in graph.mentions)
    for fact in graph.facts:
        a = fact.assertion
        assert (a.polarity, a.certainty, a.temporality, a.experiencer) == (
            "positive",
            "definite",
            "current",
            "patient",
        )
        assert all(c.start >= text.index("Serum") for c in a.cues)
        assert all(r.kind != "OCCURRED_AT" for r in fact.relations)


@pytest.mark.parametrize("kind", ["TEST", "MEASUREMENT"])
@pytest.mark.parametrize(
    "axis,value",
    [
        ("polarity", "negative"),
        ("certainty", "possible"),
        ("temporality", "historical"),
        ("experiencer", "family"),
    ],
)
def test_agreement_requires_a_current_definite_patient_result(kind, axis, value):
    text = "Accession LAB-234 Serum CEA 9.8 ng/mL"
    graph = extract_transcript(text, kind="ocr", **SOURCE).extraction
    focus = next(m.id for m in graph.mentions if m.entity.kind == kind)
    facts = tuple(
        f.model_copy(update={"assertion": f.assertion.model_copy(update={axis: value})})
        if f.focus == focus
        else f
        for f in graph.facts
    )
    assert (
        numeric._screen(
            text, row("LAB-234"), True, graph.model_copy(update={"facts": facts})
        )
        == "ambiguous_link"
    )


def test_damaged_separator_is_a_read_error():
    result = numeric.compare_cea(
        "Accession LAB-234 Serum CEA 9 - 8 ng/mL",
        row("LAB-234"),
        trusted_pair=True,
        **SOURCE,
    )
    assert result.resolved is None and result.review == "unreadable_value"


@pytest.mark.parametrize(
    "text",
    [
        "2025-01-04, 18 mm",
        "Series 3 18 mm",
        "1. 18 mm",
        "1. 9.8 ng/mL",
        "Scan from 2024.\n18 mm",
    ],
)
def test_list_dates_and_separate_numbers(text):
    assert [
        c.entity.unit
        for c in rules.specialized(text, pathology=False)
        if c.entity.kind == "MEASUREMENT"
    ] == ["mm" if text.endswith("mm") else "ng/mL"]

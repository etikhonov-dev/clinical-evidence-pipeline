"""Geometry and offsets, using invented OCR words only."""

import pytest

from clinical_evidence.extraction.clinical import OCRBox, Span
from clinical_evidence.modalities.alignment import (
    OCRPage,
    OCRWord,
    PixelBox,
    reconstruct,
)


def rect(x, y, r, b):
    return PixelBox(left=x, top=y, right=r, bottom=b)


def test_crop_translation_and_fractional_normalization():
    region = OCRBox(page=3, left=100, top=250, right=501, bottom=601)
    crop = PixelBox.from_region(region, 2001, 3201)
    assert crop == rect(200, 800, 1003, 1924)
    word = crop.place(rect(50, 120, 100, 150))
    assert word == rect(250, 920, 300, 950)
    assert word.normalized(3, 2001, 3201) == OCRBox(
        page=3, left=124, top=287, right=150, bottom=297
    )
    with pytest.raises(ValueError):
        crop.place(rect(0, 0, 804, 30))
    with pytest.raises(ValueError):
        word.normalized(1, 299, 950)


@pytest.mark.parametrize(
    "bad", [(-1, 0, 1, 1), (1, 1, 1, 2), (1, 2, 2, 1), (True, 1, 2, 3)]
)
def test_bad_box(bad):
    with pytest.raises(ValueError):
        rect(*bad)


def page(lines, number=2):
    words = tuple(
        OCRWord(
            text=t,
            confidence=95,
            order=(1, 1, i, j),
            box=rect(j * 100, i * 30, j * 100 + 80, i * 30 + 20),
        )
        for i, line in enumerate(lines, 1)
        for j, t in enumerate(line.split(), 1)
    )
    return OCRPage(page=number, width=1000, height=1000, dpi=300, words=words)


def test_unicode_repeated_word_and_exact_half_open_boundaries():
    a = reconstruct(page(["µ CEA 9.8 ng/mL", "CEA 9.8 ng/mL"]))
    assert a.text == "µ CEA 9.8 ng/mL\nCEA 9.8 ng/mL"
    assert "CEA" not in repr(a) and "ng/mL" not in repr(a.page)
    first = a.locate(Span(start=6, end=9))
    second = a.locate(Span(start=20, end=29))
    assert first.boxes == (OCRBox(page=2, left=300, top=30, right=380, bottom=50),)
    assert [(b.top, b.left) for b in second.boxes] == [(60, 200), (60, 300)]
    assert a.words_for(second)[0].box == rect(200, 60, 280, 80)
    assert a.locate(Span(start=21, end=22)).boxes == second.boxes[:1]
    for s in (Span(start=9, end=10), Span(start=28, end=30)):
        with pytest.raises(ValueError):
            a.locate(s)


def test_multiline_and_hard_block_separator():
    p = page(["adeno-", "carcinoma.", "B."])
    last = p.words[-1].model_copy(update={"order": (2, 1, 1, 1)})
    a = reconstruct(p.model_copy(update={"words": (*p.words[:2], last)}))
    assert a.text == "adeno-\ncarcinoma.\n\nB."
    assert len(a.locate(Span(start=0, end=16)).boxes) == 2


def test_reject_out_of_order_or_empty_pages():
    p = page(["A. B."])
    for words in ((), p.words[::-1], p.words * 2):
        with pytest.raises(ValueError):
            OCRPage(page=1, width=1000, height=1000, dpi=300, words=words)


def extract(a, kind="ocr", model=None):
    from clinical_evidence.modalities.alignment import extract_page

    return extract_page(
        a,
        document_id="invented",
        revision=2,
        origin="synthetic",
        kind=kind,
        model=model,
    )


def test_graph_positions_for_assertions_relations_and_joined_word():
    a = reconstruct(page(["A. Liver biopsy", "Negative for adeno-", "carcinoma."]))
    linked = extract(a, "pathology")
    g = linked.extraction
    assert g.source.revision == 2 and g.source.text_length == len(a.text)
    tumor = next(
        m for m in g.mentions if getattr(m.entity, "name", None) == "adenocarcinoma"
    )
    assert [b.top for b in tumor.span.boxes] == [60, 90]
    f = next(f for f in g.facts if f.focus == tumor.id)
    assert f.assertion.polarity == "negative"
    assert f.assertion.cues and all(s.boxes for s in f.assertion.cues)
    assert "FOUND_IN_SPECIMEN" in {r.kind for r in f.relations}
    assert all(s.boxes for r in f.relations for s in r.cues)
    assert all(s.boxes for t in linked.trace for s in t.candidate.relation.cues)


def test_binding_cannot_substitute_same_length_transcript_or_change_word_offsets():
    from dataclasses import replace

    a = reconstruct(page(["CEA 9.8 ng/mL"]))
    for forged in (
        replace(a, text=a.text.replace("9.8", "8.9")),
        replace(a, starts=(1, 4, 8)),
    ):
        with pytest.raises(ValueError, match="transcript"):
            extract(forged)


def test_hybrid_uses_same_transcript_and_geometry():
    from clinical_evidence.extraction.inference import Prediction

    class Model:
        def predict_batch(self, texts):
            assert texts == ["CEA 9.8 ng/mL"]
            return [Prediction(windows=(), proposals=(), rejected=(), clipped=())]

    a = reconstruct(page(["CEA 9.8 ng/mL"]))
    baseline = extract(a).extraction
    hybrid = extract(a, model=Model()).extraction
    assert baseline.mentions == hybrid.mentions
    assert len(baseline.mentions[-1].span.boxes) == 2
    assert baseline.source.extractor_version != hybrid.source.extractor_version


def test_reject_inconsistent_region_or_words_outside_crop():
    p = page(["CEA"])
    for region in (
        OCRBox(page=1, left=0, top=0, right=1000, bottom=1000),
        OCRBox(page=2, left=500, top=500, right=1000, bottom=1000),
    ):
        with pytest.raises(ValueError):
            reconstruct(p.model_copy(update={"region": region}))


def test_wrapped_specimen_and_nodal_finding_keep_independent_boxes():
    a = reconstruct(
        page(["Descending colon,", "resection: No lymph node", "metastasis."])
    )
    graph = extract(a, "pathology").extraction
    (fact,) = graph.facts
    by_id = {m.id: m for m in graph.mentions}
    finding = by_id[fact.focus]
    (parent,) = [r for r in fact.relations if r.kind == "FOUND_IN_SPECIMEN"]
    assert finding.entity.name == "nodal_spread"
    assert fact.assertion.polarity == "negative"
    assert [b.top for b in finding.span.boxes] == [60, 60, 90]
    assert [b.left for b in fact.assertion.cues[0].boxes] == [200]
    assert parent.cues == (by_id[parent.target].span,)
    assert [b.top for b in parent.cues[0].boxes] == [30, 30]

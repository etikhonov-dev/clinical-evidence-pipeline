import os
from pathlib import Path

import pytest

from clinical_evidence.extraction.clinical import Source
from clinical_evidence.extraction.hybrid import recognize_batch, recognize_hybrid
from clinical_evidence.extraction.inference import LocalClinicalNER
from clinical_evidence.extraction.rules import recognize

TEXT = "The patient has a suspected 18 mm liver metastasis, previously measuring 12 mm. Oxaliplatin is planned for next week."


def source(text, kind="note"):
    return Source(
        document_id="syn-note",
        revision=1,
        origin="synthetic",
        kind=kind,
        text_length=len(text),
        extractor_version="hybrid-v1",
    )


def fake(*votes):
    def tokenizer(text, **kwargs):
        return {
            "input_ids": list(range(len(votes))),
            "offset_mapping": [(start, end) for start, end, _ in votes],
        }

    def classify(rows):
        return [[(label, 0.97) for _, _, label in votes] for row in rows]

    return LocalClinicalNER(tokenizer, classify, batch_size=2)


def test_merge_partial_and_quantity_trace():
    model = fake(
        (28, 30, "B-Distance"),
        (31, 33, "I-Distance"),
        (34, 39, "B-Biological_structure"),
        (40, 44, "B-Sign_symptom"),
        (44, 47, "O"),
        (47, 50, "O"),
    )
    r = recognize_hybrid(TEXT, source(TEXT), model)
    assert r == recognize_hybrid(TEXT, source(TEXT), model)
    assert [d.reason for d in r.decisions] == [
        "supported",
        "supported",
        "partial_token",
    ]
    assert r.prediction.windows[0][3].score == 0.97
    assert len(r.recognition.mentions) == 7
    a, b, c = r.recognition.mentions[:3]
    assert a.detectors == ("d4data-v1", "scalar-v1")
    assert b.detectors == ("d4data-v1", "dictionary-v1")
    assert c.detectors == ("dictionary-v1",) and c.span.end == 50
    assert "metastasis," not in repr(r)


def test_reviewed_model_only_variant():
    text = "carcinoembryonic-antigen"
    assert not recognize(text, source(text)).mentions
    r = recognize_hybrid(
        text, source(text), fake((0, len(text), "B-Diagnostic_procedure"))
    )
    (m,) = r.recognition.mentions
    assert m.entity.name == "cea" and m.detectors == ("d4data-v1",)


def test_discovery_does_not_create_facts_or_reviews():
    r = recognize_hybrid(
        "pancreas", source("pancreas"), fake((0, 8, "B-Biological_structure"))
    )
    assert not r.recognition.mentions and not r.recognition.reviews
    assert r.decisions[0].reason == "unresolved"


def test_pending_and_ocr_pathology_evidence_survive():
    texts = ["CEA 98", "A. Liver biopsy\nadeno-\ncarcinoma"]
    first, second = recognize_batch(
        [(texts[0], source(texts[0])), (texts[1], source(texts[1], "pathology"))],
        fake(),
        ocr=True,
    )
    assert first.recognition.reviews[0].reason == "unknown_unit"
    assert any(m.entity.kind == "SPECIMEN" for m in second.recognition.mentions)
    assert any(
        m.detectors == ("dictionary-join-v1",) for m in second.recognition.mentions
    )


def test_model_errors_are_visible_and_sources_checked_first():
    def fail(*args, **kwargs):
        raise RuntimeError("model failure")

    model = LocalClinicalNER(fail, fail, batch_size=1)
    with pytest.raises(ValueError, match="length"):
        recognize_hybrid("short", source(TEXT), model)
    with pytest.raises(RuntimeError, match="model failure"):
        recognize_hybrid(TEXT, source(TEXT), model)


@pytest.mark.skipif(
    "TEST_NER_DIR" not in os.environ, reason="requires pinned local checkpoint"
)
def test_real_hybrid():
    model = LocalClinicalNER.load(Path(os.environ["TEST_NER_DIR"]))
    r = recognize_hybrid(TEXT, source(TEXT), model)
    baseline = recognize(TEXT, source(TEXT))
    assert [(m.span, m.entity) for m in r.recognition.mentions] == [
        (m.span, m.entity) for m in baseline.mentions
    ]
    assert not r.recognition.reviews and not r.recognition.suppressed
    assert [m.id for m in r.recognition.mentions if "d4data-v1" in m.detectors] == [
        "m1",
        "m2",
        "m5",
        "m6",
    ]
    assert [
        (d.proposal.span.start, d.proposal.span.end, d.reason)
        for d in r.decisions
        if d.candidate is None
    ] == [(40, 44, "partial_token")]


def test_hyphenated_model_phrase_goes_through_shared_specificity_rules():
    text = "sigmoid-colon"
    r = recognize_hybrid(
        text,
        source(text),
        fake(
            (0, 7, "B-Biological_structure"),
            (7, 8, "I-Biological_structure"),
            (8, 13, "I-Biological_structure"),
        ),
    )
    (m,) = r.recognition.mentions
    assert (m.span.start, m.span.end, m.entity.site) == (0, 13, "sigmoid_colon")
    assert [s.reason for s in r.recognition.suppressed] == [
        "less_specific",
        "less_specific",
    ]
    assert not r.recognition.reviews


def test_batch_accepts_one_shot_documents():
    docs = [(TEXT, source(TEXT))]
    assert recognize_batch(iter(docs), fake()) == recognize_batch(docs, fake())

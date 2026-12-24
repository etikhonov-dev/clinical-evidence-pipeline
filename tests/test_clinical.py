"""Hand-built evidence examples. These tests do not run or grade an extractor."""

import json
from decimal import Decimal

import pytest
from pydantic import ValidationError

from clinical_evidence.extraction.clinical import (
    Anatomy,
    Assertion,
    ClinicalFact,
    Condition,
    Drug,
    ExtractionResult,
    LabTest,
    Measurement,
    Mention,
    OCRBox,
    Procedure,
    Relation,
    Review,
    Source,
    Span,
    Specimen,
    Temporal,
)

TEXT = (
    "The patient has a suspected 18 mm liver metastasis, previously measuring 12 mm. "
    "Oxaliplatin is planned for next week."
)


def span(text, phrase):
    start = text.index(phrase)
    return Span(start=start, end=start + len(phrase))


def source(text, kind="note"):
    return Source(
        document_id="syn-01",
        revision=1,
        origin="synthetic",
        kind=kind,
        text_length=len(text),
        extractor_version="hand-built-v1",
    )


def mention(mid, entity, phrase, text=TEXT):
    return Mention(
        id=mid, entity=entity, span=span(text, phrase), detectors=("manual-v1",)
    )


def edge(kind, target, *cues):
    return Relation(kind=kind, target=target, method="manual-v1", cues=cues)


def assertion(**changes):
    defaults = {
        "polarity": "positive",
        "certainty": "definite",
        "temporality": "current",
        "experiencer": "patient",
    }
    return Assertion(**(defaults | changes))


def example():
    return ExtractionResult(
        source=source(TEXT),
        mentions=(
            mention("m1", Measurement(value=Decimal(18), unit="mm"), "18 mm"),
            mention("m2", Anatomy(site="liver"), "liver"),
            mention("m3", Condition(name="metastasis"), "metastasis"),
            mention("m4", Temporal(name="previously"), "previously"),
            mention("m5", Measurement(value=Decimal(12), unit="mm"), "12 mm"),
            mention("m6", Drug(name="oxaliplatin"), "Oxaliplatin"),
            mention("m7", Temporal(name="next_week"), "next week"),
        ),
        facts=(
            ClinicalFact(
                focus="m3",
                assertion=assertion(
                    certainty="possible", cues=(span(TEXT, "suspected"),)
                ),
                relations=(
                    edge("LOCATED_IN", "m2"),
                    edge("HAS_MEASUREMENT", "m1"),
                    edge("HAS_MEASUREMENT", "m5", span(TEXT, "previously")),
                ),
            ),
            ClinicalFact(focus="m1", assertion=assertion()),
            ClinicalFact(
                focus="m5",
                assertion=assertion(temporality="historical"),
                relations=(edge("OCCURRED_AT", "m4"),),
            ),
            ClinicalFact(
                focus="m6",
                assertion=assertion(
                    temporality="future",
                    intent="planned",
                    cues=(span(TEXT, "planned"),),
                ),
                relations=(edge("OCCURRED_AT", "m7"),),
            ),
        ),
    )


def test_one_finding_two_times_and_a_plan_round_trip_without_text():
    result = example()
    encoded = result.model_dump_json()
    assert TEXT not in encoded
    assert ExtractionResult.model_validate_json(encoded) == result
    finding, current, prior, plan = result.facts
    assert finding.assertion.certainty == "possible"
    assert [r.target for r in finding.relations if r.kind == "HAS_MEASUREMENT"] == [
        current.focus,
        prior.focus,
    ]
    assert (current.assertion.temporality, prior.assertion.temporality) == (
        "current",
        "historical",
    )
    assert plan.assertion.intent == "planned"
    assert [TEXT[m.span.start : m.span.end] for m in result.mentions] == [
        "18 mm",
        "liver",
        "metastasis",
        "previously",
        "12 mm",
        "Oxaliplatin",
        "next week",
    ]


@pytest.mark.parametrize("start,end", [(-1, 1), (3, 3), (4, 2), (True, 2)])
def test_invalid_offset(start, end):
    with pytest.raises(ValidationError):
        Span(start=start, end=end)


def test_ocr_boxes_are_page_specific_and_have_area():
    box = OCRBox(page=2, left=10, top=5, right=30, bottom=15)
    assert Span(start=0, end=2, boxes=(box,)).boxes[0].page == 2
    for changes in ({"page": 0}, {"left": 30}, {"bottom": 4}, {"right": 1001}):
        with pytest.raises(ValidationError):
            OCRBox(**(box.model_dump() | changes))


@pytest.mark.parametrize(
    "value", [Decimal(-1), Decimal("NaN"), Decimal("Infinity"), 9.8, True]
)
def test_quantity_requires_exact_finite_nonnegative_decimal(value):
    with pytest.raises(ValidationError):
        Measurement(value=value, unit="ng/mL")


def test_unknown_unit_is_preserved_and_no_numeric_conversion_is_invented():
    reading = Measurement(value=Decimal("9.80"), unit=None)
    assert json.loads(reading.model_dump_json()) == {
        "kind": "MEASUREMENT",
        "value": "9.80",
        "unit": None,
    }
    with pytest.raises(ValidationError):
        Measurement(value=Decimal("9.8"), unit="mystery")


def test_past_possible_disease_in_a_relative_is_representable():
    a = assertion(temporality="historical", certainty="possible", experiencer="family")
    assert (a.experiencer, a.certainty, a.temporality) == (
        "family",
        "possible",
        "historical",
    )
    assert assertion(intent="administered").intent == "administered"
    assert assertion(polarity="unknown", certainty="unknown", adequacy="insufficient")


@pytest.mark.parametrize(
    "changes",
    [
        {"intent": "administered", "temporality": "future"},
        {"intent": "administered", "polarity": "negative"},
        {"intent": "administered", "certainty": "possible"},
        {"polarity": "negative", "adequacy": "insufficient"},
        {"polarity": "positive", "adequacy": "insufficient"},
    ],
)
def test_unsupported_conclusions_are_rejected(changes):
    with pytest.raises(ValidationError):
        assertion(**changes)


def test_no_free_text_fields_or_implicit_patient_and_no_mutation():
    with pytest.raises(ValidationError):
        Assertion(polarity="positive", certainty="possible", temporality="current")
    with pytest.raises(ValidationError) as error:
        Span(start=0, end=1, text="SENSITIVE_MARKER")
    assert "SENSITIVE_MARKER" not in str(error.value)
    with pytest.raises(ValidationError):
        example().mentions[0].span.start = 2


@pytest.mark.parametrize(
    "path,value",
    [
        ("source.revision", 0),
        ("source.text_length", 1),
        ("mentions.0.id", "m2"),
        ("mentions.0.detectors", []),
        ("mentions.0.detectors", ["rule", "rule"]),
        ("mentions.0.entity.kind", "DRUG"),
        ("mentions.0.entity.value", 18.0),
        ("mentions.0.entity.value", "not-a-number"),
        ("mentions.0.entity.unit", "ng/mL"),
        ("mentions.0.entity.unit", None),
        ("facts.2.assertion.temporality", "current"),
        ("facts.3.assertion.temporality", "historical"),
        ("facts.1.assertion.experiencer", "family"),
        ("facts.1.focus", "m2"),
        ("mentions.1.entity.site", "arbitrary_text"),
        ("facts.0.focus", "missing"),
        ("facts.1.focus", "m3"),
        ("facts.0.assertion.cues.0.end", 999),
        ("facts.0.relations.2.cues.0.end", 999),
        ("facts.0.relations.0.target", "missing"),
        ("facts.0.relations.0.target", "m6"),
        ("facts.0.relations.1.target", "m5"),
        ("facts.0.relations.1.target", "m3"),
        ("facts.0.assertion.intent", "planned"),
        ("facts.3.assertion.intent", "not_applicable"),
        ("facts.3.relations.0.kind", "HAS_MEASUREMENT"),
        ("facts.0.relations.2.target", "m6"),
        ("facts.0.relations.2.kind", "HAS_RESULT"),
    ],
)
def test_corrupt_graph_fails_at_the_boundary(path, value):
    raw = json.loads(example().model_dump_json())
    node = raw
    *keys, last = path.split(".")
    for key in keys:
        node = node[int(key) if key.isdigit() else key]
    node[last] = value
    with pytest.raises(ValidationError):
        ExtractionResult.model_validate_json(json.dumps(raw))


def test_measurement_needs_one_owner_and_its_own_time_context():
    raw = json.loads(example().model_dump_json())
    prior = raw["facts"].pop(2)
    with pytest.raises(ValidationError):
        ExtractionResult.model_validate_json(json.dumps(raw))
    raw["facts"].append(prior)
    link = raw["facts"][0]["relations"].pop()
    with pytest.raises(ValidationError):
        ExtractionResult.model_validate_json(json.dumps(raw))
    raw["facts"][0]["relations"].append(link)
    raw["mentions"].append(dict(raw["mentions"][2], id="second"))
    raw["facts"].append(dict(raw["facts"][0], focus="second"))
    with pytest.raises(ValidationError):
        ExtractionResult.model_validate_json(json.dumps(raw))


def test_specimen_scope_and_primary_origin_are_independent():
    text = "A. Liver: colorectal carcinoma. B. Liver: no carcinoma."
    mentions = (
        mention("a", Specimen(part="A", site="liver"), "A. Liver", text),
        mention("b", Specimen(part="B", site="liver"), "B. Liver", text),
        mention("pos", Condition(name="carcinoma"), "carcinoma", text),
        Mention(
            id="neg",
            entity=Condition(name="carcinoma"),
            span=Span(start=text.rindex("carcinoma"), end=len(text) - 1),
            detectors=("manual-v1",),
        ),
        mention("origin", Anatomy(site="colorectal"), "colorectal", text),
    )

    def result(*links):
        return ExtractionResult(
            source=source(text, "pathology"),
            mentions=mentions,
            facts=(
                ClinicalFact(focus="pos", assertion=assertion(), relations=links),
                ClinicalFact(
                    focus="neg",
                    assertion=assertion(polarity="negative", cues=(span(text, "no "),)),
                    relations=(edge("FOUND_IN_SPECIMEN", "b"),),
                ),
            ),
        )

    a = edge("FOUND_IN_SPECIMEN", "a")
    origin = edge("HAS_PRIMARY_ORIGIN", "origin")
    positive, negative = result(a, origin).facts
    assert (positive.relations[0].target, positive.assertion.polarity) == (
        "a",
        "positive",
    )
    assert (negative.relations[0].target, negative.assertion.polarity) == (
        "b",
        "negative",
    )
    with pytest.raises(ValidationError):
        result(origin)
    with pytest.raises(ValidationError):
        result(a, edge("FOUND_IN_SPECIMEN", "b"))
    with pytest.raises(ValidationError):
        Specimen(part="27", site="bowel")


def test_ambiguous_evidence_stays_available_without_any_resolved_facts():
    text = "One unspecified part contains carcinoma."
    unresolved = Review(focus="c", reason="ambiguous_part")
    result = ExtractionResult(
        source=source(text, "pathology"),
        mentions=(mention("c", Condition(name="carcinoma"), "carcinoma", text),),
        facts=(),
        reviews=(unresolved,),
    )
    assert result.reviews == (unresolved,)
    with pytest.raises(ValidationError):
        ExtractionResult(
            source=source(TEXT), mentions=(), facts=(), reviews=(unresolved,)
        )
    for mid in ("m3", "m2"):
        with pytest.raises(ValidationError):
            ExtractionResult(
                **(
                    example().model_dump()
                    | {"reviews": (Review(focus=mid, reason="ambiguous_link"),)}
                )
            )


def test_lab_result_and_procedure_use_the_same_contract():
    text = "Biopsy. CEA 9.8 ng/mL."
    result = ExtractionResult(
        source=source(text, "ocr"),
        mentions=(
            mention("p", Procedure(name="biopsy"), "Biopsy", text),
            mention("t", LabTest(name="cea"), "CEA", text),
            mention(
                "q", Measurement(value=Decimal("9.8"), unit="ng/mL"), "9.8 ng/mL", text
            ),
        ),
        facts=(
            ClinicalFact(
                focus="t", assertion=assertion(), relations=(edge("HAS_RESULT", "q"),)
            ),
            ClinicalFact(focus="q", assertion=assertion()),
            ClinicalFact(focus="p", assertion=assertion()),
        ),
    )
    assert result.mentions[2].entity.value == Decimal("9.8")
    raw = json.loads(result.model_dump_json())
    raw["mentions"][2]["entity"]["unit"] = "mm"
    with pytest.raises(ValidationError):
        ExtractionResult.model_validate_json(json.dumps(raw))


def test_segment_and_detector_provenance_survive_round_trip():
    site = Mention(
        id="site",
        span=Span(start=0, end=16),
        entity=Anatomy(site="liver", segment="VI"),
        detectors=("rules-v1", "ner-v1"),
    )
    assert Mention.model_validate_json(site.model_dump_json()) == site
    with pytest.raises(ValidationError):
        Anatomy(site="colon", segment="VI")


def test_unknown_units_or_disputed_readings_can_be_held_for_review():
    for unit, reason in [(None, "unknown_unit"), ("ng/mL", "value_conflict")]:
        text = "CEA 98 ng/mL" if unit else "CEA 98"
        q = mention("q", Measurement(value=Decimal(98), unit=unit), "98", text)
        pending = Review(focus="q", reason=reason)
        result = ExtractionResult(
            source=source(text, "ocr"), mentions=(q,), facts=(), reviews=(pending,)
        )
        assert not result.facts
        with pytest.raises(ValidationError):
            ExtractionResult(
                source=result.source,
                mentions=result.mentions,
                facts=(),
                reviews=(pending, pending),
            )


def test_empty_result_is_distinct_from_an_explicit_negative():
    empty = ExtractionResult(source=source("No targets."), mentions=(), facts=())
    assert empty.facts == empty.reviews == ()


def test_decimal_round_trip_is_exact():
    for value in ("9.80", "0.00000001", "0", "-0", "1E+4"):
        measurement = Measurement(value=Decimal(value), unit="ng/mL")
        restored = Measurement.model_validate_json(measurement.model_dump_json())
        assert restored.value.as_tuple() == measurement.value.as_tuple()

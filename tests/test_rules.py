"""Independent invented text only. Keep the challenge answers out of the recognizer."""

from decimal import Decimal

import pytest

from clinical_evidence.extraction import rules
from clinical_evidence.extraction.clinical import (
    Anatomy,
    Condition,
    Drug,
    ExtractionResult,
    LabTest,
    Measurement,
    OCRBox,
    Procedure,
    Source,
    Span,
    Specimen,
    Temporal,
)


def test_token_keys_can_change_length_without_moving_source_offsets():
    text = "ß 📋  Liver\t  liver,\r\n18mm."
    tokens = rules.tokenize(text)
    assert [t.key for t in tokens] == ["ss", "📋", "liver", "liver", ",", "18mm", "."]
    assert [text[t.start : t.end] for t in tokens] == [
        "ß",
        "📋",
        "Liver",
        "liver",
        ",",
        "18mm",
        ".",
    ]
    assert tokens[2].start == 5
    assert tokens[3].start == 13


def test_private_tokens_keep_words_out_of_repr_and_ignore_whitespace():
    assert rules.tokenize(" \n\t") == ()
    assert "secret" not in repr(rules.tokenize("Secret"))


def words(text, *, ocr=False):
    return [
        (text[c.span.start : c.span.end], c.entity)
        for c in rules.dictionary(text, rules.tokenize(text), ocr=ocr)
    ]


def test_aliases_preserve_surface_and_do_not_expand_ambiguous_abbreviations():
    assert words("Hepatic metastases. CA, mets, liver metastasis. Iiver.") == [
        ("Hepatic", Anatomy(site="liver")),
        ("metastases", Condition(name="metastasis")),
        ("liver", Anatomy(site="liver")),
        ("metastasis", Condition(name="metastasis")),
    ]


def test_boundaries_and_multiword_aliases():
    assert words("adenocarcinoma xcarcinoma CEA2. CEA, carcinoembryonic  antigen") == [
        ("adenocarcinoma", Condition(name="adenocarcinoma")),
        ("CEA", LabTest(name="cea")),
        ("carcinoembryonic  antigen", LabTest(name="cea")),
    ]
    assert words("next. week next\nweek next\tweek") == [
        ("next\tweek", Temporal(name="next_week"))
    ]


def test_lexical_mentions_leave_intent_and_metastatic_modifier_for_context():
    assert words("Metastatic adenocarcinoma. Oxaliplatin infusion planned today.") == [
        ("adenocarcinoma", Condition(name="adenocarcinoma")),
        ("Oxaliplatin", Drug(name="oxaliplatin")),
        ("infusion", Procedure(name="infusion")),
        ("today", Temporal(name="today")),
    ]


def test_join_only_an_exact_dictionary_word_across_one_ocr_line_break():
    broken = "Adenocarci-\r\n noma"
    assert words(broken) == []
    assert words(broken, ocr=True) == [(broken, Condition(name="adenocarcinoma"))]
    assert words("adeno-\ncarcinoma", ocr=True) == [
        ("adeno-\ncarcinoma", Condition(name="adenocarcinoma"))
    ]
    assert words("adeno-\n\ncarcinoma", ocr=True) == [
        ("carcinoma", Condition(name="carcinoma"))
    ]
    assert words("carci-\nnomx", ocr=True) == []


def detected(text, *, pathology=False):
    return [
        (text[c.span.start : c.span.end], c.entity)
        for c in rules.specialized(text, pathology=pathology)
    ]


@pytest.mark.parametrize(
    "surface, value, unit",
    [
        ("18mm", "18", "mm"),
        ("0.70 cm", "0.70", "cm"),
        ("9.8 ng / mL", "9.8", "ng/mL"),
        ("98 ng/mL", "98", "ng/mL"),
        ("1.02\u00a0mm", "1.02", "mm"),
    ],
)
def test_explicit_measurement_is_exact(surface, value, unit):
    [(raw, entity)] = detected(f"Measures {surface}.")
    assert raw == surface
    assert entity == Measurement(value=Decimal(value), unit=unit)
    assert str(entity.value) == value


@pytest.mark.parametrize(
    "text",
    [
        "A12 mm",
        "0.9.8 mm",
        "-3 mm",
        "1,5 cm",
        "1,000 mm",
        "1e3 cm",
        "4–9 mm",
        "4 - 9 mm",
        "<5 mm",
        "≤ 5 mm",
        "2 x 3 cm",
        "8 mmHg",
        "2 cm²",
        "8 mm/day",
        "9.\n8 ng/mL",
        "1234567",
        "18\nmm",
        "Accession SYN-011",
    ],
)
def test_do_not_salvage_a_number_from_unsupported_input(text):
    assert detected(text) == []


def test_unitless_result_requires_a_test_context():
    assert detected("CEA: 9.8") == [
        ("9.8", Measurement(value=Decimal("9.8"), unit=None))
    ]
    assert detected("CEA 9.8 mg/L") == [
        ("9.8", Measurement(value=Decimal("9.8"), unit=None))
    ]
    assert detected("CEA 9.8 ng/mL") == [
        ("9.8 ng/mL", Measurement(value=Decimal("9.8"), unit="ng/mL"))
    ]


def test_calendar_dates_are_validated_and_never_split_into_years():
    assert detected("in 2019, on 2024-02-29 and 2025-02-29. ID-2022") == [
        ("2019", Temporal(name="year")),
        ("2024-02-29", Temporal(name="date")),
    ]
    assert detected("2025 mm") == [
        ("2025 mm", Measurement(value=Decimal(2025), unit="mm"))
    ]


@pytest.mark.parametrize(
    "phrase",
    [
        "segment VI liver",
        "hepatic segment VI",
        "segment VI of the liver",
        "Liver segment VI",
    ],
)
def test_explicit_segment_attaches_to_liver_only(phrase):
    assert detected(phrase) == [(phrase, Anatomy(site="liver", segment="VI"))]
    assert detected("segment IX liver, segment IV colon. Segment V.") == []


def test_pathology_parts_require_a_line_anchor_in_a_diagnosis_section():
    text = "Final diagnosis\n A. Sigmoid colon, resection\nMargins clear.\n2) Liver biopsy.\nB: Lymph node.\n27. Liver biopsy."
    assert detected(text) == []
    assert detected(text, pathology=True) == [
        ("A. Sigmoid colon", Specimen(part="A", site="bowel")),
        ("2) Liver", Specimen(part="2", site="liver")),
        ("B: Lymph node", Specimen(part="B", site="node")),
    ]
    assert detected("See A. Liver biopsy", pathology=True) == []


def test_unmarked_header_never_assigns_a_letter_or_turns_a_child_into_a_part():
    assert detected("Liver, core biopsy: carcinoma.", pathology=True) == [
        ("Liver", Specimen(part="unmarked", site="liver"))
    ]
    assert detected("A. Colon, resection\nLymph node biopsy", pathology=True) == [
        ("A. Colon", Specimen(part="A", site="bowel"))
    ]


def candidate(start, end, entity, detector="model-v1", boxes=()):
    return rules.Candidate(
        span=Span(start=start, end=end, boxes=boxes), entity=entity, detector=detector
    )


def test_merge_exact_duplicates_and_drop_partial_model_token_in_any_order():
    text = "metastasis"
    tumor = Condition(name="metastasis")
    full = candidate(0, 10, tumor)
    partial = candidate(0, 4, tumor)
    evidence = [full, partial, full, candidate(0, 10, tumor, "dictionary-v1")]
    result = rules.resolve(text, evidence)
    assert result == rules.resolve(text, reversed(evidence))
    assert len(result.mentions) == 1
    assert result.mentions[0].detectors == ("dictionary-v1", "model-v1")
    assert result.reviews == ()
    assert [(s.candidate, s.reason) for s in result.suppressed] == [
        (partial, "partial_token")
    ]


def test_contained_specimen_and_anatomy_survive_more_specific_anatomy_wins():
    text = "A. Sigmoid colon"
    evidence = [
        candidate(0, 16, Specimen(part="A", site="bowel")),
        candidate(3, 16, Anatomy(site="sigmoid_colon")),
        candidate(11, 16, Anatomy(site="colon")),
    ]
    result = rules.resolve(text, evidence)
    assert [m.entity for m in result.mentions] == [c.entity for c in evidence[:2]]
    assert result.reviews == ()
    assert result.suppressed[0].reason == "less_specific"


@pytest.mark.parametrize("other", [Anatomy(site="colon"), Condition(name="lesion")])
def test_conflicting_predictions_are_pending_and_independent_evidence_survives(other):
    text = "liver biopsy"
    evidence = [
        candidate(0, 5, Anatomy(site="liver")),
        candidate(0, 5, other),
        candidate(6, 12, Procedure(name="biopsy")),
    ]
    result = rules.resolve(text, evidence)
    assert result == rules.resolve(text, reversed(evidence))
    assert len(result.mentions) == 3
    assert {r.focus for r in result.reviews} == {"m1", "m2"}
    assert {r.reason for r in result.reviews} == {"uncertain_context"}
    assert result.mentions[2].entity == Procedure(name="biopsy")


def test_crossing_spans_cannot_be_settled_by_longest_match():
    text = "liver lesion biopsy"
    result = rules.resolve(
        text,
        [
            candidate(0, 12, Condition(name="lesion")),
            candidate(6, 19, Procedure(name="biopsy")),
        ],
    )
    assert len(result.reviews) == 2


def test_repeated_anatomy_at_different_positions_stays_distinct():
    text = "Liver. Liver."
    result = rules.resolve(
        text, [candidate(i, i + 5, Anatomy(site="liver")) for i in [7, 0]]
    )
    assert [(m.id, m.span.start) for m in result.mentions] == [("m1", 0), ("m2", 7)]


def test_incompatible_candidates_cannot_hide_behind_more_specific_hit():
    result = rules.resolve(
        "sigmoid colon",
        [
            candidate(0, 13, Anatomy(site="sigmoid_colon")),
            candidate(8, 13, Anatomy(site="colon")),
            candidate(8, 13, Anatomy(site="rectum")),
        ],
    )
    assert {r.focus for r in result.reviews} == {"m1", "m2"}


def test_merge_keeps_ocr_evidence():
    box = OCRBox(page=1, left=1, top=2, right=21, bottom=22)
    result = rules.resolve(
        "CEA",
        [
            candidate(0, 3, LabTest(name="cea"), boxes=(box,)),
            candidate(0, 3, LabTest(name="cea"), "dictionary-v1"),
        ],
    )
    assert len(result.mentions) == 1
    assert result.mentions[0].span.boxes == (box,)


def test_bad_candidate_bounds_fail_without_exposing_text():
    with pytest.raises(ValueError, match="outside source") as exc:
        rules.resolve("Secret", [candidate(0, 7, Drug(name="oxaliplatin"))])
    assert "Secret" not in str(exc.value)


def source(text, kind="note"):
    return Source(
        document_id="syn-x",
        origin="synthetic",
        kind=kind,
        revision=1,
        text_length=len(text),
        extractor_version="rules-v1",
    )


def test_worked_passage_seven_mentions_and_no_inferred_facts(capsys, caplog):
    text = (
        "The patient has a suspected 18 mm liver metastasis, previously measuring 12 mm. "
        "Oxaliplatin is planned for next week. PrivateSurname"
    )
    src = source(text)
    result = rules.recognize(text, src)
    assert [
        (m.id, m.span.start, m.span.end, text[m.span.start : m.span.end], m.entity.kind)
        for m in result.mentions
    ] == [
        ("m1", 28, 33, "18 mm", "MEASUREMENT"),
        ("m2", 34, 39, "liver", "ANATOMY"),
        ("m3", 40, 50, "metastasis", "CONDITION"),
        ("m4", 52, 62, "previously", "TEMPORAL"),
        ("m5", 73, 78, "12 mm", "MEASUREMENT"),
        ("m6", 80, 91, "Oxaliplatin", "DRUG"),
        ("m7", 107, 116, "next week", "TEMPORAL"),
    ]
    graph = ExtractionResult(
        source=src, mentions=result.mentions, reviews=result.reviews, facts=()
    )
    assert graph.facts == result.reviews == result.suppressed == ()
    assert "PrivateSurname" not in result.model_dump_json()
    assert capsys.readouterr() == ("", "")
    assert not caplog.records


def test_ocr_pathology_with_repeated_parts_and_joins_preserves_offsets():
    text = "A. Liver, biopsy: adeno-\ncarcinoma.\nB. Liver, biopsy: no carcinoma."
    result = rules.recognize(text, source(text, "pathology"), ocr=True)
    assert [m.entity.kind for m in result.mentions] == [
        "SPECIMEN",
        "ANATOMY",
        "PROCEDURE",
        "CONDITION",
    ] * 2
    assert [m.entity.part for m in result.mentions if m.entity.kind == "SPECIMEN"] == [
        "A",
        "B",
    ]
    hit = result.mentions[3]
    assert text[hit.span.start : hit.span.end] == "adeno-\ncarcinoma"
    assert hit.detectors == ("dictionary-join-v1",)
    assert not result.reviews


def test_shared_resolver_for_rules_and_extra_detector():
    text = "Segment IV liver lesion."
    result = rules.recognize(
        text,
        source(text, "radiology"),
        extra=[candidate(17, 23, Condition(name="lesion"))],
    )
    assert len(result.mentions) == 2
    assert result.mentions[0].entity == Anatomy(site="liver", segment="IV")
    assert result.mentions[1].detectors == ("dictionary-v1", "model-v1")
    assert [s.candidate.entity for s in result.suppressed] == [Anatomy(site="liver")]


def test_unknown_units_go_to_review_and_ocr_digit_is_not_corrected():
    text = "CEA: 98 ng/mL. CEA: 8.2"
    result = rules.recognize(text, source(text, "ocr"))
    assert [
        m.entity.value for m in result.mentions if m.entity.kind == "MEASUREMENT"
    ] == [Decimal(98), Decimal("8.2")]
    assert [(r.focus, r.reason) for r in result.reviews] == [("m4", "unknown_unit")]


def test_reject_text_length_mismatch():
    with pytest.raises(ValueError, match="length"):
        rules.recognize("CEA", source("longer"))


@pytest.mark.parametrize("text", ["CEA: 9.8ng/mL", "CEA  9.8 ng/mL", "CEA:9.8 ng/mL"])
def test_compact_cea(text):
    assert detected(text) == [
        (text[text.index("9") :], Measurement(value=Decimal("9.8"), unit="ng/mL"))
    ]


@pytest.mark.parametrize(
    "text",
    [
        "CEA: 98mg/L",
        "CEA 1e3 mg/L",
        "CEA 3-5",
        "CEA 2 x 3 cm",
        "4 mm x 6 mm",
        "9 . 8 ng/mL",
        "2 to 4 mm",
        "2 cm by 3 cm",
        "< 1.5 cm",
        "1.2-1.6 cm",
    ],
)
def test_unsupported_numeric_expressions_never_yield_a_scalar(text):
    assert not [e for _, e in detected(text) if isinstance(e, Measurement) and e.unit]


def test_conflicting_specimen_and_anatomy_are_pending():
    result = rules.resolve(
        "A. Liver",
        [
            candidate(0, 8, Specimen(part="A", site="bowel")),
            candidate(3, 8, Anatomy(site="liver")),
        ],
    )
    assert len(result.reviews) == 2


def test_invalid_part_never_becomes_an_unmarked_specimen():
    assert detected("27. Liver biopsy\nLiver biopsy", pathology=True) == []


def test_no_alias_silently_overwrites_a_competing_entry():
    assert sum(len(names) for _, names in rules.lexicon.ENTRIES) == len(
        rules.lexicon.ALIASES
    )


@pytest.mark.parametrize(
    "text",
    [
        "CEA 1e3 mg/L",
        "CEA 3-5",
        "CEA 2 x 3 cm",
        "CEA 9 . 8 ng/mL",
        "CEA 123ABC",
        "CEA 9.8.7",
        "CEA 98mg/L",
        "CEA: 9 8 ng/mL",
    ],
)
def test_no_partial_unitless_result_from_damaged_expression(text):
    assert detected(text) == []


def test_unitless_after_colon_can_be_compact():
    assert detected("CEA:9.8") == [
        ("9.8", Measurement(value=Decimal("9.8"), unit=None))
    ]


def test_unmarked_specimen_can_share_exact_span_with_its_anatomy():
    text = "Liver biopsy: adenocarcinoma."
    result = rules.recognize(text, source(text, "pathology"))
    assert not result.reviews
    assert {m.entity.kind for m in result.mentions if m.span.start == 0} == {
        "SPECIMEN",
        "ANATOMY",
    }


@pytest.mark.parametrize(
    "text",
    [
        "increased to 18 mm",
        "18 mm. 12 mm previously",
        "18 mm, 12 mm previously",
        "18 mm by CT",
        "measured 18 mm on follow-up",
    ],
)
def test_normal_prose_does_not_turn_scalars_into_ranges(text):
    assert [s for s, e in detected(text) if e.kind == "MEASUREMENT"] == (
        ["18 mm", "12 mm"] if "12 mm" in text else ["18 mm"]
    )


@pytest.mark.parametrize(
    "text", ["CEA: 98.2", "CEA  98", "CEA 3 ng/mL", "CEA 9.8 ng / mL", "CEA 98 ng/mL"]
)
def test_number_can_never_be_read_as_a_smaller_suffix(text):
    [(surface, entity)] = detected(text)
    assert surface == text[text.index(next(c for c in text if c.isdigit())) :]
    assert entity.value == Decimal(surface.split()[0])


def test_date_does_not_reinterpret_decimal_and_accession_as_year():
    assert detected("SYN-2018 2020.5 ng/mL") == [
        ("2020.5 ng/mL", Measurement(value=Decimal("2020.5"), unit="ng/mL"))
    ]
    assert detected("1.2025 cm") == [
        ("1.2025 cm", Measurement(value=Decimal("1.2025"), unit="cm"))
    ]


@pytest.mark.parametrize(
    "text",
    [
        "2x 3 cm",
        "2 x3 mm",
        "4mm x 6mm",
        "2.1 cm x 3.2 cm",
        "2 × 3 cm",
        "9.8 ± 0.3 ng/mL",
        "2 - 3 mm",
    ],
)
def test_compact_dimensions_and_uncertainty_are_not_point_values(text):
    assert detected(text) == []


def test_no_standalone_year_inside_damaged_numeric_text():
    assert detected("9. 2025 ng/mL") == []


def test_measurement_merge_preserves_scale_and_groups_numerically_equal_variants():
    text = "1.00 cm"

    def value(number, detector):
        return candidate(
            0, len(text), Measurement(value=Decimal(number), unit="cm"), detector
        )

    candidates = [
        value("1", "a"),
        value("1.00", "scalar-v1"),
        value("1.01", "c"),
        value("1.0", "d"),
    ]
    result = rules.resolve(text, candidates)
    assert len(result.mentions) == 2
    assert {str(m.entity.value) for m in result.mentions} == {"1.00", "1.01"}
    assert {m.detectors for m in result.mentions} == {("a", "d", "scalar-v1"), ("c",)}
    assert len(result.reviews) == 2
    assert (
        rules.resolve(text, reversed(candidates)).model_dump_json()
        == result.model_dump_json()
    )

"""Synthetic phrasing variants beyond the frozen clinical challenge set."""

import pytest

from clinical_evidence.extraction.assertion import detect_assertions
from clinical_evidence.extraction.clinical import Source
from clinical_evidence.extraction.relations import link
from clinical_evidence.extraction.rules import recognize


def interpret(text, kind="pathology"):
    source = Source(
        document_id="syn-context-review",
        revision=1,
        origin="synthetic",
        kind=kind,
        text_length=len(text),
        extractor_version="rules-v1",
    )
    return detect_assertions(text, source, recognize(text, source))


def extract(text, kind="pathology"):
    return link(text, interpret(text, kind)).extraction


def polarities(text, kind="pathology"):
    ctx = interpret(text, kind)
    entities = {m.id: m.entity for m in ctx.mentions}
    assert not ctx.reviews
    return [(entities[d.focus].name, d.assertion.polarity) for d in ctx.decisions]


BOWEL = "A. Sigmoid colon, resection: "


@pytest.mark.parametrize(
    "phrase",
    [
        "Zero of fifteen lymph nodes are positive for carcinoma.",
        "0 of the 12 lymph nodes are positive for carcinoma.",
        "0 of 12 regional lymph nodes involved by carcinoma.",
        "None of the 12 identified lymph nodes are positive.",
        "0/12 nodes involved with carcinoma.",
    ],
)
def test_zero_involved_nodes_cannot_be_read_as_positive(phrase):
    assert polarities(BOWEL + phrase) == [("nodal_spread", "negative")]


@pytest.mark.parametrize(
    "phrase",
    [
        "0/0 lymph nodes are negative for carcinoma.",
        "9/8 lymph nodes are negative for carcinoma.",
        "9 of 8 lymph nodes are not involved by carcinoma.",
        "0/0 nodes involved with carcinoma.",
        "Zero of unknown lymph nodes are positive for carcinoma.",
    ],
)
def test_invalid_or_unparsed_count_blocks_the_whole_finding(phrase):
    ctx = interpret(BOWEL + phrase)
    assert ctx.reviews and not ctx.decisions


@pytest.mark.parametrize(
    "phrase, name",
    [
        (BOWEL + "All margins are clear of carcinoma.", "margin_involvement"),
        (
            "A. Lymph nodes, resection: No lymph nodes are involved with adenocarcinoma.",
            "nodal_spread",
        ),
        ("A. Lymph nodes, negative for carcinoma.", "nodal_spread"),
    ],
)
def test_specific_negation_consumes_the_cancer_mention(phrase, name):
    assert polarities(phrase) == [(name, "negative")]


@pytest.mark.parametrize(
    "phrase, cancer, finding",
    [
        (
            "Invasive adenocarcinoma with negative margins.",
            "adenocarcinoma",
            "margin_involvement",
        ),
        (
            "Metastatic carcinoma with absent nodal involvement.",
            "carcinoma",
            "nodal_spread",
        ),
        ("Carcinoma with uninvolved lymph nodes.", "carcinoma", "nodal_spread"),
    ],
)
def test_prenominal_status_does_not_modify_the_primary(phrase, cancer, finding):
    assert polarities(BOWEL + phrase) == [(cancer, "positive"), (finding, "negative")]


@pytest.mark.parametrize(
    "text,axis,value",
    [
        ("Liver metastasis, negative.", "polarity", "negative"),
        ("Liver metastasis, suspected.", "certainty", "possible"),
        ("Liver metastasis, now absent.", "polarity", "negative"),
        ("The 18 mm liver metastasis is currently absent.", "polarity", "negative"),
        (
            "A 12 mm colon adenocarcinoma was previously resected in 2018.",
            "temporality",
            "historical",
        ),
        ("Carcinoma — insufficient tissue.", "adequacy", "insufficient"),
        ("Patient never had carcinoma.", "polarity", "negative"),
    ],
)
def test_backward_and_directional_modifiers(text, axis, value):
    ctx = interpret(text, "note")
    conditions = {m.id for m in ctx.mentions if m.entity.kind == "CONDITION"}
    (claim,) = [d.assertion for d in ctx.decisions if d.focus in conditions]
    assert getattr(claim, axis) == value


@pytest.mark.parametrize(
    "text",
    [
        "No further oxaliplatin planned for next week.",
        "No new oxaliplatin scheduled for next week.",
        "No definite oxaliplatin planned for next week.",
    ],
)
def test_condition_only_cues_cannot_hide_drug_negation(text):
    ctx = interpret(text, "note")
    if ctx.reviews:
        assert not ctx.decisions
    else:
        (decision,) = ctx.decisions
        assert (
            decision.assertion.polarity == "negative"
            and decision.assertion.intent == "unknown"
        )


@pytest.mark.parametrize(
    "text",
    [
        "No lesion, e.g. carcinoma.",
        "No lesion, i.e. carcinoma.",
        "No evidence of a liver lesion and a colon metastasis.",
    ],
)
def test_coordinated_negative_phrases_and_examples(text):
    assert [p for _, p in polarities(text, "note")] == ["negative", "negative"]


def test_tnm_stage_does_not_trigger_ocr_negation_review():
    assert polarities(BOWEL + "pT3 N0 invasive adenocarcinoma.") == [
        ("adenocarcinoma", "positive")
    ]


@pytest.mark.parametrize(
    "text",
    [
        "Unlikely to represent liver metastasis.",
        "CEA 98 ng/mL?",
        "Oxaliplatin planned for next week?",
        "Not positive for carcinoma.",
    ],
)
def test_uncertainty_never_becomes_a_definite_positive(text):
    ctx = interpret(text, "note")
    assert ctx.decisions or ctx.reviews
    assert all(
        (d.assertion.polarity, d.assertion.certainty) != ("positive", "definite")
        for d in ctx.decisions
    )


def test_not_free_of_is_not_a_clear_margin_or_a_separate_tumor():
    ctx = interpret(BOWEL + "Margins are not free of carcinoma.")
    if ctx.reviews:
        assert not ctx.decisions
    else:
        assert polarities(BOWEL + "Margins are not free of carcinoma.") == [
            ("margin_involvement", "positive")
        ]


@pytest.mark.parametrize(
    "conclusion",
    [
        "C. Liver biopsy.\nCarcinoma in one of the three specimens.",
        "C. Liver biopsy.\nCarcinoma in one of 3 samples.",
        "Adenocarcinoma is present. Margins are clear. The involved part cannot be identified.",
    ],
)
def test_ambiguous_specimen_never_inherits_last_header(conclusion):
    result = extract("A. Liver biopsy.\nB. Liver biopsy.\n" + conclusion)
    cancers = {
        m.id
        for m in result.mentions
        if getattr(m.entity, "name", None) in {"adenocarcinoma", "carcinoma"}
    }
    assert cancers and not any(f.focus in cancers for f in result.facts)
    assert {r.focus for r in result.reviews if r.reason == "ambiguous_part"} >= cancers


@pytest.mark.parametrize(
    "phrase", ["Grade 1 or 2 adenocarcinoma.", "Either adenocarcinoma or carcinoma."]
)
def test_grade_and_diagnosis_alternatives_do_not_make_the_specimen_ambiguous(phrase):
    result = extract("A. Liver biopsy: " + phrase)
    assert not any(r.reason == "ambiguous_part" for r in result.reviews)
    assert result.facts or result.reviews


def targets(result, role):
    by_id = {m.id: m.entity for m in result.mentions}
    return [
        by_id[r.target] for f in result.facts for r in f.relations if r.kind == role
    ]


@pytest.mark.parametrize(
    "text,site,segment",
    [
        ("A. Liver biopsy: Segment VI liver lesion.", "liver", "VI"),
        ("A. Liver biopsy: Liver metastasis.", "liver", None),
        ("A. Sigmoid colon, resection: Colon adenocarcinoma.", "colon", None),
    ],
)
def test_compatible_location_does_not_compete_with_specimen(text, site, segment):
    result = extract(text)
    (anatomy,) = targets(result, "LOCATED_IN")
    assert anatomy.segment == segment
    assert anatomy.site in ({"colon", "sigmoid_colon"} if site == "colon" else {site})
    assert len(targets(result, "FOUND_IN_SPECIMEN")) == 1


def test_incompatible_local_site_is_not_silently_preferred():
    result = extract("A. Liver biopsy: Colon adenocarcinoma.")
    assert not targets(result, "LOCATED_IN")


def test_comparison_does_not_assign_a_colon_size_to_the_liver():
    result = extract(
        "Liver lesion measures 18 mm, previously 12 mm in the colon.", "radiology"
    )
    assert [m.value for m in targets(result, "HAS_MEASUREMENT")] == [18]
    assert any(r.reason == "ambiguous_link" for r in result.reviews)


def test_postnominal_anatomy_accepts_the_full_recognized_site():
    result = extract("Lesion in the sigmoid colon measures 18 mm.", "radiology")
    assert [m.value for m in targets(result, "HAS_MEASUREMENT")] == [18]
    assert [m.site for m in targets(result, "LOCATED_IN")] == ["sigmoid_colon"]


def test_longer_cues_cannot_silence_a_different_target_kind():
    from clinical_evidence.extraction.context_rules import RULES

    examples = {
        "DRUG": "oxaliplatin",
        "CONDITION": "carcinoma",
        "TEST": "CEA",
        "MEASUREMENT": "12 mm",
    }
    for longer in RULES:
        for shorter in RULES:
            if longer.phrase[: len(shorter.phrase)] != shorter.phrase:
                continue
            for kind in set(shorter.targets) - set(longer.targets):
                phrase = " ".join(longer.phrase)
                target = examples[kind]
                text = (
                    f"{target} {phrase}"
                    if shorter.direction == "backward"
                    else f"{phrase} {target}"
                )
                ctx = interpret(text, "note")
                (focus,) = [m.id for m in ctx.mentions if m.entity.kind == kind]
                assert any(
                    mid == focus and cue.span.start == text.index(phrase)
                    for mid, cue in ctx.trace
                ), (shorter.phrase, longer.phrase, kind)


def test_disjunction_is_not_two_confirmed_diagnoses():
    result = extract("A. Liver biopsy: Either adenocarcinoma or carcinoma.")
    assert not result.facts
    assert {r.reason for r in result.reviews} == {"uncertain_context"}


def test_retraction_cannot_cross_a_part_boundary():
    result = extract(
        "A. Liver biopsy: carcinoma.\nB. Liver biopsy: carcinoma. The involved part cannot be identified."
    )
    assert [m.part for m in targets(result, "FOUND_IN_SPECIMEN")] == ["A"]


def test_new_site_cannot_erase_more_precise_specimen_segment():
    result = extract("A. Liver segment VI, biopsy: liver metastasis.")
    assert [m.segment for m in targets(result, "LOCATED_IN")] == ["VI"]


def test_conflicting_segments_are_not_interchangeable():
    result = extract("A. Liver segment VI, biopsy: segment IV liver lesion.")
    assert not targets(result, "LOCATED_IN")


@pytest.mark.parametrize(
    "phrase",
    [
        "Zero of twenty-one nodes positive for carcinoma.",
        "Twenty-one of 8 lymph nodes involved with carcinoma.",
        "0 of 14 sampled regional lymph nodes positive for carcinoma.",
        "0 of many pericolic lymph nodes are involved with carcinoma.",
        "0/0 nodes are not involved with carcinoma.",
    ],
)
def test_count_never_falls_through_to_a_positive_claim(phrase):
    ctx = interpret(BOWEL + phrase)
    assert ctx.reviews or ctx.decisions
    assert all(d.assertion.polarity == "negative" for d in ctx.decisions)


@pytest.mark.parametrize(
    "text",
    ["Margins are not  free of carcinoma.", "Margins are not\nfree of carcinoma."],
)
def test_negated_margin_clearance_survives_whitespace(text):
    ctx = interpret(BOWEL + text)
    assert ctx.reviews or ctx.decisions
    assert not any(d.assertion.polarity == "negative" for d in ctx.decisions)


@pytest.mark.parametrize(
    "phrase",
    [
        "0 of 12 lymph nodes identified are positive for carcinoma.",
        "None of 15 lymph nodes examined were involved with adenocarcinoma.",
        "0 of 12 lymph nodes are positive for metastatic carcinoma.",
    ],
)
def test_postnominal_node_modifiers_stay_with_count(phrase):
    assert polarities(BOWEL + phrase) == [("nodal_spread", "negative")]


def test_grade_numbers_remain_grades_even_when_they_match_part_labels():
    r = extract("1. Liver biopsy.\n2. Liver biopsy: Grade 1 or 2 adenocarcinoma.")
    assert [m.part for m in targets(r, "FOUND_IN_SPECIMEN")] == ["2"]


def test_trailing_part_qualification_beyond_intervening_sentence():
    r = extract(
        "A. Liver biopsy.\nB. Liver biopsy: carcinoma. Margins negative. On review, the involved part cannot be identified."
    )
    assert not r.facts and {v.reason for v in r.reviews} == {"ambiguous_part"}


def test_negative_list_with_a_size_does_not_invert_the_second_diagnosis():
    ctx = interpret(
        "No evidence of a liver lesion and a colon metastasis measuring 12 mm.", "note"
    )
    cond = {m.id for m in ctx.mentions if m.entity.kind == "CONDITION"}
    assert [d.assertion.polarity for d in ctx.decisions if d.focus in cond] == [
        "negative",
        "negative",
    ]

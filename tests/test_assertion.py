"""Small synthetic minimal pairs. No reference labels or real inputs."""

import pytest

from clinical_evidence.extraction import assertion
from clinical_evidence.extraction.clinical import Source
from clinical_evidence.extraction.rules import recognize


def source(text, kind="note"):
    return Source(
        document_id="syn-scope",
        revision=1,
        origin="synthetic",
        kind=kind,
        text_length=len(text),
        extractor_version="rules-v1",
    )


def scopes(text, kind="note"):
    doc = source(text, kind)
    return assertion.scopes(text, doc, recognize(text, doc))


def read(text, span):
    return text[span.start : span.end] if span else None


@pytest.mark.parametrize(
    "separator",
    [
        ". ",
        "; ",
        ", but ",
        " however ",
        " although ",
        " and now ",
        ", previously ",
        " and a new ",
    ],
)
def test_local_reset(separator):
    text = "No carcinoma" + separator + "lesion"
    left, right = scopes(text)
    assert read(text, left.span) == "No carcinoma"
    assert "lesion" in read(text, right.span)
    assert right.span.start >= left.span.end


@pytest.mark.parametrize(
    "text",
    [
        "No carcinoma or metastasis",
        "No carcinoma and metastasis",
        "No carcinoma, metastasis or lesions",
        "Negative for\ncarcinoma",
        "A 9.8 mm lesion",
        "Dr. Jones noted a lesion",
    ],
)
def test_keep_coordination_decimals_abbreviations_and_wraps(text):
    (only,) = scopes(text)
    assert read(text, only.span) == text


def test_section_persists_but_local_cues_do_not():
    text = "FAMILY HISTORY\nNo carcinoma. Liver lesion.\nAssessment: Carcinoma."
    a, b, c = scopes(text)
    assert a.header == b.header and read(text, b.header) == "FAMILY HISTORY"
    assert read(text, c.header) == "Assessment"
    assert read(text, b.span) == "Liver lesion"


def test_specimen_scope_survives_sentences_and_resets_without_punctuation():
    text = "Final diagnosis\nA. Liver biopsy: No carcinoma. No lesion\nB. Liver biopsy: Carcinoma."
    a, second, b = scopes(text, "pathology")
    assert a.part == second.part != b.part
    assert read(text, a.part) == "A. Liver"
    assert read(text, b.part) == "B. Liver"
    assert read(text, b.span).startswith("B. Liver")


def test_unknown_part_is_still_a_boundary():
    text = "A. Liver biopsy: Negative for\nB. Unrecognized tissue: Carcinoma"
    a, b = scopes(text, "pathology")
    assert a.part and b.part is None
    assert "Negative" not in read(text, b.span)


def run(text, kind="note", extra=()):
    doc = source(text, kind)
    return assertion.detect_assertions(text, doc, recognize(text, doc, extra=extra))


def claims(text, kind="note"):
    result = run(text, kind)
    assert not result.reviews
    return [d.assertion for d in result.decisions]


@pytest.mark.parametrize(
    "text,polarity,certainty",
    [
        ("Carcinoma is present.", "positive", "definite"),
        ("Carcinoma is absent.", "negative", "definite"),
        ("Carcinoma was ruled out.", "negative", "definite"),
        ("Carcinoma was not identified.", "negative", "definite"),
        ("Negative for\ncarcinoma.", "negative", "definite"),
        ("No evidence of liver metastasis.", "negative", "definite"),
        ("Cannot exclude carcinoma.", "positive", "possible"),
        ("Carcinoma cannot be excluded.", "positive", "possible"),
        ("Suspicious for carcinoma.", "positive", "possible"),
        ("Carcinoma remains possible.", "positive", "possible"),
        ("Possible liver metastasis.", "positive", "possible"),
        ("Carcinoma not seen.", "negative", "definite"),
    ],
)
def test_local_modifiers(text, polarity, certainty):
    (a,) = claims(text)
    assert (a.polarity, a.certainty) == (polarity, certainty)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("No carcinoma or metastasis.", ["negative", "negative"]),
        ("No carcinoma and no metastasis.", ["negative", "negative"]),
        ("No carcinoma. Metastasis present.", ["negative", "positive"]),
        ("Carcinoma absent but metastasis present.", ["negative", "positive"]),
        ("No carcinoma, however metastasis is present.", ["negative", "positive"]),
        ("No carcinoma and a new lesion is present.", ["negative", "positive"]),
        ("No carcinoma and metastasis is present.", ["negative", "positive"]),
        ("Carcinoma present and metastasis absent.", ["positive", "negative"]),
    ],
)
def test_coordination(text, expected):
    assert [a.polarity for a in claims(text)] == expected


@pytest.mark.parametrize(
    "text",
    [
        "No change in known metastasis.",
        "No significant interval change in liver metastasis.",
        "Carcinoma is present and absent.",
        "Rule out metastasis.",
        "Carcinoma?",
        "No definite carcinoma.",
        "If carcinoma is found.",
        "Carcinoma is not excluded.",
    ],
)
def test_no_unsafe_default(text):
    r = run(text)
    assert not r.decisions
    assert [(v.focus, v.reason) for v in r.reviews] == [
        ("m1" if "liver" not in text else "m2", "uncertain_context")
    ]


def test_scope_and_rule_provenance():
    text = "α PrivateSentinel No evidence of carcinoma, but a lesion is present."
    result = run(text)
    left, right = result.decisions
    (cue,) = left.applied_cues
    assert read(text, cue.span) == "No evidence of"
    assert read(text, cue.scope) == "carcinoma"
    assert left.assertion.cues == (cue.span,)
    assert cue.rule_id and result.version == "context-v1"
    assert right.assertion.polarity == "positive"
    assert "privatesentinel" not in repr(result).casefold()
    assert result == run(text)


@pytest.mark.parametrize(
    "text,person,time",
    [
        ("Family history: Colon carcinoma.", "family", "unknown"),
        ("Mother had suspected colon carcinoma in 2018.", "family", "historical"),
        (
            "Past medical history: Colon carcinoma resected in 2018.",
            "patient",
            "historical",
        ),
        ("History of present illness: New liver lesion.", "patient", "current"),
        ("History of liver metastasis.", "patient", "historical"),
        ("Family history of carcinoma.", "family", "unknown"),
        ("Past medical history: Carcinoma now present.", "patient", "current"),
    ],
)
def test_person_and_time(text, person, time):
    (a,) = claims(text)
    assert (a.experiencer, a.temporality) == (person, time)


def test_section_context_and_reset():
    text = "Family history:\nMother had carcinoma. Liver metastasis.\nAssessment: New lesion."
    a, b, c = claims(text)
    assert [v.experiencer for v in (a, b, c)] == ["family", "family", "patient"]
    assert read(text, b.cues[0]) == "Family history"
    assert c.temporality == "current"


def test_family_possible_history_combines_three_axes():
    (a,) = claims("The patient's mother had suspected liver metastasis in 2018.")
    assert (a.experiencer, a.certainty, a.temporality) == (
        "family",
        "possible",
        "historical",
    )


def test_ambiguous_context_only_blocks_the_affected_focus():
    r = run("Carcinoma is present and absent. Lesion is present.")
    assert [d.focus for d in r.decisions] == ["m2"]
    assert [v.focus for v in r.reviews] == ["m1"]


TEXT = (
    "The patient has a suspected 18 mm liver metastasis, previously measuring 12 mm. "
    "Oxaliplatin is planned for next week."
)


def test_same_note_from_recognition_to_assertion():
    result = run(TEXT)
    assert not result.reviews
    assert [d.focus for d in result.decisions] == ["m1", "m3", "m5", "m6"]
    current, finding, prior, drug = [d.assertion for d in result.decisions]
    assert [a.temporality for a in (current, finding, prior, drug)] == [
        "current",
        "current",
        "historical",
        "future",
    ]
    assert [a.certainty for a in (current, finding, prior, drug)] == [
        "definite",
        "possible",
        "definite",
        "definite",
    ]
    assert drug.intent == "planned"
    assert [read(TEXT, s) for s in drug.cues] == ["planned", "next week"]
    assert [read(TEXT, s) for s in prior.cues] == ["previously"]


def test_comparison_does_not_change_finding_time():
    finding, prior, current = claims(
        "Liver lesion previously measured 12 mm and now measures 18 mm.", "radiology"
    )
    assert [a.temporality for a in (finding, prior, current)] == [
        "current",
        "historical",
        "current",
    ]


@pytest.mark.parametrize(
    "text,intent,time",
    [
        ("Oxaliplatin infusion is planned for next week.", "planned", "future"),
        ("Previously planned oxaliplatin.", "planned", "historical"),
        ("Oxaliplatin was planned last week.", "planned", "historical"),
        ("Oxaliplatin infusion was administered today.", "administered", "current"),
        ("Oxaliplatin administered yesterday.", "administered", "historical"),
        ("Administered oxaliplatin today.", "administered", "current"),
        ("Oxaliplatin.", "unknown", "unknown"),
    ],
)
def test_intent_needs_its_own_evidence(text, intent, time):
    (a,) = claims(text)
    assert (a.intent, a.temporality) == (intent, time)


@pytest.mark.parametrize(
    "text",
    [
        "Oxaliplatin was not administered.",
        "No oxaliplatin was administered.",
        "Oxaliplatin was never administered.",
        "Oxaliplatin not given today.",
    ],
)
def test_negative_administration(text):
    (a,) = claims(text)
    assert a.polarity == "negative" and a.intent == "unknown"


@pytest.mark.parametrize(
    "text",
    [
        "Oxaliplatin administration was considered.",
        "Oxaliplatin infusion cancelled.",
        "Oxaliplatin will be administered next week.",
        "Oxaliplatin may be administered.",
        "Oxaliplatin administered next week.",
        "Oxaliplatin planned and administered.",
        "If indicated, oxaliplatin should be administered.",
        "Oxaliplatin was held.",
        "Plan: Administered oxaliplatin.",
        "Family history: Mother was administered oxaliplatin.",
        "Oxaliplatin discussed. Another drug was administered.",
        "Oxaliplatin was ordered and another drug administered.",
        "Oxaliplatin was not actually administered.",
        "Oxaliplatin to be administered.",
        "No plan to give oxaliplatin.",
        "Oxaliplatin previously considered but not given.",
    ],
)
def test_never_infer_treatment_from_intention_or_wrong_target(text):
    r = run(text)
    assert r.reviews or r.decisions
    assert all(d.assertion.intent != "administered" for d in r.decisions)


@pytest.mark.parametrize(
    "text",
    [
        "Insufficient tissue to assess for carcinoma.",
        "Inadequate material for carcinoma.",
        "Tissue insufficient to evaluate carcinoma.",
    ],
)
def test_insufficient_is_neither_positive_nor_negative(text):
    (a,) = claims(text, "pathology")
    assert (a.polarity, a.certainty, a.adequacy) == (
        "unknown",
        "unknown",
        "insufficient",
    )


def test_unknown_unit_and_incompatible_candidates_remain_pending():
    from clinical_evidence.extraction.clinical import Condition, Span
    from clinical_evidence.extraction.rules import Candidate

    text = "Carcinoma. CEA 9.8"
    extra = Candidate(
        span=Span(start=0, end=9), entity=Condition(name="lesion"), detector="test-v1"
    )
    doc = source(text)
    recognition = recognize(text, doc, extra=(extra,))
    output = assertion.detect_assertions(text, doc, recognition)
    assert output.reviews == recognition.reviews and len(output.reviews) == 3
    assert [d.focus for d in output.decisions] == ["m3"]


def test_source_guard():
    with pytest.raises(ValueError, match="length"):
        assertion.detect_assertions("x", source(TEXT), recognize(TEXT, source(TEXT)))


def test_repeated_treatment_mentions_have_separate_evidence():
    a, b = claims("Oxaliplatin planned next week. Oxaliplatin administered today.")
    assert [a.intent, b.intent] == ["planned", "administered"]


def test_repeated_drug_no_nearest_guess():
    r = run("Oxaliplatin or oxaliplatin administered today.")
    assert not any(d.assertion.intent == "administered" for d in r.decisions)


def test_one_section_does_not_inherit_the_previous_revision():
    run("Family history: Insufficient tissue for carcinoma.")
    (a,) = claims("Carcinoma present.")
    assert a.experiencer == "patient" and a.adequacy == "not_applicable"


def test_specific_time_cue_does_not_label_two_different_sizes():
    a, b = claims("Previously 12 mm, now 18 mm.")
    assert a.temporality == "historical" and b.temporality == "current"


def test_explicit_administration_in_past_tense_is_historical_without_today():
    (a,) = claims("Oxaliplatin was administered.")
    assert a.intent == "administered" and a.temporality == "historical"


def findings(result):
    by_id = {m.id: m for m in result.mentions}
    return [
        (by_id[d.focus].entity.name, d.assertion.polarity) for d in result.decisions
    ]


def test_two_parts_in_one_document():
    text = "Final diagnosis\nA. Liver biopsy: Metastatic adenocarcinoma.\nB. Liver biopsy: Negative for carcinoma."
    r = run(text, "pathology")
    assert findings(r) == [("adenocarcinoma", "positive"), ("carcinoma", "negative")]
    assert not r.reviews


def test_margin_negation_never_becomes_a_second_primary_finding():
    text = "A. Sigmoid colon, resection: Adenocarcinoma. All margins are free of carcinoma."
    doc = source(text, "pathology")
    original = recognize(text, doc)
    r = assertion.detect_assertions(text, doc, original)
    assert findings(r) == [
        ("adenocarcinoma", "positive"),
        ("margin_involvement", "negative"),
    ]
    assert r.mentions[: len(original.mentions)] == original.mentions
    d = r.decisions[-1]
    assert set(d.support) == {
        m.id for m in original.mentions if m.span.start >= text.index("margins")
    }
    assert read(text, d.assertion.cues[0]) == "free of"
    assert r.mentions[-1].detectors == ("context-v1",)
    assert read(text, r.mentions[-1].span) == "margins are free of carcinoma"


@pytest.mark.parametrize(
    "text,name,polarity",
    [
        ("Carcinoma involves the margin.", "margin_involvement", "positive"),
        ("Margins negative for carcinoma.", "margin_involvement", "negative"),
        ("Margins are clear.", "margin_involvement", "negative"),
        ("Margins involved by adenocarcinoma.", "margin_involvement", "positive"),
        ("Lymph nodes negative for carcinoma.", "nodal_spread", "negative"),
        ("Zero of eight nodes involved.", "nodal_spread", "negative"),
        ("Two of eight nodes involved.", "nodal_spread", "positive"),
        ("0 of 12 lymph nodes are involved.", "nodal_spread", "negative"),
        ("2/12 nodes positive for carcinoma.", "nodal_spread", "positive"),
        ("0 of 6 lymph nodes involved by carcinoma.", "nodal_spread", "negative"),
    ],
)
def test_specific_target_only(text, name, polarity):
    r = run(text, "pathology")
    assert not r.reviews
    assert findings(r) == [(name, polarity)]


@pytest.mark.parametrize(
    "text",
    [
        "No lymph nodes examined.",
        "Zero of zero nodes involved.",
        "0/0 nodes positive.",
        "9 of 8 nodes involved.",
        "0 nodes examined.",
        "No lymph nodes submitted.",
        "12 nodes examined.",
    ],
)
def test_no_evaluable_node_result(text):
    assert not run(text, "pathology").decisions


def test_hedged_specific_target():
    r = run("Cannot exclude nodal involvement.", "pathology")
    assert findings(r) == [("nodal_spread", "positive")]
    assert r.decisions[0].assertion.certainty == "possible"


def test_repeated_findings_have_distinct_ids_and_independent_part_context():
    r = run(
        "A. Colon resection: Margins clear.\nB. Colon resection: Margins involved.",
        "pathology",
    )
    assert findings(r) == [
        ("margin_involvement", "negative"),
        ("margin_involvement", "positive"),
    ]
    assert len({m.id for m in r.mentions}) == len(r.mentions)


def test_supported_construction_cannot_bypass_an_existing_review():
    from clinical_evidence.extraction.clinical import Review

    text = "Margins free of carcinoma."
    doc = source(text, "pathology")
    recognized = recognize(text, doc)
    pending = Review(focus=recognized.mentions[-1].id, reason="uncertain_context")
    r = assertion.detect_assertions(
        text, doc, recognized.model_copy(update={"reviews": (pending,)})
    )
    assert pending in r.reviews and not r.decisions


def test_no_guess_at_specimen_linkage():
    r = run(
        "A. Liver biopsy.\nB. Liver biopsy.\nCarcinoma present in one of the two specimens.",
        "pathology",
    )
    assert findings(r) == [("carcinoma", "positive")]
    assert not hasattr(r.decisions[0], "relations")


def test_synthetic_hybrid_uses_same_scope_engine():
    from clinical_evidence.extraction.hybrid import recognize_hybrid
    from clinical_evidence.extraction.inference import LocalClinicalNER

    def tokenizer(text, **kwargs):
        return {"input_ids": [0, 1], "offset_mapping": [(34, 39), (40, 44)]}

    model = LocalClinicalNER(
        tokenizer,
        lambda rows: [
            [("B-Biological_structure", 0.99), ("B-Sign_symptom", 0.99)] for row in rows
        ],
        batch_size=1,
    )
    doc = source(TEXT)
    hybrid = recognize_hybrid(TEXT, doc, model)
    result = assertion.detect_assertions(TEXT, doc, hybrid.recognition)
    assert result.decisions == run(TEXT).decisions
    assert len(result.mentions[1].detectors) == 2


def test_lexicon_has_one_effect_per_literal():
    from clinical_evidence.extraction.context_rules import RULES

    assert len({r.phrase for r in RULES}) == len(RULES)


@pytest.mark.parametrize(
    "text",
    [
        "No carcinoma or a lesion.",
        "No carcinoma or new lesion.",
        "No carcinoma or metastasis was seen.",
        "No carcinoma and metastasis were seen.",
    ],
)
def test_coordination_has_no_new_assertive_predicate(text):
    assert [a.polarity for a in claims(text)] == ["negative", "negative"]


def test_patient_past_tense_and_family_reset():
    a, b = claims("Mother had carcinoma but the patient had a lesion.")
    assert (a.experiencer, b.experiencer) == ("family", "patient")
    assert a.temporality == b.temporality == "historical"


def test_recognizer_cannot_supply_scrambled_offsets():
    doc = source(TEXT)
    recognized = recognize(TEXT, doc)
    with pytest.raises(ValueError, match="order"):
        assertion.detect_assertions(
            TEXT,
            doc,
            recognized.model_copy(update={"mentions": recognized.mentions[::-1]}),
        )


@pytest.mark.parametrize(
    "text", ["No nodal involvement.", "No evidence of nodal involvement."]
)
def test_noun_phrase_gets_external_polarity(text):
    r = run(text, "pathology")
    assert findings(r) == [("nodal_spread", "negative")]


def test_margin_status_cannot_negate_same_clause_cancer():
    r = run("Adenocarcinoma with margins negative.", "pathology")
    assert findings(r) == [
        ("adenocarcinoma", "positive"),
        ("margin_involvement", "negative"),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "Zero of zero nodes involved by carcinoma.",
        "9 of 8 lymph nodes involved by carcinoma.",
        "0/0 nodes positive for carcinoma.",
    ],
)
def test_invalid_count_blocks_nested_tumor_claim(text):
    r = run(text, "pathology")
    assert not r.decisions and len(r.reviews) == 1


@pytest.mark.parametrize(
    "text",
    [
        "No evidence of change in carcinoma.",
        "N0 evidence of carcinoma.",
        "Not enough tissue to assess carcinoma.",
        "Carcinoma not ruled out.",
        "Carcinoma is not confirmed.",
        "No carcinoma is suspected.",
        "Metastasis unlikely.",
        "Carcinoma is not present and present.",
        "Plan: Evaluate carcinoma.",
        "Metastasis is possible but not proven.",
    ],
)
def test_unresolved_or_uncertain_does_not_become_a_confirmed_positive(text):
    r = run(text)
    assert r.reviews or r.decisions
    assert all(
        (d.assertion.polarity, d.assertion.certainty) != ("positive", "definite")
        for d in r.decisions
    )


def test_matching_known_ocr_damage_abstains_instead_of_guessing_negative():
    r = run("N0 evidence of carcinoma.", "pathology")
    assert not r.decisions and len(r.reviews) == 1


def test_no_cross_question_scope():
    r = run("Carcinoma? New lesion present.")
    assert [d.focus for d in r.decisions] == ["m2"]
    assert [v.focus for v in r.reviews] == ["m1"]


def test_negated_supporting_evidence_does_not_claim_administered_in_trace():
    (d,) = run("No oxaliplatin was administered.").decisions
    assert all(m.value != "administered" for m in d.applied_cues)


def test_negated_plan_is_never_an_administration():
    (a,) = claims("Oxaliplatin was not planned.")
    assert a.polarity == "negative" and a.intent == "unknown"


def test_comparison_is_local_when_punctuation_missing():
    a, b = claims("Previously 12 mm now 18 mm.")
    assert (a.temporality, b.temporality) == ("historical", "current")


def test_unknown_ocr_part_boundary():
    r = run("A. Liver biopsy: Negative for\nB. Other tissue: Carcinoma.", "pathology")
    assert findings(r) == [("carcinoma", "positive")]


def test_unknown_person_and_conditional_delivery_do_not_default_to_patient():
    for text in (
        "If indicated, oxaliplatin was administered today.",
        "If eligible, then oxaliplatin administered today.",
        "Father: Oxaliplatin administered today.",
    ):
        r = run(text)
        assert not any(d.assertion.intent == "administered" for d in r.decisions)


@pytest.mark.parametrize(
    "text,name,polarity",
    [
        ("No lymph nodes involved.", "nodal_spread", "negative"),
        ("No margins involved.", "margin_involvement", "negative"),
        ("Lymph nodes uninvolved.", "nodal_spread", "negative"),
        (
            "0 of 8 lymph nodes involved by metastatic adenocarcinoma.",
            "nodal_spread",
            "negative",
        ),
        (
            "All margins negative for invasive adenocarcinoma.",
            "margin_involvement",
            "negative",
        ),
        (
            "2 of 8 lymph nodes positive for metastatic carcinoma.",
            "nodal_spread",
            "positive",
        ),
    ],
)
def test_local_status_combinations(text, name, polarity):
    r = run(text, "pathology")
    assert not r.reviews and findings(r) == [(name, polarity)]


@pytest.mark.parametrize(
    "text",
    [
        "If indicated, patient was administered oxaliplatin today.",
        "If approved, today oxaliplatin was given.",
        "If eligible, oxaliplatin administered today.",
        "If indicated, the patient was given oxaliplatin today.",
    ],
)
def test_conditional_clause_is_not_an_administration(text):
    r = run(text)
    assert not any(d.assertion.intent == "administered" for d in r.decisions)


def test_treatment_evidence_preserved_in_restricted_trace():
    r = run("No oxaliplatin was administered.")
    assert {cue.value for focus, cue in r.trace if focus == "m1"} == {
        "negative",
        "administered",
    }


def test_preceding_modifier_does_not_change_subsequent_patient():
    a, b = claims("Mother had carcinoma and the patient has a liver lesion.")
    assert (a.experiencer, b.experiencer) == ("family", "patient")


def test_supported_header_and_decimal_do_not_leak_context():
    text = (
        "FAMILY HISTORY\r\nMother had carcinoma.\r\nCurrent assessment: 1.8 cm lesion."
    )
    a, b, c = claims(text)
    assert a.experiencer == "family"
    assert b.experiencer == c.experiencer == "patient"


def test_repeated_scope_has_no_current_measurement_time_leak():
    a, b, c = claims("Liver lesion measured 18 mm, previously 12 mm.")
    assert [x.temporality for x in (a, b, c)] == ["current", "current", "historical"]


def test_history_of_uncertain_diagnosis_is_not_a_new_condition():
    (a,) = claims("History of suspected carcinoma.")
    assert (a.temporality, a.certainty) == ("historical", "possible")


def test_either_prong_unsettled_should_not_become_a_positive_finding():
    r = run("Carcinoma cannot be ruled out.")
    assert r.decisions[0].assertion.certainty == "possible"


def test_real_hybrid_assertion_parity_on_invented_note():
    import os
    from pathlib import Path

    from clinical_evidence.extraction.hybrid import recognize_hybrid
    from clinical_evidence.extraction.inference import LocalClinicalNER

    if "TEST_NER_DIR" not in os.environ:
        pytest.skip("requires pinned local checkpoint")
    doc = source(TEXT)
    model = LocalClinicalNER.load(Path(os.environ["TEST_NER_DIR"]))
    hybrid = recognize_hybrid(TEXT, doc, model)
    result = assertion.detect_assertions(TEXT, doc, hybrid.recognition)
    assert result.decisions == run(TEXT).decisions
    assert not result.reviews


def test_scratch_tokens_never_survive_in_returned_scopes():
    from dataclasses import asdict

    text = "PrivateSentinel has a suspected liver metastasis."
    result = run(text)
    assert "privatesentinel" not in repr(asdict(result)).casefold()
    assert result.scopes == scopes(text)


@pytest.mark.parametrize(
    "text", ["A. Liver biopsy: Negative for carcinoma.", "A. Colon, margins clear."]
)
def test_cannot_reuse_reserved_context_ids(text):
    doc = source(text, "pathology")
    original = recognize(text, doc)
    first, *remaining = original.mentions
    tampered = original.model_copy(
        update={"mentions": (first.model_copy(update={"id": "ctx1"}), *remaining)}
    )
    with pytest.raises(ValueError, match="mention ID"):
        assertion.detect_assertions(text, doc, tampered)


def test_unassessed_margin_does_not_claim_a_count_error():
    text = "A. Colon: Margins cannot be assessed for carcinoma."
    doc = source(text, "pathology")
    result = assertion.detect_assertions(text, doc, recognize(text, doc))
    assert [cue.value for _, cue in result.trace if cue.axis == "review"] == [
        "unassessed"
    ]

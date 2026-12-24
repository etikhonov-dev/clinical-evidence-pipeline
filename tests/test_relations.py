"""Invented examples. No report access or challenge answer lookup."""

from dataclasses import replace

import pytest

from clinical_evidence.extraction.assertion import detect_assertions
from clinical_evidence.extraction.clinical import Review, Source
from clinical_evidence.extraction.rules import recognize


def interpret(text, kind="note", model=None):
    doc = Source(
        document_id="syn-relations",
        revision=1,
        origin="synthetic",
        kind=kind,
        text_length=len(text),
        extractor_version="rules-v1" if model is None else "hybrid-v1",
    )
    if model is None:
        recognized = recognize(text, doc)
    else:
        from clinical_evidence.extraction.hybrid import recognize_hybrid

        recognized = recognize_hybrid(text, doc, model).recognition
    return detect_assertions(text, doc, recognized)


def run(text, kind="note", model=None):
    from clinical_evidence.extraction.relations import link

    return link(text, interpret(text, kind, model))


def edges(result):
    return {
        (f.focus, r.kind, r.target)
        for f in result.extraction.facts
        for r in f.relations
    }


def parts(result):
    entities = {m.id: m.entity for m in result.extraction.mentions}
    return [
        (
            entities[f.focus].name,
            entities[r.target].part,
            entities[r.target].site,
            f.assertion.polarity,
        )
        for f in result.extraction.facts
        for r in f.relations
        if r.kind == "FOUND_IN_SPECIMEN"
    ]


def test_separate_same_tissue_biopsies():
    text = "Final diagnosis\nA. Liver biopsy: Metastatic adenocarcinoma.\nB. Liver biopsy: Negative for carcinoma."
    result = run(text, "pathology")
    assert parts(result) == [
        ("adenocarcinoma", "A", "liver", "positive"),
        ("carcinoma", "B", "liver", "negative"),
    ]
    assert not result.extraction.reviews


@pytest.mark.parametrize(
    "conclusion",
    [
        "Carcinoma in one of the two specimens.",
        "One of these specimens shows carcinoma.",
        "Adenocarcinoma is present. The involved part cannot be identified.",
        "Either A or B contains carcinoma.",
        "Carcinoma in part A or B.",
        "Carcinoma in specimen A.",
    ],
)
def test_last_active_part_is_not_proof(conclusion):
    text = "A. Liver biopsy.\nB. Liver biopsy.\n" + conclusion
    result = run(text, "pathology")
    assert not result.extraction.facts
    assert [r.reason for r in result.extraction.reviews] == ["ambiguous_part"]
    assert any(d.reason == "ambiguous_part" for d in result.trace)


@pytest.mark.parametrize(
    "text",
    [
        "Carcinoma.",
        "A. Colon biopsy.\nB. Unknown tissue: Carcinoma.",
        "A. Colon biopsy.\nAssessment: Carcinoma.",
        "A. Liver biopsy.\nA. Liver biopsy: Carcinoma.",
    ],
)
def test_missing_unknown_or_repeated_part(text):
    result = run(text, "pathology")
    assert not result.extraction.facts
    assert [r.reason for r in result.extraction.reviews] == ["ambiguous_part"]


@pytest.mark.parametrize("marker,part", [("", "unmarked"), ("1) ", "1"), ("B. ", "B")])
def test_derived_findings_keep_the_parent_across_sentences(marker, part):
    result = run(
        marker
        + "Sigmoid colon, resection: Adenocarcinoma. Margins clear. 0 of 3 nodes positive.",
        "pathology",
    )
    assert parts(result) == [
        ("adenocarcinoma", part, "bowel", "positive"),
        ("margin_involvement", part, "bowel", "negative"),
        ("nodal_spread", part, "bowel", "negative"),
    ]
    assert len(result.extraction.facts) == 3


def test_insufficient_survives_and_independent_part_is_preserved():
    text = "A. Liver biopsy: Insufficient tissue to assess for carcinoma.\nB. Unknown tissue: Carcinoma."
    result = run(text, "pathology")
    assert parts(result) == [("carcinoma", "A", "liver", "unknown")]
    assert result.extraction.facts[0].assertion.adequacy == "insufficient"
    assert result.extraction.reviews[0].reason == "ambiguous_part"


@pytest.mark.parametrize(
    "text",
    [
        "Two liver lesions measuring 12 mm.",
        "A lesion and a metastasis measuring 12 mm.",
        "Two liver lesions were identified. Previously measured 12 mm, now 18 mm.",
        "A liver lesion. 12 mm.",
        "Lesion unrelated text 12 mm.",
        "18 mm.",
    ],
)
def test_no_owner_by_proximity_or_plural_guess(text):
    result = run(text, "radiology")
    measurements = {
        m.id for m in result.extraction.mentions if m.entity.kind == "MEASUREMENT"
    }
    assert (
        measurements
        and {r.focus for r in result.extraction.reviews if r.reason == "ambiguous_link"}
        == measurements
    )
    assert not any(f.focus in measurements for f in result.extraction.facts)
    assert not any(t in measurements for _, _, t in edges(result))


def test_reviewed_parent_cannot_own_a_finding():
    from clinical_evidence.extraction.relations import link

    text = "A. Liver biopsy: Carcinoma."
    ctx = interpret(text, "pathology")
    pending = Review(focus="m1", reason="uncertain_context")
    result = link(text, replace(ctx, reviews=(pending,)))
    assert not result.extraction.facts
    assert {r.reason for r in result.extraction.reviews} == {
        "uncertain_context",
        "ambiguous_part",
    }


NOTE = (
    "The patient has a suspected 18 mm liver metastasis, previously measuring 12 mm. "
    "Oxaliplatin is planned for next week."
)


def sizes(result):
    by_id = {m.id: m.entity for m in result.extraction.mentions}
    return [
        (f.focus, by_id[r.target].value)
        for f in result.extraction.facts
        for r in f.relations
        if r.kind == "HAS_MEASUREMENT"
    ]


@pytest.mark.parametrize(
    "text",
    [
        "18 mm liver lesion.",
        "Lesion measuring 18 mm.",
        "A lesion of 18 mm.",
        "Liver lesion measures 18 mm.",
        "Lesion in the liver measures 18 mm.",
        "A 1.8 cm hepatic lesion.",
        "Lesion: 18 mm.",
    ],
)
def test_direct_size(text):
    result = run(text, "radiology")
    assert len(sizes(result)) == 1 and not result.extraction.reviews
    assert len(result.extraction.facts) == 2


@pytest.mark.parametrize(
    "text",
    [
        "The segment VI liver lesion previously measured 12 mm and now measures 18 mm.",
        "Liver lesion previously 12 mm, now 18 mm.",
        "Liver lesion now 18 mm, previously 12 mm.",
        NOTE,
    ],
)
def test_comparison_has_one_owner_but_two_times(text):
    result = run(text)
    assert not result.extraction.reviews
    assert len(sizes(result)) == 2 and len({owner for owner, _ in sizes(result)}) == 1
    entities = {m.id: m.entity for m in result.extraction.mentions}
    assert {
        (entities[f.focus].value, f.assertion.temporality, entities[r.target].name)
        for f in result.extraction.facts
        if entities[f.focus].kind == "MEASUREMENT"
        for r in f.relations
        if r.kind == "OCCURRED_AT"
    } == (
        {(12, "historical", "previously")}
        if text == NOTE
        else {(12, "historical", "previously"), (18, "current", "now")}
    )


@pytest.mark.parametrize(
    "separator", [". ", "; ", " but ", "\n\n", "\nAssessment: ", "\f", ", however "]
)
def test_no_comparison_across_reset(separator):
    result = run(
        "Liver lesion measures 18 mm" + separator + "previously measuring 12 mm."
    )
    assert sizes(result) == [("m2", 18)]
    assert [r.reason for r in result.extraction.reviews] == ["ambiguous_link"]


def test_each_local_size_keeps_its_own_condition():
    result = run("A 12 mm liver lesion and a colon lesion measuring 25 mm.")
    assert sizes(result) == [("m3", 12), ("m5", 25)]
    assert not result.extraction.reviews


@pytest.mark.parametrize(
    "text",
    [
        "Liver lesions measure 11 mm.",
        "A liver lesion or metastasis measuring 11 mm.",
        "No liver lesion measuring 11 mm.",
        "Liver lesion measuring 11 ng/mL.",
        "Liver lesion and metastasis, previously 11 mm.",
        "Family history: Liver lesion.\nAssessment: 11 mm.",
    ],
)
def test_reject_unsupported_sizes_without_losing_independent_claims(text):
    result = run(text)
    assert not sizes(result)
    assert [r.reason for r in result.extraction.reviews] == ["ambiguous_link"]
    assert result.extraction.facts


def test_cross_experiencer_review():
    from clinical_evidence.extraction.relations import link

    text = "Liver lesion measures 18 mm."
    ctx = interpret(text)
    condition, size = ctx.decisions
    different = replace(
        size, assertion=size.assertion.model_copy(update={"experiencer": "family"})
    )
    result = link(text, replace(ctx, decisions=(condition, different)))
    assert not sizes(result)
    assert result.extraction.reviews == (
        Review(focus=size.focus, reason="ambiguous_link"),
    )


def test_ambiguous_pathology_blocks_dependent_size_only():
    result = run(
        "A. Liver biopsy.\nB. Liver biopsy.\nLesion measuring 12 mm in one of the two specimens. Oxaliplatin planned for next week.",
        "pathology",
    )
    assert {r.reason for r in result.extraction.reviews} == {
        "ambiguous_part",
        "ambiguous_link",
    }
    assert [f.assertion.intent for f in result.extraction.facts] == ["planned"]


def test_full_note_matches_the_hand_built_graph():
    result = run(NOTE)
    assert edges(result) == {
        ("m3", "LOCATED_IN", "m2"),
        ("m3", "HAS_MEASUREMENT", "m1"),
        ("m3", "HAS_MEASUREMENT", "m5"),
        ("m5", "OCCURRED_AT", "m4"),
        ("m6", "OCCURRED_AT", "m7"),
    }
    assert len(result.extraction.facts) == 4 and not result.extraction.reviews
    assert {f.focus: f.assertion for f in result.extraction.facts} == {
        d.focus: d.assertion for d in interpret(NOTE).decisions
    }
    assert all(
        r.cues and r.method.endswith("-v1")
        for f in result.extraction.facts
        for r in f.relations
    )


@pytest.mark.parametrize(
    "text,site",
    [
        ("Possible hepatic metastasis.", "liver"),
        ("No evidence of metastasis in the liver.", "liver"),
        ("A small focus in the liver suspicious for metastasis.", "liver"),
        ("The lesion in the liver measures 13 mm.", "liver"),
        ("Segment VI liver lesion.", "liver"),
        ("Family history: Mother had colon adenocarcinoma in 2017.", "colon"),
        ("Sigmoid colon carcinoma.", "sigmoid_colon"),
    ],
)
def test_local_anatomy(text, site):
    result = run(text)
    by_id = {m.id: m.entity for m in result.extraction.mentions}
    assert [by_id[t].site for _, role, t in edges(result) if role == "LOCATED_IN"] == [
        site
    ]
    if "segment" in text.lower():
        assert by_id["m1"].segment == "VI"


def test_anatomic_roles_are_independent():
    text = "A. Liver biopsy: Metastatic adenocarcinoma of colorectal origin."
    result = run(text, "pathology")
    assert edges(result) == {
        ("m4", "FOUND_IN_SPECIMEN", "m1"),
        ("m4", "LOCATED_IN", "m2"),
        ("m4", "HAS_PRIMARY_ORIGIN", "m5"),
    }
    (origin,) = [
        r
        for r in result.extraction.facts[0].relations
        if r.kind == "HAS_PRIMARY_ORIGIN"
    ]
    assert "origin" in [text[c.start : c.end] for c in origin.cues]


@pytest.mark.parametrize(
    "qualifier",
    [
        "possibly of",
        "of possible",
        "not of",
        "of suspected",
        "likely of",
        "probably of",
    ],
)
def test_origin_has_its_own_uncertainty(qualifier):
    text = f"A. Liver biopsy: Metastatic adenocarcinoma {qualifier} colorectal origin."
    result = run(text, "pathology")
    assert len(parts(result)) == 1 and not result.extraction.reviews
    assert not any(
        role == "HAS_PRIMARY_ORIGIN" or t == "m5" for _, role, t in edges(result)
    )
    assert any(d.reason == "unsupported_origin" for d in result.trace)


@pytest.mark.parametrize(
    "text",
    [
        "Liver metastasis. History of colon cancer.",
        "Liver metastasis in a patient with colorectal cancer.",
        "Liver metastasis.",
        "Liver metastasis of colorectal origin is unlikely.",
        "Liver metastasis of colorectal origin?",
    ],
)
def test_no_origin_from_history_or_unsupported_language(text):
    assert not any(r == "HAS_PRIMARY_ORIGIN" for _, r, _ in edges(run(text)))


def test_two_different_sites_compete_without_erasing_finding():
    result = run("Liver metastasis in the colon.")
    assert len(result.extraction.facts) == 1
    assert not edges(result)
    assert [d.reason for d in result.trace] == ["ambiguous_link", "ambiguous_link"]


@pytest.mark.parametrize(
    "text",
    [
        "Serum CEA   98 ng/mL",
        "CEA: 9.8 ng/mL",
        "CEA = 12 ng/mL",
        "Carcinoembryonic antigen 0.3 ng/mL",
    ],
)
def test_local_lab_row_keeps_source_value(text):
    result = run(text, "ocr")
    assert edges(result) == {("m1", "HAS_RESULT", "m2")}
    assert len(result.extraction.facts) == 2 and not result.extraction.reviews
    assert str(result.extraction.mentions[1].entity.value) in text


@pytest.mark.parametrize(
    "text",
    [
        "CEA\n98 ng/mL",
        "CEA previously reported 98 ng/mL",
        "CEA 12 mm",
        "98 ng/mL",
        "CEA and CEA 9.8 ng/mL",
    ],
)
def test_no_cross_row_or_guessing_lab_result(text):
    result = run(text, "ocr")
    assert not edges(result)
    assert [r.reason for r in result.extraction.reviews] == ["ambiguous_link"]


def test_upstream_unknown_unit_remains_pending():
    result = run("CEA 9.8", "ocr")
    assert not edges(result)
    assert [r.reason for r in result.extraction.reviews] == ["unknown_unit"]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Oxaliplatin infusion is planned for next week.", "planned"),
        ("Oxaliplatin infusion was administered today.", "administered"),
    ],
)
def test_drug_time_preserves_asserted_intent(text, expected):
    result = run(text)
    assert edges(result) == {("m1", "OCCURRED_AT", "m3")}
    assert result.extraction.facts[0].assertion.intent == expected


def test_candidate_order_and_duplicate_support_are_harmless():
    from clinical_evidence.extraction.relation_patterns import propose
    from clinical_evidence.extraction.relations import _resolve

    ctx = interpret(NOTE)
    original = list(propose(NOTE, ctx))
    extra = replace(
        original[0],
        relation=original[0].relation.model_copy(update={"method": "other-v1"}),
    )
    candidates = original + [extra, *original]
    a = _resolve(ctx, candidates)
    b = _resolve(ctx, reversed(candidates))
    assert a == b
    assert edges(a) == edges(run(NOTE))
    assert sum(d.reason == "duplicate_support" for d in a.trace) == 1


def test_competing_owners_withhold_both_edges_and_orphan_time():
    from clinical_evidence.extraction.relation_patterns import propose
    from clinical_evidence.extraction.relations import _resolve

    text = "Lesion measures 18 mm today. Metastasis."
    ctx = interpret(text)
    candidates = list(propose(text, ctx))
    size = next(c for c in candidates if c.relation.kind == "HAS_MEASUREMENT")
    other = replace(size, focus="m4")
    result = _resolve(ctx, [*candidates, other])
    assert result.extraction.reviews == (Review(focus="m2", reason="ambiguous_link"),)
    assert not sizes(result)
    assert not any(
        d.reason == "accepted" and d.candidate.focus == "m2" for d in result.trace
    )
    assert len(result.extraction.facts) == 2


@pytest.mark.parametrize(
    "text",
    [
        "CEA 9.8 ng/mL or 98 ng/mL.",
        "CEA 9.8 ng/mL, 98 ng/mL.",
        "Liver lesion measures 18 mm or 12 mm.",
        "A lesion and a metastasis, previously measuring 12 mm.",
        "Lesion unrelated text, previously 12 mm.",
    ],
)
def test_unresolved_alternatives_do_not_promote_first_or_last_value(text):
    result = run(text)
    assert not any(k in {"HAS_MEASUREMENT", "HAS_RESULT"} for _, k, _ in edges(result))
    assert result.extraction.reviews


@pytest.mark.parametrize(
    "phrase",
    [
        "One of two samples contains carcinoma.",
        "Carcinoma in A or B.",
        "Carcinoma in one of them.",
        "Carcinoma in one specimen only.",
        "Carcinoma present. It is unclear which specimen is involved.",
        "Carcinoma in both specimens.",
    ],
)
def test_explicit_multipart_language_suspends_inheritance(phrase):
    result = run("A. Liver biopsy.\nB. Liver biopsy.\n" + phrase, "pathology")
    assert not result.extraction.facts
    assert [r.reason for r in result.extraction.reviews] == ["ambiguous_part"]


def test_scope_and_revision_guard():
    from clinical_evidence.extraction.relations import link

    with pytest.raises(ValueError, match="length"):
        link(NOTE + "!", interpret(NOTE))


def test_unrelated_sentence_preserves_existing_edges_and_trace_omits_text():
    from dataclasses import asdict

    original = run(NOTE)
    extended = run(NOTE + " PrivateSentinel is a synthetic token.")
    assert edges(original) == edges(extended)
    assert "privatesentinel" not in repr(asdict(extended)).casefold()
    assert original.trace == extended.trace


def test_empty_document():
    result = run("")
    assert (
        not result.extraction.facts
        and not result.trace
        and not result.extraction.reviews
    )


def test_offline_hybrid_uses_the_same_linker():
    import os
    from pathlib import Path

    from clinical_evidence.extraction.inference import LocalClinicalNER

    if "TEST_NER_DIR" not in os.environ:
        pytest.skip("requires pinned local checkpoint")
    hybrid = run(NOTE, model=LocalClinicalNER.load(Path(os.environ["TEST_NER_DIR"])))
    baseline = run(NOTE)
    assert hybrid.extraction.facts == baseline.extraction.facts
    assert hybrid.trace == baseline.trace
    assert not hybrid.extraction.reviews


def test_two_complete_lab_rows_are_independent():
    result = run("CEA 9.8 ng/mL\nCEA 12 ng/mL", "ocr")
    assert edges(result) == {("m1", "HAS_RESULT", "m2"), ("m3", "HAS_RESULT", "m4")}
    assert not result.extraction.reviews


def test_temporal_mention_can_have_ocr_boxes():
    from clinical_evidence.extraction.clinical import OCRBox
    from clinical_evidence.extraction.relations import link

    text = "Oxaliplatin planned for next week."
    ctx = interpret(text)
    drug, time = ctx.mentions
    box = OCRBox(page=1, left=10, top=10, right=50, bottom=20)
    time = time.model_copy(
        update={"span": time.span.model_copy(update={"boxes": (box,)})}
    )
    result = link(text, replace(ctx, mentions=(drug, time)))
    assert edges(result) == {("m1", "OCCURRED_AT", "m2")}
    assert result.extraction.facts[0].relations[0].cues[0].boxes == (box,)


@pytest.mark.parametrize(
    "text",
    [
        "A lesion and a metastasis measuring 12 mm, previously 8 mm.",
        "Liver lesion measuring 12 mm or 9 mm, previously 8 mm.",
    ],
)
def test_bad_initial_assignment_cannot_seed_a_comparison(text):
    result = run(text)
    assert not sizes(result)
    assert result.extraction.reviews


def test_repeated_current_marker_cannot_establish_a_comparison():
    result = run("Liver lesion measures 18 mm, now measures 12 mm.")
    assert sizes(result) == [("m2", 18)]
    assert [r.reason for r in result.extraction.reviews] == ["ambiguous_link"]


def test_blocked_first_measurement_cannot_seed_continuation():
    from clinical_evidence.extraction.relations import link

    text = "Liver lesion measures 18 mm, previously 12 mm."
    ctx = interpret(text)
    result = link(
        text, replace(ctx, reviews=(Review(focus="m3", reason="uncertain_context"),))
    )
    assert not sizes(result)
    assert {r.reason for r in result.extraction.reviews} == {
        "uncertain_context",
        "ambiguous_link",
    }


def test_mixed_part_claim_does_not_invalidate_prior_definite_part():
    text = "A. Liver biopsy: Negative for carcinoma.\nB. Liver biopsy.\nOne of these two biopsies shows carcinoma."
    result = run(text, "pathology")
    assert parts(result) == [("carcinoma", "A", "liver", "negative")]
    assert [r.reason for r in result.extraction.reviews] == ["ambiguous_part"]

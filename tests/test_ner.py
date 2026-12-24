import pytest

from clinical_evidence.extraction.ner import TokenPrediction, decode


def t(a, b, label="O", score=1.0):
    return TokenPrediction(start=a, end=b, label=label, score=score)


def test_wordpieces_whitespace_specials_and_final_flush():
    text = "é 12 mm Oxaliplatin"
    r = decode(
        text,
        [
            t(0, 0),
            t(0, 1),
            t(2, 4, "B-Distance", 0.96),
            t(5, 7, "I-Distance", 0.70),
            t(8, 10, "B-Medication"),
            t(10, 13, "I-Medication"),
            t(13, 15, "I-Medication"),
            t(15, 19, "I-Medication"),
        ],
    )
    a, b = r.proposals
    assert (a.span.start, a.span.end, a.label) == (2, 7, "Distance")
    assert a.min_score == 0.70 and a.mean_score == pytest.approx(0.83)
    assert (b.span.start, b.span.end, b.label) == (8, 19, "Medication")
    assert not r.rejected and text not in repr(r)


def test_orphan_and_type_switch_cannot_create_mentions():
    r = decode(
        "a b c d e",
        [
            t(0, 1, "I-Distance"),
            t(2, 3, "B-Date"),
            t(4, 5, "I-Time"),
            t(6, 7),
            t(8, 9, "I-Time"),
        ],
    )
    assert [p.label for p in r.proposals] == ["Date"]
    assert [(x.token.start, x.reason) for x in r.rejected] == [
        (0, "orphan"),
        (4, "type_switch"),
        (8, "orphan"),
    ]


def test_beginnings_split_and_specials_are_never_evidence():
    r = decode(
        "a b",
        [t(0, 0, "B-Date"), t(0, 1, "B-Time"), t(2, 3, "B-Time"), t(0, 0, "B-Date")],
    )
    assert [p.span.start for p in r.proposals] == [0, 2]
    assert not decode("", []).proposals


@pytest.mark.parametrize("score", [-0.01, 1.1, float("nan"), float("inf")])
def test_bad_score(score):
    with pytest.raises(ValueError):
        t(0, 1, score=score)


@pytest.mark.parametrize("label", ["", "I-", "B", "X-Lab", "outside"])
def test_bad_label(label):
    with pytest.raises(ValueError):
        t(0, 1, label)


@pytest.mark.parametrize(
    "spans", [[(0, 3)], [(1, 1)], [(1, 0)], [(0, 2), (1, 2)], [(1, 2), (0, 1)]]
)
def test_invalid_offsets(spans):
    with pytest.raises(ValueError):
        decode("ab", [t(*pair) for pair in spans])


def test_cannot_join_across_missing_nonspace_tokens():
    with pytest.raises(ValueError):
        decode("a./b", [t(0, 1, "B-Date"), t(3, 4, "I-Date")])

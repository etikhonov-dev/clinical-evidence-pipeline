import os
from pathlib import Path

import pytest

from clinical_evidence.privacy.phi_model import LocalPHI, decode
from clinical_evidence.privacy.privacy import Blocked


def test_bilou_and_unknown_tags():
    hits = decode(
        [
            (0, 2, "B-STAFF"),
            (3, 5, "I-STAFF"),
            (6, 10, "L-STAFF"),
            (11, 12, "O"),
            (13, 15, "U-ID"),
        ]
    )
    assert [(h.span.start, h.span.end, h.category) for h in hits] == [
        (0, 10, "PROVIDER"),
        (13, 15, "ID"),
    ]
    assert decode([(0, 2, "O")]) == ()
    with pytest.raises(Blocked):
        decode([(1, 2, "B-FAKE")])
    with pytest.raises(Blocked):
        decode([(1, 2, "U-ID"), (0, 1, "O")])


@pytest.mark.parametrize(
    "tags",
    [["I-ID"], ["L-ID"], ["B-ID", "O"], ["B-ID", "L-STAFF"], ["B-ID", "B-STAFF"]],
)
def test_broken_chains_still_mask_fragments(tags):
    hits = decode([(i, i + 1, t) for i, t in enumerate(tags)])
    assert all(
        any(h.span.start <= i < h.span.end for h in hits)
        for i, t in enumerate(tags)
        if t != "O"
    )


def test_no_missing_or_changed_artifacts(tmp_path):
    with pytest.raises(Blocked):
        LocalPHI.load(tmp_path)
    (tmp_path / "config.json").write_text("{}")
    with pytest.raises(Blocked):
        LocalPHI.load(tmp_path)


@pytest.mark.skipif(
    not os.getenv("TEST_PHI_DIR"), reason="requires pinned optional PHI model"
)
def test_offline_predictions_and_no_silent_truncation():
    model = LocalPHI.load(Path(os.environ["TEST_PHI_DIR"]))
    text = "Patient: Michael Anderson"
    assert any(h.span.end > 9 for h in model.predict(text))
    with pytest.raises(Blocked):
        model.predict("Michael " * 600)


def test_first_wordpiece_supplies_label_for_whole_original_word():
    from clinical_evidence.privacy.phi_model import word_predictions

    words = word_predictions(
        [None, 0, 0, 1, None],
        [(0, 0), (0, 3), (3, 4), (5, 7), (0, 0)],
        ["O", "U-DATE", "O", "O", "O"],
    )
    assert words == [(0, 4, "U-DATE"), (5, 7, "O")]
    with pytest.raises(Blocked):
        word_predictions([None], [(0, 2)], ["O"])


@pytest.mark.parametrize(
    "offsets", [[(1, 2), (1, 3)], [(0, 1), (2, 2)], [(-1, 1), (2, 3)]]
)
def test_first_piece_order_and_width(offsets):
    from clinical_evidence.privacy.phi_model import word_predictions

    with pytest.raises(Blocked):
        word_predictions([0, 1], offsets, ["O", "O"])


def test_special_piece_resets_word_boundary():
    from clinical_evidence.privacy.phi_model import word_predictions

    assert word_predictions(
        [0, None, 0], [(0, 1), (0, 0), (2, 4)], ["O", "O", "U-ID"]
    ) == [(0, 1, "O"), (2, 4, "U-ID")]

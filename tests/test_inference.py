import os
from pathlib import Path

import pytest

from clinical_evidence.extraction.inference import LocalClinicalNER, verify_labels
from clinical_evidence.extraction.normalization import POLICY


def tokenize(text, **kwargs):
    assert kwargs["return_offsets_mapping"] and not kwargs["add_special_tokens"]
    assert not kwargs["truncation"]
    return {
        "input_ids": list(map(ord, text)),
        "offset_mapping": [(i, i + 1) for i in range(len(text))],
    }


def predict(rows):
    assert all(0 < len(row) <= 510 for row in rows)
    return [
        [
            ({"a": "B-Medication", "b": "I-Medication"}.get(chr(i), "O"), 0.9)
            for i in row
        ]
        for row in rows
    ]


def test_variable_windows_cross_document_batch_and_order():
    batches = []

    def record(rows):
        batches.append([len(x) for x in rows])
        return predict(rows)

    ner = LocalClinicalNER(tokenize, record, batch_size=2)
    texts = ["a", "", "x" * 509 + "ab" + "x" * 530 + "a", "xxab"]
    results = ner.predict_batch(texts)
    assert batches == [[1, 510], [510, 150], [4]]
    assert [[(p.span.start, p.span.end) for p in r.proposals] for r in results] == [
        [(0, 1)],
        [],
        [(509, 511), (1041, 1042)],
        [(2, 4)],
    ]
    assert [(p.span.start, p.span.end) for p in results[2].clipped] == [(509, 510)]
    assert results == tuple(ner.predict(t) for t in texts)


@pytest.mark.parametrize("size", [509, 510, 511, 955, 956, 957, 1410])
def test_complete_coverage_and_no_duplicate_mentions(size):
    text = "x" * 480 + "ab" + "x" * (size - 483) + "a"
    r = LocalClinicalNER(tokenize, predict, batch_size=1).predict(text)
    assert {t.start for w in r.windows for t in w} == set(range(size))
    assert [(p.span.start, p.span.end) for p in r.proposals] == [
        (480, 482),
        (size - 1, size),
    ]


def test_disagreement_in_overlap_retained():
    def different(rows):
        one, two = predict(rows)
        two[34] = ("B-Biological_structure", 0.95)
        return [one, two]

    result = LocalClinicalNER(tokenize, different, batch_size=2).predict(
        "x" * 480 + "a" + "x" * 70
    )
    assert {p.label for p in result.proposals} == {"Medication", "Biological_structure"}


def test_extremely_long_proposal_not_truncated_into_evidence():
    r = LocalClinicalNER(tokenize, predict, batch_size=1).predict("a" + "b" * 520)
    assert not r.proposals and r.clipped and r.rejected


@pytest.mark.parametrize("value", [0, -1, True, 1.5])
def test_bad_batch(value):
    with pytest.raises(ValueError):
        LocalClinicalNER(tokenize, predict, batch_size=value)


@pytest.mark.parametrize("bad", [[], [[]], [[("O", 0.8)] * 3]])
def test_never_silently_drop_or_add_tokens_or_documents(bad):
    with pytest.raises(ValueError):
        LocalClinicalNER(tokenize, lambda rows: bad, batch_size=1).predict("ab")


def test_absent_or_modified_checkpoint_fails_before_load(tmp_path):
    with pytest.raises(FileNotFoundError):
        LocalClinicalNER.load(tmp_path)
    (tmp_path / "config.json").write_text("{}")
    with pytest.raises(ValueError, match="digest"):
        LocalClinicalNER.load(tmp_path)


def test_reject_label_drift_even_at_same_count():
    begin_only = {
        "Sex",
        "Non[biological](Detailed_description",
        "Personal_[back](Biological_structure",
    }
    labels = dict(
        enumerate(
            [
                "O",
                *["B-" + k for k in sorted(POLICY)],
                *["I-" + k for k in sorted(POLICY.keys() - begin_only)],
            ]
        )
    )
    assert len(labels) == 84
    verify_labels(labels)
    with pytest.raises(ValueError, match="label"):
        verify_labels(labels | {3: "B-Wrong"})
    with pytest.raises(ValueError, match="label"):
        verify_labels(labels | {3: labels[4], 4: labels[3]})


@pytest.mark.parametrize("kind", ["directory", "link"])
def test_unexpected_checkpoint_entries(tmp_path, kind):
    if kind == "directory":
        (tmp_path / "unexpected").mkdir()
    else:
        (tmp_path / "unexpected").symlink_to("missing")
    with pytest.raises(ValueError, match="unexpected file"):
        LocalClinicalNER.load(tmp_path)


@pytest.mark.skipif(
    "TEST_NER_DIR" not in os.environ, reason="requires pinned local checkpoint"
)
def test_offline_real_windows_and_batch():
    ner = LocalClinicalNER.load(
        Path(os.environ["TEST_NER_DIR"]), threads=2, batch_size=3
    )
    text = "The patient has a suspected 18 mm liver metastasis, previously measuring 12 mm. Oxaliplatin is planned for next week."
    examples = [
        "18\u200bmm",
        "18\ufeffmm",
        "18\u00admm",
        "oxali\u200bplatin",
        "cafe\u0301 liver",
    ]
    assert len(ner.predict_batch(examples)) == len(examples)
    long = "the " * 508 + "Oxaliplatin. " + "the " * 520 + "liver"
    short, empty, full = ner.predict_batch([text, "", long])
    assert len(full.windows) == 3 and not empty.windows
    assert full.windows[-1][-1].end == len(long)
    assert [t.start for t in full.windows[1][:64]] == [
        t.start for t in full.windows[0][-64:]
    ]
    assert [(t.label, t.start, t.end) for t in short.windows[0]] == [
        (t.label, t.start, t.end) for t in ner.predict(text).windows[0]
    ]
    assert ("Medication", 80, 91) in [
        (p.label, p.span.start, p.span.end) for p in short.proposals
    ]

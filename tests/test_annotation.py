import hashlib
import json

import pytest

from clinical_evidence.evaluation.annotation import (
    Case,
    Study,
    check_sources,
    freeze,
    load_draft,
    save_draft,
    verify,
)

REGION = {"page": 1, "box": [100, 200, 980, 600]}
FACT = {
    "page": 1,
    "part": "A",
    "specimen": "bowel",
    "finding": "carcinoma",
    "assertion": "present",
}


def case(**changes):
    return Case.model_validate(
        {"regions": [REGION], "facts": [FACT], "status": "labeled"} | changes
    )


def study():
    return Study(reports={key: case() for key in ["DEV", "H1", "H2", "H3"]})


def test_valid_review_choices_and_repeat_specimens():
    assert (
        case(facts=[FACT, FACT | {"part": "B", "assertion": "absent"}]).status
        == "labeled"
    )
    assert case(status="no_target", facts=[]).regions
    assert case(status="no_section", facts=[], regions=[]).status == "no_section"
    assert case(facts=[FACT | {"assertion": "uncertain"}]).facts
    assert case(facts=[FACT | {"assertion": "reviewer_unclear"}]).facts


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "labeled", "facts": []},
        {"status": "no_target"},
        {"status": "no_section", "facts": []},
        {"regions": []},
        {"facts": [FACT | {"page": 2}]},
        {"facts": [FACT, FACT]},
        {"regions": [REGION, REGION]},
        {"regions": [REGION | {"box": [500, 300, 450, 700]}]},
        {"regions": [REGION | {"box": [0, 0, 1001, 980]}]},
        {"facts": [FACT | {"part": "FREE TEXT"}]},
        {"comment": "private text"},
    ],
)
def test_bad_annotation_is_rejected(changes):
    with pytest.raises(ValueError) as err:
        case(**changes)
    assert "private text" not in str(err.value)


def test_wrong_report_or_out_of_range_page():
    with pytest.raises(ValueError):
        Study(reports={"DEV": case()})
    with pytest.raises(ValueError):
        Study(
            reports=dict(
                study().reports,
                DEV=case(regions=[REGION | {"page": 2}], facts=[FACT | {"page": 2}]),
            )
        )


def test_draft_is_incomplete_and_freeze_is_exclusive(tmp_path):
    draft = Study.empty()
    save_draft(tmp_path, draft, "pin")
    assert load_draft(tmp_path, "pin") == draft
    with pytest.raises(ValueError):
        freeze(tmp_path, draft, "a" * 64)
    digest = freeze(tmp_path, study(), "a" * 64)
    assert len(digest) == 64
    assert verify(tmp_path, "a" * 64) == digest
    with pytest.raises(FileExistsError):
        freeze(tmp_path, study(), "a" * 64)
    with pytest.raises(ValueError):
        verify(tmp_path, "b" * 64)
    with pytest.raises(FileExistsError):
        save_draft(tmp_path, draft, "pin")
    path = tmp_path / "frozen.json"
    payload = json.loads(path.read_bytes())
    payload["study"]["reports"]["H2"]["facts"][0]["part"] = "D"
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError):
        verify(tmp_path, "a" * 64)


def test_blinded_source_check_is_exact(tmp_path):
    path = tmp_path / "sample.pdf"
    path.write_bytes(b"fixture")
    expected = hashlib.sha256(path.read_bytes()).hexdigest()
    check_sources({"DEV": (path, expected)})
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="DEV"):
        check_sources({"DEV": (path, expected)})


def test_reverse_drag_clip_and_normalize():
    from clinical_evidence.evaluation.annotation import normalized_box

    assert normalized_box((720, 1200), (-3, 380), (800, 1000)) == [0, 380, 900, 1000]


def test_all_four_sources_bound_in_order():
    from pathlib import Path

    from clinical_evidence.evaluation.annotation import sources

    inputs = sources(Path.cwd())
    assert [(k, path.name[:4]) for k, (path, _) in inputs.items()] == [
        ("DEV", "dev."),
        ("H1", "214e"),
        ("H2", "6372"),
        ("H3", "d706"),
    ]
    assert len({pin for _, pin in inputs.values()}) == 4


def test_conflicting_assertions_cannot_both_be_reference_answers():
    with pytest.raises(ValueError):
        case(facts=[FACT, FACT | {"assertion": "absent"}])


def test_draft_rejects_protocol_changes(tmp_path):
    assert load_draft(tmp_path, "pin") == Study.empty()
    save_draft(tmp_path, study(), "pin")
    assert load_draft(tmp_path, "pin") == study()
    with pytest.raises(ValueError):
        load_draft(tmp_path, "new")


def test_freeze_validates_nested_mutations_before_publication(tmp_path):
    changed = study()
    changed.reports["DEV"].regions[0].box[2] = 0
    with pytest.raises(ValueError):
        freeze(tmp_path, changed, "pin")
    assert not list(tmp_path.iterdir())


def test_stale_temporary_file_cannot_lock_out_review(tmp_path):
    stale = tmp_path / "reference.tmp"
    stale.write_bytes(b"unfinished")
    assert freeze(tmp_path, study(), "pin") == verify(tmp_path, "pin")
    assert stale.read_bytes() == b"unfinished"


def test_failed_freeze_cleans_up_and_can_retry(tmp_path, monkeypatch):
    from clinical_evidence.evaluation import annotation

    with monkeypatch.context() as m:
        original = annotation.encode

        def fail_final_write(payload):
            if "sha256" in payload:
                raise OSError("disk full")
            return original(payload)

        m.setattr(annotation, "encode", fail_final_write)
        with pytest.raises(OSError):
            freeze(tmp_path, study(), "pin")
    assert not list(tmp_path.iterdir())
    assert freeze(tmp_path, study(), "pin") == verify(tmp_path, "pin")

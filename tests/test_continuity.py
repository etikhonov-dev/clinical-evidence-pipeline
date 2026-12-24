"""Adversarial release sequences outside the frozen publication suite."""

import json
from datetime import date

import pytest

from clinical_evidence.demos.reconciliation_demo import load_inputs
from clinical_evidence.publication.publication import current, publish, rollback


def build(root, version, day, *names):
    return publish(root, version, load_inputs().select(names), date(2025, 1, day))


def test_rollback_preserves_correction_and_forward_chain(tmp_path):
    original = ("lab", "path")
    complete = (*original, "amend")
    first = build(tmp_path, "R1", 17, *original)
    second = build(tmp_path, "R2", 18, *complete)
    rollback(tmp_path, "R1")
    state = (tmp_path / "CURRENT").read_bytes()
    with pytest.raises(ValueError, match="missing_history"):
        build(tmp_path, "R3", 19, *original)
    with pytest.raises(ValueError, match="stale"):
        build(tmp_path, "R3", 17, *complete)
    assert (tmp_path / "CURRENT").read_bytes() == state
    assert current(tmp_path) == first
    third = build(tmp_path, "R3", 19, *complete)
    assert json.loads((third / "manifest.json").read_bytes())["previous"] == "R2"
    registry = json.loads((third / "lineage.json").read_bytes())["registry"]
    assert registry["lost_support"] == ["e8"] and not registry["eligible"]
    assert rollback(tmp_path, "R2") == second
    assert rollback(tmp_path, "R1") == first
    assert rollback(tmp_path, "R3") == third
    assert not json.loads((tmp_path / "CURRENT").read_bytes())["rollback"]


@pytest.mark.parametrize("names", [("lab", "replay"), ("lab", "lab")])
def test_preserve_archived_evidence_and_receipt_counts(tmp_path, names):
    first = build(tmp_path, "R1", 17, *names)
    with pytest.raises(ValueError, match="missing_history"):
        build(tmp_path, "R2", 18, "lab")
    assert current(tmp_path) == first


def test_equivalent_original_can_replace_not_yet_received_replay(tmp_path):
    build(tmp_path, "R1", 17, "lab", "replay", "amend")
    # Future delivery of amendment never contributed. Original attests to same v1.
    build(tmp_path, "R2", 18, "lab", "path")


def test_missing_head_fails_closed_after_rollback(tmp_path):
    build(tmp_path, "R1", 17, "path")
    build(tmp_path, "R2", 18, "path", "amend")
    rollback(tmp_path, "R1")
    pointer = tmp_path / "CURRENT"
    state = json.loads(pointer.read_bytes())
    state.pop("head", None)
    pointer.write_text(json.dumps(state))
    with pytest.raises(ValueError, match="invalid_current"):
        build(tmp_path, "R3", 19, "path")


def test_missing_receipt_is_a_controlled_history_error(tmp_path):
    build(tmp_path, "R1", 17, "path")
    (tmp_path / "restricted/R1.json").unlink()
    with pytest.raises(ValueError, match="history_drift"):
        build(tmp_path, "R2", 18, "path", "amend")


@pytest.mark.parametrize("failure", ["rename", "receipt_sync", "receipt_write"])
@pytest.mark.parametrize("prior", [False, True])
def test_preseal_failure_releases_only_the_new_receipt(
    tmp_path, monkeypatch, failure, prior
):
    from pathlib import Path

    from clinical_evidence.publication import publication

    if prior:
        first = build(tmp_path, "R1", 17, "path")
    version = "R2" if prior else "R1"
    receipt = tmp_path / "restricted" / f"{version}.json"
    sync, rename, dump = publication._sync, Path.rename, json.dump

    def failed_sync(path):
        if failure == "receipt_sync" and path == receipt:
            raise OSError("injected sync")
        sync(path)

    def failed_rename(path, target):
        if failure == "rename" and target.parent == tmp_path / "releases":
            raise OSError("injected rename")
        return rename(path, target)

    def failed_dump(obj, f, **kw):
        if failure == "receipt_write" and "checksum" in obj:
            f.write("{")
            raise OSError("injected write")
        dump(obj, f, **kw)

    with monkeypatch.context() as patch:
        patch.setattr(publication, "_sync", failed_sync)
        patch.setattr(Path, "rename", failed_rename)
        patch.setattr(json, "dump", failed_dump)
        with pytest.raises(OSError, match="injected"):
            build(tmp_path, version, 18, "path", "amend")
    assert not receipt.exists()
    assert not (tmp_path / "releases" / version).exists()
    if prior:
        assert current(tmp_path) == first
    else:
        assert not (tmp_path / "CURRENT").exists()
    assert build(tmp_path, version, 18, "path", "amend") == current(tmp_path)


def test_dictionary_deliveries_retain_continuity(tmp_path):
    rows = [dict(row) for row in load_inputs().select(["path", "amend"])]
    publish(tmp_path, "R1", rows, date(2025, 1, 17))
    second = publish(tmp_path, "R2", reversed(rows), date(2025, 1, 18))
    with pytest.raises(ValueError, match="missing_history"):
        publish(tmp_path, "R3", rows[:1], date(2025, 1, 19))
    assert current(tmp_path) == second


def test_cutoff_checked_before_previous_release(tmp_path):
    from datetime import datetime

    build(tmp_path, "R1", 17, "lab")
    with pytest.raises(ValueError, match="invalid_cutoff"):
        publish(tmp_path, "R2", load_inputs().select(["lab"]), datetime(2025, 1, 18))


def test_rollback_pointer_requires_complete_head(tmp_path):
    build(tmp_path, "R1", 17, "path")
    build(tmp_path, "R2", 18, "path", "amend")
    rollback(tmp_path, "R1")
    path = tmp_path / "CURRENT"
    original = json.loads(path.read_bytes())
    for bad in (None, 42, "", "bad", "0" * 64):
        path.write_text(json.dumps(dict(original, head_sha256=bad)))
        with pytest.raises(ValueError, match="invalid_current"):
            current(tmp_path)
    for field in ("head", "head_sha256"):
        path.write_text(json.dumps({k: v for k, v in original.items() if k != field}))
        with pytest.raises(ValueError, match="invalid_current"):
            current(tmp_path)


def test_absent_release_is_distinct_from_invalid_id(tmp_path):
    first = build(tmp_path, "R1", 17, "lab")
    with pytest.raises(ValueError, match="unknown_release"):
        rollback(tmp_path, "R99")
    with pytest.raises(ValueError, match="release_id"):
        rollback(tmp_path, "R00")
    assert current(tmp_path) == first

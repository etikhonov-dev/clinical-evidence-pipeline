import json
from datetime import date

import pytest

from clinical_evidence.demos.reconciliation_demo import load_inputs

BASE = ["lab", "scan", "ct", "note", "mar", "path", "code", "copy", "amend", "replay"]


def publish(root, version="R1", day=17, **kwargs):
    from clinical_evidence.publication.publication import publish

    return publish(
        root, version, load_inputs().select(BASE), date(2025, 1, day), **kwargs
    )


def test_roll_back_revalidates_immutable_history(tmp_path):
    from clinical_evidence.publication.publication import current, rollback

    first = publish(tmp_path)
    assert first == current(tmp_path)
    second = publish(tmp_path, "R2", 18)
    assert current(tmp_path) == second
    assert (first / "bundle.json").read_bytes() != (second / "bundle.json").read_bytes()
    manifest = json.loads((second / "manifest.json").read_bytes())
    assert manifest["previous"] == "R1"
    assert set(manifest["artifacts"]) == {
        "clinical.duckdb",
        "lineage.json",
        "bundle.json",
        "validation.json",
    }
    assert json.loads((second / "validation.json").read_bytes())["hl7"] == "not_run"
    rollback(tmp_path, "R1")
    assert current(tmp_path) == first and second.is_dir()
    assert json.loads((tmp_path / "CURRENT").read_bytes())["rollback"] is True
    with pytest.raises(ValueError, match="exists"):
        publish(tmp_path, "R2", 18)


@pytest.mark.parametrize(
    "file",
    [
        "manifest.json",
        "clinical.duckdb",
        "bundle.json",
        "validation.json",
        "lineage.json",
    ],
)
def test_damage_blocks_read_and_rollback(tmp_path, file):
    from clinical_evidence.publication.publication import current, rollback

    first = publish(tmp_path)
    second = publish(tmp_path, "R2", 18)
    with (first / file).open("ab") as f:
        f.write(b" ")
    with pytest.raises(ValueError):
        rollback(tmp_path, "R1")
    assert current(tmp_path) == second
    with (second / file).open("ab") as f:
        f.write(b" ")
    with pytest.raises(ValueError):
        current(tmp_path)


@pytest.mark.parametrize("version", ["../R2", "r1", "R1/tmp", "R01", "R-1", "CURRENT"])
def test_unsafe_id(tmp_path, version):
    with pytest.raises(ValueError, match="release_id"):
        publish(tmp_path, version)
    assert not (tmp_path / "CURRENT").exists()


def test_single_writer_and_invalid_current(tmp_path):
    from clinical_evidence.publication.publication import current, locked

    with locked(tmp_path), pytest.raises(ValueError, match="busy"):
        publish(tmp_path)
    (tmp_path / "CURRENT").write_text('{"release":"../R1"}')
    with pytest.raises(ValueError):
        current(tmp_path)
    with pytest.raises(ValueError):
        publish(tmp_path)


def test_failed_external_validation(tmp_path):
    from clinical_evidence.publication.publication import current

    first = publish(tmp_path)
    with pytest.raises(ValueError, match="hl7"):
        publish(tmp_path, "R2", 18, hl7=tmp_path / "missing")
    assert current(tmp_path) == first
    assert not (tmp_path / "releases/R2").exists()


def test_all_20_frozen_publication_cases(tmp_path):
    from clinical_evidence.demos.publication_demo import evaluate

    assert evaluate(tmp_path) == 20


def test_stale_cutoff_cannot_bypass_explicit_rollback(tmp_path):
    from clinical_evidence.publication.publication import current

    active = publish(tmp_path, "R2", 18)
    with pytest.raises(ValueError, match="stale"):
        publish(tmp_path, "R3", 17)
    assert current(tmp_path) == active


def test_disappearing_current_fails_closed(tmp_path):
    publish(tmp_path)
    (tmp_path / "CURRENT").unlink()
    with pytest.raises(ValueError, match="invalid_current"):
        publish(tmp_path, "R2", 18)


def test_changes_during_external_check_cannot_be_sealed(tmp_path, monkeypatch):
    from clinical_evidence.publication import publication

    first = publish(tmp_path)

    def change(local, stage):
        (stage / "bundle.json").write_text("{}")
        return "not_run"

    monkeypatch.setattr(publication, "_hl7", change)
    with pytest.raises(ValueError, match="changed"):
        publish(tmp_path, "R2", 18)
    assert publication.current(tmp_path) == first


def test_orphan_is_invisible_and_new_id_can_recover(tmp_path, monkeypatch):
    from clinical_evidence.publication import publication

    first = publish(tmp_path)

    def fail(*args):
        raise OSError("no space")

    with monkeypatch.context() as patch:
        patch.setattr(publication, "_switch", fail)
        with pytest.raises(OSError):
            publish(tmp_path, "R2", 18)
    assert publication.current(tmp_path) == first
    with pytest.raises(ValueError):
        publication.rollback(tmp_path, "R2")
    assert publish(tmp_path, "R3", 18) == publication.current(tmp_path)
    assert (
        json.loads((tmp_path / "releases/R3/manifest.json").read_bytes())["previous"]
        == "R1"
    )


def test_cannot_drop_visible_amendment_on_next_rebuild(tmp_path):
    from clinical_evidence.publication.publication import current
    from clinical_evidence.publication.publication import publish as rebuild

    active = publish(tmp_path, "R2", 18)
    with pytest.raises(ValueError, match="missing_history"):
        rebuild(tmp_path, "R3", load_inputs().select(["path"]), date(2025, 1, 19))
    assert current(tmp_path) == active


def test_corrupt_private_cutoff_cannot_authorize_old_state(tmp_path):
    from clinical_evidence.publication.publication import current

    active = publish(tmp_path, "R2", 18)
    receipt = tmp_path / "restricted/R2.json"
    receipt.write_text(receipt.read_text().replace("2025-01-18", "2025-01-16"))
    with pytest.raises(ValueError, match="history_drift"):
        publish(tmp_path, "R3", 17)
    assert current(tmp_path) == active


def test_after_replace_failure_is_distinct(tmp_path, monkeypatch):
    from clinical_evidence.publication import publication

    publish(tmp_path)
    sync = publication._sync

    def fail(path):
        if path == tmp_path:
            raise OSError("fsync")
        sync(path)

    monkeypatch.setattr(publication, "_sync", fail)
    with pytest.raises(RuntimeError, match="committed_durability_unknown"):
        publish(tmp_path, "R2", 18)
    assert publication.current(tmp_path).name == "R2"

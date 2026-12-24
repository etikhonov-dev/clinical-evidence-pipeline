import os
from datetime import date
from stat import S_IMODE

import duckdb
import pytest

from clinical_evidence.demos.reconciliation_demo import load_inputs
from clinical_evidence.publication import projection, publication


def build(root, version="R1"):
    rows = load_inputs().select(["path", "lab"])
    return publication.publish(root, version, rows, date(2025, 1, 17))


@pytest.mark.parametrize(
    "sql",
    [
        "comment on table person is 'LAB-234'",
        "comment on column person.gender_source_value is 'LAB-234'",
        "create schema secret_name",
        "create macro secret_value() as 'LAB-234'",
        "create sequence secret_seq",
        "create index secret_index on person(person_id)",
        "create type secret_type as enum ('LAB-234')",
        "alter table person alter gender_source_value set default 'LAB-234'",
    ],
)
def test_bad_writer_cannot_export_catalog_metadata(tmp_path, monkeypatch, sql):
    write = projection.write

    def changed(stage, plan):
        write(stage, plan)
        with duckdb.connect(stage / projection.DB) as db:
            db.execute(sql)

    monkeypatch.setattr(projection, "write", changed)
    with pytest.raises(ValueError, match="privacy|omop"):
        build(tmp_path)
    assert not (tmp_path / "CURRENT").exists()


@pytest.mark.parametrize("folder", ["restricted", "staging"])
def test_public_directory_is_rejected_before_publication(tmp_path, folder):
    directory = tmp_path / folder
    directory.mkdir()
    directory.chmod(0o755)
    with pytest.raises(ValueError, match="insecure"):
        build(tmp_path)
    assert not list(directory.iterdir()) and not (tmp_path / "CURRENT").exists()


def test_explicit_private_permissions_even_with_open_umask(tmp_path):
    old = os.umask(0)
    try:
        build(tmp_path)
    finally:
        os.umask(old)
    assert S_IMODE((tmp_path / "restricted").stat().st_mode) == 0o700
    assert S_IMODE((tmp_path / "restricted/R1.json").stat().st_mode) == 0o600


@pytest.mark.parametrize("mode", [0o644, 0o660])
def test_broadened_existing_receipt_blocks_writes_and_rollback(tmp_path, mode):
    first = build(tmp_path)
    (tmp_path / "restricted/R1.json").chmod(mode)
    with pytest.raises(ValueError, match="insecure"):
        build(tmp_path, "R2")
    with pytest.raises(ValueError, match="insecure"):
        publication.rollback(tmp_path, "R1")
    assert publication.current(tmp_path) == first


def test_release_content_is_owner_only_even_with_open_umask(tmp_path):
    old = os.umask(0)
    try:
        release = build(tmp_path)
    finally:
        os.umask(old)
    assert {S_IMODE(p.stat().st_mode) for p in release.iterdir()} == {0o600}

"""Public synthetic challenges only. No local reports or model weights."""

import json
from hashlib import sha256
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "fixtures/reconciliation/v1"
PIN = "9f3fa08b8f02f9a07905e7deb1e127d1dfa65f0dfecfe299a2133037f9ac60d6"


def test_freeze():
    manifest = (ROOT / "SHA256SUMS").read_bytes()
    assert sha256(manifest).hexdigest() == PIN
    for line in manifest.decode().splitlines():
        digest, name = line.split("  ")
        assert sha256((ROOT / name).read_bytes()).hexdigest() == digest
    data = json.loads((ROOT / "inputs.json").read_bytes())
    assert (
        list(data["cases"])
        == list(json.loads((ROOT / "answers.json").read_bytes()))
        == [f"R{i:02}" for i in range(1, 19)]
    )
    assert (
        sha256((ROOT.parents[1] / "cea.json").read_bytes()).hexdigest()
        == data["lab_sha256"]
    )


def test_all_challenges():
    from clinical_evidence.demos.reconciliation_demo import evaluate

    assert evaluate() == 18


def batch(names="path amend replay", cutoff="2025-01-19"):
    from datetime import date

    from clinical_evidence.demos.reconciliation_demo import load_inputs

    data = load_inputs()
    return data.select(names.split()), date.fromisoformat(cutoff), data.crosswalk


def test_transport_before_extraction():
    from clinical_evidence.reconciliation.reconcile import select

    sources, replays, reviews = select(*batch())
    assert [s.revision for s in sources] == [1, 2]
    assert replays == 1 and not reviews
    sources, replays, reviews = select(*batch(cutoff="2025-01-17"))
    assert [s.revision for s in sources] == [1] and replays == 0 and not reviews


@pytest.mark.parametrize(
    "names,reason",
    [("unknown", "identity_conflict"), ("path collision", "revision_collision")],
)
def test_quarantine(names, reason):
    from clinical_evidence.reconciliation.reconcile import select

    sources, _, reviews = select(*batch(names))
    assert not sources and [r.reason for r in reviews] == [reason]


def test_payload_and_clock():
    from clinical_evidence.reconciliation.reconcile import select

    rows, cutoff, walk = batch("path")
    row = rows[0]
    assert "adenocarcinoma" not in repr(row)
    assert row.digest == sha256(row.payload).hexdigest()
    with pytest.raises(ValueError):
        select([row.model_copy(update={"issued": cutoff})], cutoff, walk)


def run(names, cutoff="2025-01-19"):
    from clinical_evidence.reconciliation.reconcile import reconcile

    return reconcile(*batch(names, cutoff))


def test_correction_is_local_and_traceable():
    before = run("path copy amend", "2025-01-17")
    after = run("path copy amend")
    assert before.eligible and not after.eligible
    assert before.events[1] == after.events[1]
    assert before.events[0].key == after.events[0].key
    assert (
        before.events[0].state == "positive" and after.events[0].state == "insufficient"
    )
    assert after.events[0].primary is None
    assert after.events[0].assertion.polarity == "unknown"
    assert {x.role for x in after.links} == {"supports", "superseded", "dependent_copy"}
    old = next(x for x in after.links if x.role == "superseded")
    assert old.related == next(
        x.evidence for x in after.links if x.event == old.event and x.role == "supports"
    )
    assert (
        next(x.related for x in after.links if x.role == "dependent_copy")
        == old.evidence
    )
    assert len(after.evidence) == 4
    assert all(e.locator for e in after.evidence)
    assert "tissue" not in after.model_dump_json()
    assert after == run("amend copy path")


def test_independent_root_and_coded_evidence():
    snap = run("path code independent amend")
    assert snap.eligible and len(snap.qualifying) == 1
    assert any(e.kind == "code" and e.state == "C78.7" for e in snap.events)
    assert [r.reason for r in snap.reviews] == ["review_multiple_targets"]


@pytest.mark.parametrize(
    "text",
    [
        b"A. Liver biopsy: Adenocarcinoma.",
        b"A. Liver biopsy: Possible adenocarcinoma of colorectal origin.",
        b"A. Colon biopsy: Adenocarcinoma of colorectal origin.",
        b"A. Liver biopsy: Negative for carcinoma.",
        b"A. Liver biopsy: Insufficient tissue to assess for carcinoma.",
    ],
)
def test_registry_requires_current_specific_support(text):
    from clinical_evidence.reconciliation.reconcile import reconcile

    (row,), cutoff, walk = batch("path")
    assert not reconcile(
        [row.model_copy(update={"payload": text})], cutoff, walk
    ).eligible


@pytest.mark.parametrize(
    "changes,reason",
    [
        ({"scope": ("B",)}, "ambiguous_scope"),
        ({"scope": ("A", "A")}, "ambiguous_scope"),
        ({"predecessor": 2}, "missing_predecessor"),
        ({"predecessor": None}, "missing_predecessor"),
        ({"payload": b"A. Liver biopsy: unrecognized"}, "unresolved_pathology"),
    ],
)
def test_unsafe_patch_withholds_old_positive(changes, reason):
    from clinical_evidence.reconciliation.reconcile import reconcile

    (first, patch), cutoff, walk = batch("path amend")
    result = reconcile([first, patch.model_copy(update=changes)], cutoff, walk)
    assert not result.events and not result.eligible
    assert [r.reason for r in result.reviews] == [reason]


def test_fork_and_preliminary():
    from clinical_evidence.reconciliation.reconcile import reconcile

    (first, patch), cutoff, walk = batch("path amend")
    branch = patch.model_copy(update={"revision": 3})
    snap = reconcile([patch, branch, first], cutoff, walk)
    assert not snap.events and snap.reviews
    assert not reconcile(
        [first.model_copy(update={"status": "preliminary"})], cutoff, walk
    ).eligible


def test_other_patient_cannot_amend_or_copy():
    from clinical_evidence.reconciliation.reconcile import reconcile

    (first, patch, copy), cutoff, walk = batch("path amend copy")
    snap = reconcile(
        [first, patch.model_copy(update={"subject": "ambiguous"}), copy], cutoff, walk
    )
    assert not snap.eligible and not snap.events
    assert {r.reason for r in snap.reviews} == {"identity_conflict", "missing_parent"}


def test_duplicate_representations_and_distinct_specimens():
    one = run("lab scan")
    assert len(one.events) == 1 and len(one.links) == 2
    assert {e.claim.state for e in one.evidence} == {"9.8"}
    assert {e.locator for e in one.evidence} == {"/value", "chars/28/37"}
    two = run("lab other_lab")
    assert len(two.events) == 2 and two.events[0].key != two.events[1].key


def test_conflicting_value_keeps_both_claims_without_acceptance():
    snap = run("lab decimal_error")
    assert not snap.events
    assert sorted(e.claim.state for e in snap.evidence) == ["9.8", "98"]
    assert {x.role for x in snap.links} == {"contradicts", "withheld"}
    assert [r.reason for r in snap.reviews] == ["value_conflict"]


def test_conservative_pairing():
    from clinical_evidence.reconciliation.reconcile import reconcile

    (lab, scan), cutoff, walk = batch("lab scan")
    for changes in (
        {"clinical": lab.issued},
        {"payload": b"Accession OTHER Serum CEA 9.8 ng/mL"},
        {"payload": b"Accession LAB-234 Serum CEA 9.8 mg/mL"},
    ):
        snap = reconcile([lab, scan.model_copy(update=changes)], cutoff, walk)
        assert not snap.events and snap.reviews
    assert run("scan").reviews and not run("scan").events


def test_seg_is_derived_and_cannot_confirm_malignancy():
    snap = run("ct seg")
    assert not snap.eligible and len(snap.events) == 3
    assert [e.state for e in snap.events if e.kind == "seg"] == ["0.024", "0.018"]
    assert all(
        e.origin == "derived" and e.claim.unit == "mL"
        for e in snap.evidence
        if e.claim.kind == "seg"
    )


def test_actual_imaging_baseline_agrees():
    pytest.importorskip("pydicom")
    pytest.importorskip("numpy")
    from clinical_evidence.demos.imaging_fixture import render, reopen
    from clinical_evidence.modalities.imaging import measure

    recipe = json.loads((ROOT.parents[1] / "imaging/v1/inputs.json").read_bytes())
    measured = measure(*reopen(render(recipe, "baseline")), source="SEG-1", revision=1)
    assert {int(e.part): float(e.value) for e in run("seg").events} == {
        m.segment: m.ml for m in measured.lesions
    }


def test_plan_has_no_administration():
    assert {e.kind for e in run("note").events} == {"note", "plan"}
    assert sum(e.kind == "mar" for e in run("note mar mar").events) == 1


def test_day_one_contract_and_historical_knowledge():
    from datetime import date

    from clinical_evidence.demos.reconciliation_demo import journey

    expected = json.loads((ROOT.parents[1] / "expected.json").read_bytes())
    history = journey()
    for release in expected["releases"]:
        snapshot = history[release["id"]]
        assert snapshot.as_of.isoformat() == release["as_of"]
        assert snapshot.eligible is release["eligible"]
        assert snapshot.first_qualified == date(2025, 1, 15)
        assert (
            any(e.kind == "code" for e in snapshot.events) == release["coded_diagnosis"]
        )
        assert sum(e.kind == "mar" for e in snapshot.events) == 1
        assert next(e for e in snapshot.events if e.kind == "lab").state == "9.8"
    assert history["R2"].events == history["replay"].events
    assert history["R2"].revisions == history["replay"].revisions
    assert history["R2"].links == history["replay"].links
    assert history["replay"].replays == 1
    assert (
        history["independent"].eligible
        is expected["independent_positive_variant"]["eligible_after_amendment"]
    )
    assert history["R2"].lost_support == history["R1"].qualifying
    assert history["R2"].refuted is expected["releases"][1]["refuted"]


def test_first_eligibility_uses_availability_and_cutoff():
    from datetime import date

    from clinical_evidence.reconciliation.reconcile import history

    (row,), cutoff, walk = batch("path")
    late = date(2025, 1, 17)
    delayed = row.model_copy(update={"available": late, "received": late})
    assert history([delayed], date(2025, 1, 16), walk).first_qualified is None
    assert history([delayed], cutoff, walk).first_qualified == late


@pytest.mark.parametrize(
    "damage", ["lost_link", "invented_root", "bad_revision", "wrong_target"]
)
def test_snapshot_rejects_broken_lineage(damage):
    from clinical_evidence.reconciliation.journey import Snapshot

    s = run("path amend copy")
    fields = {
        "lost_link": {"links": s.links[1:]},
        "invented_root": {"qualifying": (s.events[0].key,)},
        "bad_revision": {"revisions": s.revisions[:-1]},
        "wrong_target": {
            "links": (
                s.links[0].model_copy(update={"related": "missing"}),
                *s.links[1:],
            )
        },
    }
    with pytest.raises(ValueError):
        Snapshot.model_validate(s.model_copy(update=fields[damage]))


def test_read_back_snapshots(tmp_path):
    import duckdb

    from clinical_evidence.demos.reconciliation_demo import journey
    from clinical_evidence.reconciliation.journey_store import write

    out = tmp_path / "internal"
    write(journey(), out)
    with pytest.raises(FileExistsError):
        write(journey(), out)
    with duckdb.connect(str(out / "journey.duckdb"), read_only=True) as db:
        assert db.sql(
            """select snapshot,eligible from registry_decision order by snapshot"""
        ).fetchall() == [
            ("R1", True),
            ("R2", False),
            ("independent", True),
            ("replay", False),
        ]
        assert db.sql("""select v.snapshot,v.state,e.revision from clinical_event v
            join event_evidence l using(snapshot,event_id)
            join clinical_evidence e using(snapshot,evidence_id)
            where l.role='supports' and v.kind='pathology' and v.snapshot in ('R1','R2')
            order by v.snapshot,v.event_id""").fetchall() == [
            ("R1", "positive", "SYN/PATH-101/1"),
            ("R1", "negative", "SYN/PATH-101/1"),
            ("R2", "insufficient", "SYN/PATH-101/2"),
            ("R2", "negative", "SYN/PATH-101/1"),
        ]
        assert db.sql(
            "select count(*) from event_evidence where role='dependent_copy' and snapshot='R2'"
        ).fetchone() == (1,)
        assert db.sql(
            "select count(*) from review_queue where reason='review_multiple_targets' and snapshot='R2'"
        ).fetchone() == (1,)
        assert db.sql("select count(*) from release_manifest").fetchone() == (4,)


@pytest.mark.parametrize(
    "file",
    ["inputs.json", "answers.json", "protocol.md", "SHA256SUMS", "../../cea.json"],
)
def test_reject_modified_fixture(tmp_path, file):
    import shutil

    from clinical_evidence.demos.reconciliation_demo import evaluate
    from clinical_evidence.privacy.privacy import Blocked

    clone = tmp_path / "reconciliation/v1"
    shutil.copytree(ROOT, clone)
    shutil.copy(ROOT.parents[1] / "cea.json", tmp_path)
    path = clone / file
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(Blocked):
        evaluate(clone)


def test_replay_does_not_move_first_availability():
    from datetime import date

    from clinical_evidence.reconciliation.reconcile import history

    # A retained delivery can have a later transport timestamp than its known first availability.
    snap = history(*batch("replay"))
    assert snap.first_qualified == date(2025, 1, 15)


def test_replacement_must_point_to_newer_interpretation_not_copy():
    from clinical_evidence.reconciliation.journey import Snapshot

    s = run("path copy amend")
    copy = next(l.evidence for l in s.links if l.role == "dependent_copy")
    links = tuple(
        l.model_copy(update={"related": copy}) if l.role == "superseded" else l
        for l in s.links
    )
    with pytest.raises(ValueError):
        Snapshot.model_validate(s.model_copy(update={"links": links}))


def test_second_amendment_operates_on_then_current_parts():
    from clinical_evidence.reconciliation.reconcile import reconcile

    (first, patch), cutoff, walk = batch("path amend")
    third = patch.model_copy(
        update={
            "revision": 3,
            "predecessor": 2,
            "scope": ("B",),
            "payload": patch.payload.replace(b"A.", b"B."),
        }
    )
    s = reconcile([third, first, patch], cutoff, walk)
    assert [e.state for e in s.events] == ["insufficient", "insufficient"]
    assert sum(l.role == "superseded" for l in s.links) == 2


@pytest.mark.parametrize("kind", ["path", "scan"])
def test_malformed_transcript_is_reviewed(kind):
    from clinical_evidence.reconciliation.reconcile import reconcile

    rows, cutoff, walk = batch("lab scan" if kind == "scan" else "path")
    bad = rows[-1].model_copy(update={"payload": b"\xff"})
    result = reconcile([*rows[:-1], bad], cutoff, walk)
    assert not result.events and result.reviews


def test_independent_issuer_and_incompatible_patient():
    from clinical_evidence.reconciliation.reconcile import reconcile

    (row,), cutoff, walk = batch("path")
    other = row.model_copy(update={"issuer": "OTHER"})
    both = walk.model_copy(
        update={"entries": (*walk.entries, ("OTHER", "one", "syn-001"))}
    )
    assert len(reconcile([row, other], cutoff, both).qualifying) == 2
    assert len(reconcile([row, other], cutoff, walk).qualifying) == 1


def test_multiple_snapshots_with_unchanged_inputs_are_equal():
    from clinical_evidence.demos.reconciliation_demo import journey

    assert journey() == journey()


def test_conflicting_retained_replays_cannot_tie_break_on_input_order():
    from clinical_evidence.reconciliation.reconcile import reconcile

    (row,), cutoff, walk = batch("replay", "2025-01-17")
    ambiguous = row.model_copy(update={"subject": "ambiguous"})
    a = reconcile([row, ambiguous], cutoff, walk)
    b = reconcile([ambiguous, row], cutoff, walk)
    assert a == b and a.reviews and not a.events


def test_other_sources_survive_bad_pathology_metadata():
    s = run("path unclear lab mar")
    assert {e.kind for e in s.events} == {"lab", "mar"}
    assert [r.reason for r in s.reviews] == ["ambiguous_scope"]


def test_lab_identity_uses_same_accession_contract_as_ocr():
    from clinical_evidence.reconciliation.reconcile import Delivery

    (row,), _, _ = batch("lab")
    with pytest.raises(ValueError):
        Delivery.model_validate(row.model_copy(update={"accession": "LAB_234"}))

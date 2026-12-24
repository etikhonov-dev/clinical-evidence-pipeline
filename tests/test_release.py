import json
from datetime import date
from shutil import copytree

import pytest

from clinical_evidence.demos.reconciliation_demo import load_inputs

BASE = ["lab", "scan", "ct", "note", "mar", "path", "code", "copy", "amend", "replay"]


def prepare(day=18, names=BASE):
    from clinical_evidence.publication.release import prepare

    return prepare(load_inputs().select(names), date(2025, 1, day))


@pytest.mark.parametrize(
    "filename", ["inputs.json", "answers.json", "protocol.md", "SHA256SUMS"]
)
def test_locked_publication_suite(tmp_path, filename):
    from clinical_evidence.demos.publication_demo import ROOT, frozen

    root = copytree(ROOT, tmp_path / "copy")
    files = frozen(root)
    assert (
        set(json.loads(files["inputs.json"])["cases"])
        == set(json.loads(files["answers.json"]))
        == {f"PUB{i:02}" for i in range(1, 21)}
    )
    with (root / filename).open("ab") as out:
        out.write(b" ")
    with pytest.raises(ValueError, match="changed"):
        frozen(root)


def test_plan_boundary_and_revision_scope():
    r1, r2 = prepare(17), prepare()
    assert (r1.start, r1.end, r2.end) == (
        date(2024, 12, 8),
        date(2025, 1, 24),
        date(2025, 1, 25),
    )
    assert r1.registry.eligible and not r2.registry.eligible
    assert (
        r1.registry.first_qualified == r2.registry.first_qualified == date(2025, 1, 22)
    )
    assert r1.registry.qualifying == r2.registry.lost_support
    assert not r2.registry.refuted
    assert len(r2.events) == 8 and len(r2.projections) == 16
    assert {e.key for e in r1.events} == {e.key for e in r2.events}
    assert [e for e in r1.events if e.part == "B"] == [
        e for e in r2.events if e.part == "B"
    ]
    assert [(e.state, e.primary) for e in r2.events if e.part == "A"] == [
        ("insufficient", None)
    ]
    assert {s.role for s in r2.evidence} == {"supports", "dependent_copy", "superseded"}
    assert [(s.issued, s.available) for s in r2.evidence if s.kind == "lab"] == [
        (date(2025, 1, 12), date(2025, 1, 13))
    ]
    assert [
        (m.system, m.domain, m.targets) for m in r2.mappings if m.status != "standard"
    ] == [("ICD10CM", "Measurement", (36770544, 35226180))]
    for forbidden in (
        "LAB-234",
        "SYN/",
        "PATH-101",
        "2025-01-04",
        "shift_days",
        "digest",
        "synthetic-lab-01",
    ):
        assert forbidden not in r2.model_dump_json()
    assert prepare(18, reversed(BASE)) == r2


def test_block_untrusted_payload_and_patient():
    from clinical_evidence.publication.release import prepare

    row = load_inputs().documents["lab"]
    for change in (
        {"subject": "other"},
        {"payload": b"unknown"},
        {"accession": "PRIVATE"},
    ):
        with pytest.raises(ValueError, match="untrusted"):
            prepare([row.model_copy(update=change)], date(2025, 1, 18))


def test_conflict_retains_claims_without_projection():
    p = prepare(names=["lab", "decimal_error"])
    assert not p.events and not p.projections
    assert {(s.role, s.claim.state) for s in p.evidence} == {
        ("withheld", "9.8"),
        ("contradicts", "98"),
    }
    assert p.reviews[0].reason == "value_conflict"


def test_read_back_both_formats(tmp_path):
    import duckdb
    from fhirclient.models.bundle import Bundle

    from clinical_evidence.publication.projection import write

    p = prepare()
    write(tmp_path, p)
    with duckdb.connect(tmp_path / "clinical.duckdb", read_only=True) as db:
        assert db.sql(
            "select measurement_concept_id,unit_concept_id,cast(value_as_number as varchar),measurement_date from measurement join person using(person_id)"
        ).fetchall() == [(3003785, 8842, "9.800", date(2025, 1, 11))]
        assert db.sql(
            "select drug_concept_id,drug_type_concept_id,drug_exposure_start_date,drug_exposure_end_date,quantity from drug_exposure"
        ).fetchall() == [(1318011, 32818, date(2025, 1, 17), date(2025, 1, 17), None)]
        assert db.sql("select * from condition_occurrence").fetchall() == []
        assert db.sql(
            "select part,state,revision from audit.clinical_event join audit.event_evidence using(event_id) join audit.evidence using(evidence_id) where role='supports' and kind='pathology' order by part"
        ).fetchall() == [("A", "insufficient", 2), ("B", "negative", 1)]
    b = json.loads((tmp_path / "bundle.json").read_bytes())
    assert len(Bundle(b).entry) == 7
    resources = {entry["fullUrl"]: entry["resource"] for entry in b["entry"]}
    (report,) = [
        r for r in resources.values() if r["resourceType"] == "DiagnosticReport"
    ]
    assert (
        report["status"] == "amended"
        and report["effectiveDateTime"] == "2025-01-19"
        and "issued" not in report
    )
    assert sorted(
        (
            resources[ref["reference"]]["status"],
            resources[ref["reference"]]["valueCodeableConcept"]["text"],
        )
        for ref in report["result"]
    ) == [("amended", "Insufficient tissue"), ("final", "Negative for carcinoma")]
    (condition,) = [r for r in resources.values() if r["resourceType"] == "Condition"]
    assert condition["code"]["coding"][0]["code"] == "C78.7"
    assert (
        condition["recordedDate"] == "2025-01-23"
        and "verificationStatus" not in condition
    )
    assert json.loads((tmp_path / "lineage.json").read_bytes()) == p.model_dump(
        mode="json"
    )


def test_stable_report_references_and_independent_biopsy():
    from clinical_evidence.publication.projection import bundle

    def reports(p):
        return {
            r["id"]: r["result"]
            for entry in bundle(p)["entry"]
            if (r := entry["resource"])["resourceType"] == "DiagnosticReport"
        }

    before = reports(prepare(17))
    assert before == reports(prepare())
    extra = reports(prepare(names=BASE + ["independent"]))
    assert len(extra) == 2 and before.items() <= extra.items()


@pytest.mark.parametrize(
    "sql",
    [
        "update measurement set measurement_concept_id=1318011",
        "update measurement set person_id=2",
        "update drug_exposure set drug_type_concept_id=32817",
        "update drug_exposure set quantity=4",
        "update observation_period set observation_period_end_date='2025-01-24'",
        "update person set person_source_value='PRIVATE'",
        "insert into measurement select * from measurement",
        "create table extra(secret varchar)",
        "update audit.registry_decision set eligible=true",
        "delete from audit.event_evidence where role='superseded'",
        "update audit.mapping_decision set targets=[36770544] where system='ICD10CM'",
    ],
)
def test_bad_serialized_rows(tmp_path, sql):
    import duckdb

    from clinical_evidence.publication.projection import DB, write
    from clinical_evidence.publication.release_validation import validate

    p = prepare()
    write(tmp_path, p)
    validate(tmp_path, p)
    with duckdb.connect(tmp_path / DB) as db:
        db.execute(sql)
    with pytest.raises(ValueError, match="omop|lineage"):
        validate(tmp_path, p)


@pytest.mark.parametrize(
    "change",
    [
        "duplicate",
        "missing",
        "wrong_report",
        "extra",
        "status",
        "date",
        "value",
        "both",
        "sidecar",
    ],
)
def test_joint_readback_rejects_mutation(tmp_path, change):
    import duckdb

    from clinical_evidence.publication.projection import DB, write
    from clinical_evidence.publication.release_validation import validate

    p = prepare(names=BASE + ["independent"])
    write(tmp_path, p)
    validate(tmp_path, p)
    path = tmp_path / "bundle.json"
    b = json.loads(path.read_bytes())
    entries = b["entry"]
    reports = [
        x["resource"]
        for x in entries
        if x["resource"]["resourceType"] == "DiagnosticReport"
    ]
    lab = next(x["resource"] for x in entries if "valueQuantity" in x["resource"])
    if change == "duplicate":
        entries.append(entries[0])
    elif change == "missing":
        entries.pop()
    elif change == "wrong_report":
        reports[0]["result"][0], reports[1]["result"][0] = (
            reports[1]["result"][0],
            reports[0]["result"][0],
        )
    elif change == "extra":
        entries[0]["resource"]["name"] = [{"text": "Unsafe"}]
    elif change == "status":
        reports[0]["status"] = "preliminary"
    elif change == "date":
        lab["effectiveDateTime"] = "2025-01-18"
    elif change == "sidecar":
        (tmp_path / "lineage.json").write_text("{}")
    else:
        lab["valueQuantity"]["value"] = 98
        if change == "both":
            with duckdb.connect(tmp_path / DB) as db:
                db.execute("update measurement set value_as_number=98")
    path.write_text(json.dumps(b, indent=2) + "\n")
    with pytest.raises(ValueError, match="fhir|omop|privacy|lineage"):
        validate(tmp_path, p)

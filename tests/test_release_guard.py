from datetime import date

import pytest

from clinical_evidence.demos.reconciliation_demo import load_inputs
from clinical_evidence.publication import projection, publication, release_validation


def build(root, version="R1", day=17):
    return publication.publish(
        root,
        version,
        load_inputs().select(["path", "amend", "lab", "copy"]),
        date(2025, 1, day),
    )


@pytest.mark.parametrize(
    "table",
    [
        "event_evidence",
        "clinical_event",
        "evidence",
        "registry_decision",
        "projection",
        "mapping_decision",
    ],
)
def test_shared_helper_cannot_hide_missing_audit_rows(tmp_path, monkeypatch, table):
    original = projection.audit_rows

    def broken(p):
        return (row for row in original(p) if row[0] != table)

    monkeypatch.setattr(projection, "audit_rows", broken)
    monkeypatch.setattr(release_validation, "audit_rows", broken, raising=False)
    with pytest.raises(ValueError, match="lineage"):
        build(tmp_path)
    assert not (tmp_path / "CURRENT").exists()


@pytest.mark.parametrize(
    "change",
    [
        {"eligible": True, "qualifying": ("e8",)},
        {"eligible": True, "qualifying": ("e8",), "lost_support": ()},
        {"eligible": True},
        {"lost_support": ()},
        {"first_qualified": date(2025, 1, 24)},
    ],
)
def test_bad_plan_cannot_certify_itself(tmp_path, monkeypatch, change):
    previous = build(tmp_path)
    original = publication.prepare

    def broken(*args):
        p = original(*args)
        return p.model_copy(update={"registry": p.registry.model_copy(update=change)})

    monkeypatch.setattr(publication, "prepare", broken)
    with pytest.raises(ValueError, match="lineage"):
        build(tmp_path, "R2", 18)
    assert publication.current(tmp_path) == previous


def test_planner_cannot_drop_entire_correction(tmp_path, monkeypatch):
    previous = build(tmp_path)
    original = publication.prepare

    def broken(rows, day):
        return original([r for r in rows if r.status != "amended"], day)

    monkeypatch.setattr(publication, "prepare", broken)
    with pytest.raises(ValueError, match="lineage"):
        build(tmp_path, "R2", 18)
    assert publication.current(tmp_path) == previous


@pytest.mark.parametrize(
    "damage",
    [
        {"status": "amended"},
        {"locator": "unexpected"},
        {"issued": date(2025, 1, 1)},
    ],
)
def test_planner_cannot_change_source_provenance(tmp_path, monkeypatch, damage):
    original = publication.prepare

    def broken(*args):
        p = original(*args)
        evidence = tuple(
            s.model_copy(update=damage) if s.kind == "pathology" else s
            for s in p.evidence
        )
        return p.model_copy(update={"evidence": evidence})

    monkeypatch.setattr(publication, "prepare", broken)
    with pytest.raises(ValueError, match="lineage"):
        build(tmp_path)
    assert not (tmp_path / "CURRENT").exists()


def test_sql_checks_signed_policy_even_without_source_replay(tmp_path):
    p = publication.prepare(load_inputs().select(["path", "amend"]), date(2025, 1, 18))
    r = p.registry.model_copy(
        update={"eligible": True, "qualifying": ("e8",), "lost_support": ()}
    )
    bad = p.model_copy(update={"registry": r})
    projection.write(tmp_path, bad)
    with pytest.raises(ValueError, match="lineage"):
        release_validation.validate(tmp_path, bad)


@pytest.mark.parametrize(
    "field",
    [
        "birth_year",
        "start",
        "end",
        "reviews",
        "mappings",
        "review",
        "lineage_only",
        "excluded_by_policy",
        "wrong_target",
        "wrong_mapping",
    ],
)
def test_planner_cannot_omit_clinical_decisions(tmp_path, monkeypatch, field):
    original = publication.prepare

    def broken(*args):
        p = original(*args)
        if field in {"birth_year", "start", "end", "reviews", "mappings"}:
            values = {
                "birth_year": 1999,
                "start": date(2020, 1, 1),
                "end": date(2025, 12, 31),
                "reviews": (),
                "mappings": (),
            }
            change = {field: values[field]}
        elif field == "wrong_target":
            change = {
                "projections": tuple(
                    x.model_copy(update={"target": "measurement/999"})
                    if x.format == "omop" and x.target
                    else x
                    for x in p.projections
                )
            }
        elif field == "wrong_mapping":
            change = {
                "mappings": tuple(
                    m.model_copy(update={"targets": (999,)}) for m in p.mappings
                )
            }
        else:
            change = {
                "projections": tuple(x for x in p.projections if x.disposition != field)
            }
        bad = p.model_copy(update=change)
        assert bad != p
        return bad

    monkeypatch.setattr(publication, "prepare", broken)
    rows = load_inputs().select(["code", "lab", "note", "path", "mar", "decimal_error"])
    with pytest.raises(ValueError, match="lineage"):
        publication.publish(tmp_path, "R1", rows, date(2025, 1, 17))
    assert not (tmp_path / "CURRENT").exists()


@pytest.mark.parametrize(
    "resource,field,value",
    [
        ("Bundle", "type", "batch-response"),
        ("Bundle", "identifier", {"value": "CANARY"}),
        ("Patient", "telecom", [{"value": "CANARY"}]),
        ("Condition", "note", [{"text": "CANARY"}]),
        ("DiagnosticReport", "conclusion", "CANARY"),
        ("Observation", "interpretation", [{"text": "CANARY"}]),
        ("Condition", "verificationStatus", {"text": "confirmed"}),
        ("Condition", "onsetDateTime", "2024-12-30"),
        ("DiagnosticReport", "issued", "2025-01-17T00:00:00Z"),
        ("MedicationAdministration", "dosage", {"text": "inferred"}),
    ],
)
def test_shared_fhir_writer_cannot_invent_fields(
    tmp_path, monkeypatch, resource, field, value
):
    original = projection.bundle

    def broken(p):
        doc = original(p)
        item = (
            doc
            if resource == "Bundle"
            else next(
                e["resource"]
                for e in doc["entry"]
                if e["resource"]["resourceType"] == resource
            )
        )
        item[field] = value
        return doc

    monkeypatch.setattr(projection, "bundle", broken)
    monkeypatch.setattr(release_validation, "bundle", broken)
    rows = load_inputs().select(["code", "path", "mar"])
    with pytest.raises(ValueError, match="fhir"):
        publication.publish(tmp_path, "R1", rows, date(2025, 1, 17))
    assert not (tmp_path / "CURRENT").exists()


def test_quarantine_history_is_not_publishable_as_an_empty_report():
    from clinical_evidence.publication.release_audit import check_source
    from clinical_evidence.reconciliation.reconcile import history

    data = load_inputs()
    cutoff = date(2025, 1, 18)
    clean = publication.prepare(data.select(["lab"]), cutoff)
    # Simulate a future planner permitting a previously qualifying, now
    # quarantined report. Its prior witness cannot be rebuilt from active links.
    rows = data.select(["lab", "path", "unclear"])
    snapshot = history(rows, cutoff, data.crosswalk)
    assert snapshot.first_qualified and snapshot.lost_support and snapshot.reviews
    registry = clean.registry.model_copy(
        update={"first_qualified": date(2025, 1, 22), "lost_support": ("e8",)}
    )
    with pytest.raises(ValueError, match="lineage"):
        check_source(
            clean.model_copy(update={"registry": registry}), rows, cutoff, data
        )


@pytest.mark.parametrize("defect", ["stale_claim", "identifier"])
def test_narrative_does_not_certify_itself(tmp_path, monkeypatch, defect):
    rows = load_inputs().select(["path", "amend", "lab"])
    r1 = publication.publish(tmp_path, "R1", rows, date(2025, 1, 17))
    real = projection.narrative

    def damaged(text):
        if "Insufficient tissue" in text:
            if defect == "stale_claim":
                text = text.replace(
                    "Insufficient tissue",
                    "Metastatic adenocarcinoma of colorectal origin",
                )
            else:
                text += " MRN: SYN-CANARY"
        return real(text)

    monkeypatch.setattr(projection, "narrative", damaged)
    with pytest.raises(ValueError, match="fhir|privacy"):
        publication.publish(tmp_path, "R2", rows, date(2025, 1, 18))
    assert publication.current(tmp_path) == r1


@pytest.mark.parametrize(
    "prefix",
    [
        "Synthetic patient",
        "Final serum",
        "Oxaliplatin",
        "Recorded ICD",
        "Liver pathology, amended",
    ],
)
def test_all_generated_narratives_are_checked(tmp_path, monkeypatch, prefix):
    rows = load_inputs().select(["path", "amend", "lab", "mar", "code"])
    original = projection.narrative

    def changed(text):
        return original(text + " CANARY" if text.startswith(prefix) else text)

    monkeypatch.setattr(projection, "narrative", changed)
    with pytest.raises(ValueError, match="fhir"):
        publication.publish(tmp_path, "R2", rows, date(2025, 1, 18))
    assert not (tmp_path / "CURRENT").exists()

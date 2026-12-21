import json
from pathlib import Path

import duckdb
import pytest

from clinical_evidence.demo import Lab, build, validate

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def case():
    return json.loads((FIXTURES / "cea.json").read_text())


def test_cea_round_trip(tmp_path):
    target = tmp_path / "run"
    build(Lab(**case()), target)
    expected = json.loads((FIXTURES / "expected.json").read_text())["cea"]
    with duckdb.connect(str(target / "clinical.duckdb"), read_only=True) as db:
        row = db.execute("""SELECT measurement_concept_id, unit_concept_id,
        measurement_date::varchar, value_as_number::double, e.locator, e.source,
        e.issued::varchar, e.available::varchar, l.fhir_id FROM measurement
        JOIN lineage l USING(measurement_id) JOIN event_evidence USING(event_id)
        JOIN evidence e USING(evidence_id)""").fetchall()
        assert row == [
            (
                3003785,
                8842,
                expected["shifted_collection_day"],
                expected["value"],
                "/value",
                "synthetic-lab-01",
                "2025-01-12",
                "2025-01-13",
                "obs-1",
            )
        ]
    bundle = json.loads((target / "bundle.json").read_text())
    patient, entry = bundle["entry"]
    obs = entry["resource"]
    assert obs["subject"]["reference"] == patient["fullUrl"]
    assert obs["effectiveDateTime"] == row[0][2]
    assert obs["code"]["coding"][0]["code"] == expected["loinc"]
    assert obs["valueQuantity"]["code"] == expected["unit"]
    assert obs["valueQuantity"]["value"] == expected["value"]
    assert obs["id"] == row[0][-1]
    with pytest.raises(FileExistsError):
        build(Lab(**case()), target)


@pytest.mark.parametrize(
    "bad",
    [
        {"unit": None},
        {"unit": "mg/L"},
        {"value": "-999"},
        {"value": "9.8123"},
        {"specimen": "urine"},
        {"origin": "real"},
        {"name": "canary"},
        {"collected": "2024-10-10"},
        {"available": "2025-01-04"},
        {"loinc": "unknown"},
    ],
)
def test_unfit_source_rejected(bad):
    with pytest.raises(ValueError):
        Lab(**(case() | bad))


@pytest.mark.parametrize(
    "field", ["subject", "value", "code", "date", "unit", "person", "evidence"]
)
def test_tampering_blocks_candidate(tmp_path, field):
    run = tmp_path / "run"
    build(Lab(**case()), run)
    bundle = json.loads((run / "bundle.json").read_text())
    obs = bundle["entry"][1]["resource"]
    with duckdb.connect(str(run / "clinical.duckdb")) as db:
        if field == "subject":
            obs["subject"]["reference"] = "Patient/missing"
        if field == "value":
            obs["valueQuantity"]["value"] = 98
        if field == "code":
            obs["code"]["coding"][0]["code"] = "other"
        if field == "date":
            obs["effectiveDateTime"] = "2025-01-01"
        if field == "unit":
            obs["valueQuantity"]["code"] = "mg/L"
        if field == "person":
            db.execute("update measurement set person_id=2")
        if field == "evidence":
            db.execute("delete from evidence")
        with pytest.raises(ValueError):
            validate(db, bundle)


def test_final_status_must_come_from_source():
    with pytest.raises(ValueError):
        Lab(**{k: v for k, v in case().items() if k != "status"})


@pytest.mark.parametrize("system,code", [("ICD10CM", "C78.7"), ("SNOMED", "94381002")])
def test_oncology_modifier_cannot_be_promoted_to_condition(system, code):
    from clinical_evidence.demo import standard

    with pytest.raises(ValueError):
        standard(system, code, "Condition")

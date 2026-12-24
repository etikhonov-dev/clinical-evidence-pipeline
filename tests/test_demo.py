import hashlib
import json
from pathlib import Path

import duckdb
import pytest

from clinical_evidence.publication.demo import Lab, build, validate

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def case():
    return json.loads((FIXTURES / "cea.json").read_text())


def test_example_pins_raw_files():
    root = FIXTURES.parent
    manifest = json.loads((root / "examples/manifest.json").read_text())
    for key, path in [
        ("source_sha256", FIXTURES / "cea.json"),
        ("mapping_sha256", root / "src/clinical_evidence/publication/mappings.json"),
    ]:
        assert manifest[key] == hashlib.sha256(path.read_bytes()).hexdigest()


def test_source_cannot_supply_a_shift():
    with pytest.raises(ValueError):
        Lab(**(case() | {"shift_days": 1}))


def test_manifest_tracks_even_whitespace_in_the_input(tmp_path):
    raw = (FIXTURES / "cea.json").read_bytes() + b"\n"
    target = tmp_path / "run"
    build(raw, target)
    manifest = json.loads((target / "manifest.json").read_text())
    assert manifest["source_sha256"] == hashlib.sha256(raw).hexdigest()


def test_coverage_includes_amendment_and_replay():
    expected = json.loads((FIXTURES / "expected.json").read_text())
    lab = case()
    days = [e[0] for e in expected["events"]] + [
        r["as_of"] for r in expected["releases"]
    ]
    assert lab["coverage_start"] <= min(days) <= max(days) <= lab["coverage_end"]


def test_cea_round_trip(tmp_path):
    target = tmp_path / "run"
    build((FIXTURES / "cea.json").read_bytes(), target)
    expected = json.loads((FIXTURES / "expected.json").read_text())["cea"]
    with duckdb.connect(str(target / "clinical.duckdb"), read_only=True) as db:
        row = db.execute("""SELECT measurement_concept_id, unit_concept_id,
        measurement_date::varchar, value_as_number::double, e.locator, e.source,
        e.issued::varchar, e.available::varchar, l.fhir_id FROM measurement
        JOIN lineage l USING(measurement_id) JOIN event_evidence USING(event_id)
        JOIN evidence e USING(evidence_id)""").fetchall()
        assert (
            db.execute("""SELECT observation_period_start_date::varchar,
            observation_period_end_date::varchar FROM observation_period""").fetchall()
            == [(expected["shifted_coverage_start"], expected["shifted_coverage_end"])]
        )
        assert row == [
            (
                3003785,
                8842,
                expected["shifted_collection_day"],
                expected["value"],
                "/value",
                "synthetic-lab-01",
                expected["shifted_issue_day"],
                expected["shifted_availability_day"],
                "obs-1",
            )
        ]
    bundle = json.loads((target / "bundle.json").read_text())
    for filename in ("manifest.json", "bundle.json"):
        assert (target / filename).read_bytes() == (
            FIXTURES.parent / "examples" / filename
        ).read_bytes()
    patient, entry = bundle["entry"]
    obs = entry["resource"]
    assert obs["subject"]["reference"] == patient["fullUrl"]
    assert obs["effectiveDateTime"] == row[0][2]
    assert obs["code"]["coding"][0]["code"] == expected["loinc"]
    assert obs["valueQuantity"]["code"] == expected["unit"]
    assert obs["valueQuantity"]["value"] == expected["value"]
    assert obs["id"] == row[0][-1]
    with pytest.raises(FileExistsError):
        build((FIXTURES / "cea.json").read_bytes(), target)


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
    build((FIXTURES / "cea.json").read_bytes(), run)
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
    from clinical_evidence.publication.demo import standard

    with pytest.raises(ValueError):
        standard(system, code, "Condition")


@pytest.mark.parametrize(
    "payload", [b'"value": "9.8", "value": "98"', b'"value": 9.80000000000000001']
)
def test_ambiguous_raw_lab_is_rejected(tmp_path, payload):
    raw = (FIXTURES / "cea.json").read_bytes().replace(b'"value": "9.8"', payload)
    with pytest.raises(ValueError):
        build(raw, tmp_path / "candidate")
    assert not (tmp_path / "candidate").exists()


@pytest.mark.parametrize("index", [0, 1])
def test_small_demo_rejects_modified_narrative(tmp_path, index):
    target = tmp_path / "run"
    build((FIXTURES / "cea.json").read_bytes(), target)
    bundle = json.loads((target / "bundle.json").read_text())
    bundle["entry"][index]["resource"]["text"]["div"] = (
        '<div xmlns="http://www.w3.org/1999/xhtml">CANARY</div>'
    )
    with (
        duckdb.connect(str(target / "clinical.duckdb"), read_only=True) as db,
        pytest.raises(ValueError),
    ):
        validate(db, bundle)

"""One controlled synthetic lab source. No network, real patient input or publication."""

import hashlib
import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal

import duckdb
from fhirclient.models.bundle import Bundle
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..modalities.measurement_json import lab_fields

HERE = Path(__file__).parent
MAPPING_BYTES = (HERE / "mappings.json").read_bytes()
MAP = json.loads(MAPPING_BYTES)
# Public synthetic policy only. A source must never choose its own shift.
DEMO_SHIFT = timedelta(days=7)
LOINC = "http://loinc.org"
UCUM = "http://unitsofmeasure.org"
BASE = "https://example.invalid/fhir/"


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class Lab(Record):
    origin: Literal["synthetic"]
    patient: Literal["syn-001"]
    birth_year: int = Field(ge=1900)
    coverage_start: date
    coverage_end: date
    source: Literal["synthetic-lab-01"]
    revision: Literal[1]
    status: Literal["final"]
    collected: date
    issued: date
    available: date
    specimen: Literal["serum", "plasma"]
    loinc: Literal["2039-6"]
    value: Decimal = Field(ge=0, max_digits=12, decimal_places=3, allow_inf_nan=False)
    unit: Literal["ng/mL"]

    @classmethod
    def from_bytes(cls, payload: bytes):
        return cls.model_validate(lab_fields(payload))

    @model_validator(mode="after")
    def chronology(self):
        if not (
            self.birth_year <= self.coverage_start.year
            and self.coverage_start
            <= self.collected
            <= self.issued
            <= self.available
            <= self.coverage_end
        ):
            raise ValueError("inconsistent timeline or coverage")
        return self


class Evidence(Record):
    patient: str
    source: str
    revision: int
    status: Literal["final"]
    origin: Literal["synthetic"]
    locator: str = "/value"
    collected: date
    issued: date
    available: date
    specimen: str
    loinc: str
    value: Decimal
    unit: str


class Event(Record):
    event_id: str
    status: Literal["final"]
    patient: str
    collected: date
    loinc: str
    value: Decimal
    unit: str


def interpret(lab):
    evidence = Evidence(
        **lab.model_dump(
            include={
                "patient",
                "source",
                "revision",
                "status",
                "origin",
                "specimen",
                "loinc",
                "value",
                "unit",
            }
        ),
        collected=lab.collected + DEMO_SHIFT,
        issued=lab.issued + DEMO_SHIFT,
        available=lab.available + DEMO_SHIFT,
    )
    event = Event(
        event_id="cea-1",
        **evidence.model_dump(
            include={"status", "patient", "collected", "loinc", "value", "unit"}
        ),
    )
    return evidence, event


def standard(system, code, domain):
    row = MAP[system]
    if (row["code"], row["domain"], row["status"], row["targets"]) != (
        code,
        domain,
        "standard",
        [row["source_id"]],
    ):
        raise ValueError("unverified standard mapping")
    return row["source_id"]


def write_db(db, lab, e, event):
    db.execute((HERE / "schema.sql").read_text())
    db.execute(
        "INSERT INTO evidence VALUES (?,?,?,?,?,?,?,?)",
        [
            "e-1",
            e.source,
            e.revision,
            e.origin,
            e.locator,
            e.issued,
            e.available,
            e.model_dump_json(),
        ],
    )
    db.execute(
        "INSERT INTO clinical_event VALUES (?,?,?,?,?,?)",
        [
            event.event_id,
            event.patient,
            event.collected,
            event.loinc,
            event.value,
            event.unit,
        ],
    )
    db.execute(
        "INSERT INTO event_evidence VALUES (?, 'e-1', 'supports')", [event.event_id]
    )
    db.execute("INSERT INTO lineage VALUES (?, 1, 'obs-1')", [event.event_id])
    db.execute(
        """INSERT INTO person (person_id,gender_concept_id,year_of_birth,race_concept_id,
        ethnicity_concept_id,person_source_value) VALUES (1,0,?,0,0,?)""",
        [lab.birth_year, event.patient],
    )
    db.execute(
        "INSERT INTO observation_period VALUES (1,1,?,?,32817)",
        [lab.coverage_start + DEMO_SHIFT, lab.coverage_end + DEMO_SHIFT],
    )
    test = standard("LOINC", event.loinc, "Measurement")
    unit = standard("UCUM", event.unit, "Unit")
    db.execute(
        """INSERT INTO measurement (measurement_id,person_id,measurement_concept_id,
        measurement_date,measurement_type_concept_id,value_as_number,unit_concept_id,
        measurement_source_value,measurement_source_concept_id,unit_source_value,unit_source_concept_id,value_source_value)
        VALUES (1,1,?,?,32856,?,?,?,?,?,?,?)""",
        [
            test,
            event.collected,
            event.value,
            unit,
            event.loinc,
            test,
            event.unit,
            unit,
            str(event.value),
        ],
    )


def narrative(description):
    return {
        "status": "generated",
        "div": f'<div xmlns="http://www.w3.org/1999/xhtml">{description}</div>',
    }


def fhir(event):
    patient = {
        "resourceType": "Patient",
        "id": event.patient,
        "text": narrative("Synthetic patient " + event.patient),
    }
    url = BASE + "Patient/" + event.patient
    obs = {
        "resourceType": "Observation",
        "id": "obs-1",
        "status": event.status,
        "text": narrative(
            f"Synthetic patient {event.patient}. Final CEA on {event.collected}, {event.value} {event.unit}."
        ),
        "code": {"coding": [{"system": LOINC, "code": event.loinc}]},
        "subject": {"reference": url},
        "effectiveDateTime": event.collected.isoformat(),
        "valueQuantity": {
            "value": float(event.value),
            "unit": event.unit,
            "system": UCUM,
            "code": event.unit,
        },
    }
    return {
        "resourceType": "Bundle",
        "type": "collection",
        "entry": [
            {"fullUrl": url, "resource": patient},
            {"fullUrl": BASE + "Observation/obs-1", "resource": obs},
        ],
    }


def check_narrative(resource, description):
    """Check the closed synthetic XHTML template independently of the writer."""
    if resource.get("text") != {
        "status": "generated",
        "div": '<div xmlns="http://www.w3.org/1999/xhtml">' + description + "</div>",
    }:
        raise ValueError("fhir")


def validate(db, bundle):
    Bundle(bundle, strict=True)
    patient, item = bundle["entry"]
    obs = item["resource"]
    q = obs["valueQuantity"]
    (coding,) = obs["code"]["coding"]
    rows = db.execute("""SELECT p.person_source_value,l.fhir_id,m.measurement_date,m.value_as_number,
        m.measurement_concept_id,m.unit_concept_id,ev.loinc,ev.unit,e.payload
        FROM measurement m JOIN person p USING(person_id)
        JOIN observation_period op USING(person_id) JOIN lineage l USING(measurement_id)
        JOIN clinical_event ev USING(event_id) JOIN event_evidence link USING(event_id)
        JOIN evidence e USING(evidence_id)
        WHERE m.measurement_date BETWEEN op.observation_period_start_date AND op.observation_period_end_date
        AND m.measurement_date=ev.collected AND m.value_as_number=ev.result
        AND m.measurement_source_value=ev.loinc AND m.unit_source_value=ev.unit
        AND p.person_source_value=ev.patient AND link.role='supports'""").fetchall()
    if (
        len(rows) != 1
        or db.execute("SELECT count(*) FROM measurement").fetchone()[0] != 1
    ):
        raise ValueError("incomplete or duplicate evidence path")
    pid, oid, day, value, test_id, unit_id, code, unit, payload = rows[0]
    evidence = Evidence.model_validate_json(payload)
    check_narrative(patient["resource"], f"Synthetic patient {pid}")
    check_narrative(
        obs, f"Synthetic patient {pid}. Final CEA on {day}, {evidence.value} {unit}."
    )
    if not all(
        [
            patient["resource"]["resourceType"] == "Patient",
            patient["resource"]["id"] == pid == evidence.patient,
            obs["resourceType"] == "Observation",
            obs["id"] == oid,
            obs["status"] == evidence.status,
            patient["fullUrl"]
            == obs["subject"]["reference"]
            == BASE + "Patient/" + pid,
            item["fullUrl"] == BASE + "Observation/" + oid,
            day == evidence.collected,
            obs["effectiveDateTime"] == day.isoformat(),
            Decimal(str(q["value"])) == value == evidence.value,
            coding["system"] == LOINC,
            coding["code"] == code == evidence.loinc,
            q["code"] == q["unit"] == unit == evidence.unit,
            q["system"] == UCUM,
            test_id == standard("LOINC", code, "Measurement"),
            unit_id == standard("UCUM", unit, "Unit"),
        ]
    ):
        raise ValueError("output differs from evidence")


def build(source_bytes: bytes, target: Path):
    lab = Lab.from_bytes(source_bytes)
    evidence, event = interpret(lab)
    target.mkdir(mode=0o700, parents=True, exist_ok=False)
    bundle = fhir(event)
    with duckdb.connect(str(target / "clinical.duckdb"), config={"threads": 2}) as db:
        write_db(db, lab, evidence, event)
        validate(db, bundle)
    (target / "bundle.json").write_text(json.dumps(bundle, indent=2) + "\n")
    manifest = {
        "state": "validated-synthetic-candidate",
        "source_sha256": hashlib.sha256(source_bytes).hexdigest(),
        "mapping_sha256": hashlib.sha256(MAPPING_BYTES).hexdigest(),
        "date_policy": "synthetic-v1",
        "snapshot": MAP["snapshot"],
        "cdm": "5.4",
        "fhir": "4.0.1",
        "event": event.event_id,
        "evidence": "e-1",
        "measurement_id": 1,
        "observation": "obs-1",
    }
    (target / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")

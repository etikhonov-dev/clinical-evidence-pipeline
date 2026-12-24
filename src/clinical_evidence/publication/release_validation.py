"""Read back the candidate against the trusted plan before it can become current."""

import json
from collections import defaultdict
from decimal import Decimal

import duckdb
from fhirclient.models.bundle import Bundle

from .demo import BASE, LOINC, UCUM, check_narrative
from .projection import DB, ICD, RXNORM, bundle, schema
from .release_audit import check_audit


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _rows(db, table):
    result = db.execute(f"select * from {table}")
    fields = [c[0] for c in result.description]
    # Every unspecified CDM field must actually be NULL.
    return [
        {k: v for k, v in zip(fields, row) if v is not None}
        for row in result.fetchall()
    ]


def _catalog(db):
    # Compare stable catalog fields only. Object IDs and storage sizes vary per file.
    fields = {
        "schemas": "schema_name, comment, tags, sql",
        "tables": "schema_name, table_name, comment, tags, sql",
        "columns": "schema_name, table_name, column_name, comment, column_default",
        "views": "schema_name, view_name, comment, sql",
        "functions": "schema_name, function_name, comment, macro_definition",
        "sequences": "schema_name, sequence_name, comment, sql",
        "indexes": "schema_name, index_name, comment, sql",
        "types": "schema_name, type_name, comment, tags, labels",
    }
    for catalog, columns in fields.items():
        rows = db.sql(
            f"select {columns} from duckdb_{catalog}() where database_name=current_database()"
        ).fetchall()
        yield sorted(rows, key=repr)


def _database(path, p):
    columns = """select table_schema,table_name,column_name,data_type,is_nullable
        from information_schema.columns order by table_schema,table_name,ordinal_position"""
    with (
        duckdb.connect(
            path, read_only=True, config={"enable_external_access": "false"}
        ) as db,
        duckdb.connect() as ref,
    ):
        schema(ref)
        require(db.sql(columns).fetchall() == ref.sql(columns).fetchall(), "omop")
        require(list(_catalog(db)) == list(_catalog(ref)), "privacy")
        require(
            _rows(db, "person")
            == [
                {
                    "person_id": 1,
                    "gender_concept_id": 0,
                    "year_of_birth": p.birth_year,
                    "race_concept_id": 0,
                    "ethnicity_concept_id": 0,
                    "person_source_value": p.patient,
                }
            ],
            "omop",
        )
        require(
            _rows(db, "observation_period")
            == [
                {
                    "observation_period_id": 1,
                    "person_id": 1,
                    "observation_period_start_date": p.start,
                    "observation_period_end_date": p.end,
                    "period_type_concept_id": 32817,
                }
            ],
            "omop",
        )
        require(not _rows(db, "condition_occurrence"), "omop")
        tests = []
        drugs = []
        for e in p.events:
            require(p.start <= e.clinical <= p.end, "omop")
            if e.kind == "lab":
                tests.append(
                    {
                        "measurement_id": int(e.key[1:]),
                        "person_id": 1,
                        "measurement_concept_id": 3003785,
                        "measurement_date": e.clinical,
                        "measurement_type_concept_id": 32856,
                        "value_as_number": e.value,
                        "unit_concept_id": 8842,
                        "measurement_source_value": "2039-6",
                        "measurement_source_concept_id": 3003785,
                        "unit_source_value": "ng/mL",
                        "unit_source_concept_id": 8842,
                        "value_source_value": str(e.value),
                    }
                )
            if e.kind == "mar":
                drugs.append(
                    {
                        "drug_exposure_id": int(e.key[1:]),
                        "person_id": 1,
                        "drug_concept_id": 1318011,
                        "drug_exposure_start_date": e.clinical,
                        "drug_exposure_end_date": e.clinical,
                        "drug_type_concept_id": 32818,
                        "drug_source_value": "32592",
                        "drug_source_concept_id": 1318011,
                    }
                )
        for table, expected in [("measurement", tests), ("drug_exposure", drugs)]:

            def key(row, table=table):
                return row[table + "_id"]

            require(
                sorted(_rows(db, table), key=key) == sorted(expected, key=key), "omop"
            )

        check_audit(db, p)


def _check_resource(resource, description, *fields):
    # Derive the exact permitted XHTML independently of the projection writer.
    require(resource.keys() == {"resourceType", "id", "text", *fields}, "fhir")
    check_narrative(resource, description)


def _fhir(raw, p):
    doc = json.loads(raw)
    require(doc["resourceType"] == "Bundle" and doc["type"] == "collection", "fhir")
    require(doc.keys() == {"resourceType", "type", "entry"}, "fhir")
    entries = doc["entry"]
    require(all(x.keys() == {"fullUrl", "resource"} for x in entries), "fhir")
    by_url = {x["fullUrl"]: x["resource"] for x in entries}
    require(len(entries) == len(by_url), "fhir")
    patient = BASE + "Patient/" + p.patient
    require(
        patient in by_url and by_url[patient]["birthDate"] == str(p.birth_year), "fhir"
    )
    for url, r in by_url.items():
        require("identifier" not in r and "name" not in r, "privacy")
        require(url == BASE + r["resourceType"] + "/" + r["id"], "fhir")
        if url != patient:
            require(r["subject"] == {"reference": patient}, "fhir")
    _check_resource(by_url[patient], "Synthetic patient", "birthDate")
    common = ("subject", "status", "effectiveDateTime")
    reports = defaultdict(list)
    expected = {patient}
    for e in p.events:
        kind = {
            "lab": "Observation",
            "code": "Condition",
            "mar": "MedicationAdministration",
            "pathology": "Observation",
        }.get(e.kind)
        if not kind:
            continue
        url = BASE + kind + "/" + e.key
        expected.add(url)
        r = by_url[url]
        day = "recordedDate" if e.kind == "code" else "effectiveDateTime"
        require(r[day] == e.clinical.isoformat(), "fhir")
        when = e.clinical.isoformat()
        if e.kind == "pathology":
            (owner,) = [s for s in p.evidence if s.claim == e and s.role == "supports"]
            reports[BASE + "DiagnosticReport/" + owner.source].append((url, owner))
            require(
                r["status"] == owner.status
                and r["code"] == {"text": f"Liver pathology, part {e.part}"},
                "fhir",
            )
            text = r["valueCodeableConcept"]["text"]
            require(
                {
                    "Insufficient tissue": "insufficient",
                    "Negative for carcinoma": "negative",
                    "Metastatic adenocarcinoma of colorectal origin": "positive",
                }.get(text)
                == e.state,
                "fhir",
            )
            require(r["valueCodeableConcept"] == {"text": text}, "fhir")
            _check_resource(
                r,
                f"Liver pathology, part {e.part}. {text}.",
                *common,
                "code",
                "valueCodeableConcept",
            )
            if e.state == "positive":
                require(
                    e.primary == "colorectal"
                    and e.site == "liver"
                    and e.concept == "adenocarcinoma",
                    "fhir",
                )
            continue
        system = {"mar": RXNORM, "lab": LOINC, "code": ICD}[e.kind]
        coding = r["medicationCodeableConcept" if e.kind == "mar" else "code"]
        require(coding == {"coding": [{"system": system, "code": e.concept}]}, "fhir")
        if e.kind == "lab":
            _check_resource(
                r,
                f"Final serum CEA on {when}, {e.value} {e.unit}.",
                *common,
                "code",
                "valueQuantity",
            )
            q = r["valueQuantity"]
            require(q.keys() == {"value", "unit", "system", "code"}, "fhir")
            require(
                r["status"] == "final"
                and q["code"] == q["unit"] == e.unit
                and q["system"] == UCUM
                and Decimal(str(q["value"])) == e.value,
                "fhir",
            )
        elif e.kind == "mar":
            _check_resource(
                r,
                f"Oxaliplatin administration completed on {when}.",
                *common,
                "medicationCodeableConcept",
            )
            require(r["status"] == "completed" and e.state == "administered", "fhir")
        elif e.kind == "code":
            _check_resource(
                r,
                f"Recorded ICD-10-CM {e.concept} on {when}.",
                "subject",
                "code",
                "recordedDate",
            )
    for url, parts in reports.items():
        report = by_url[url]
        require(report["code"] == {"text": "Liver pathology"}, "fhir")
        require(all(x.keys() == {"reference"} for x in report["result"]), "fhir")
        require(
            sorted(x["reference"] for x in report["result"])
            == sorted(u for u, _ in parts),
            "fhir",
        )
        require(
            report["status"]
            == ("amended" if any(s.status == "amended" for _, s in parts) else "final"),
            "fhir",
        )
        require(
            all(
                report["effectiveDateTime"] == s.clinical.isoformat() for _, s in parts
            ),
            "fhir",
        )
        _check_resource(
            report,
            f"Liver pathology, {report['status']}. Specimen collected on {report['effectiveDateTime']}.",
            *common,
            "code",
            "result",
        )
    require(by_url.keys() == expected | reports.keys(), "fhir")
    # Canonical bytes also rule out duplicate keys and appended content.
    require(raw == (json.dumps(bundle(p), indent=2) + "\n").encode(), "fhir")
    Bundle(doc, strict=True)


def validate(directory, p):
    try:
        require(
            (directory / "lineage.json").read_bytes()
            == (p.model_dump_json(indent=2) + "\n").encode(),
            "lineage",
        )
    except OSError:
        raise ValueError("lineage") from None
    try:
        _database(directory / DB, p)
    except duckdb.Error:
        raise ValueError("omop") from None
    try:
        _fhir((directory / "bundle.json").read_bytes(), p)
    except Exception as exc:
        if isinstance(exc, ValueError) and exc.args == ("privacy",):
            raise
        raise ValueError("fhir") from None

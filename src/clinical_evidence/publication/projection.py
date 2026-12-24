"""Write a new candidate. Neither writer can change the active release."""

from collections import defaultdict

import duckdb

from .demo import BASE, HERE, LOINC, UCUM, narrative, standard
from .release import Plan

RXNORM = "http://www.nlm.nih.gov/research/umls/rxnorm"
ICD = "http://hl7.org/fhir/sid/icd-10-cm"
DB = "clinical.duckdb"


def schema(db):
    ddl, sep, _ = (HERE / "schema.sql").read_text().partition("-- Internal relations")
    if not sep:
        raise ValueError("schema_boundary")
    db.execute(ddl)
    db.execute((HERE / "release_schema.sql").read_text())


def audit_rows(p):
    for e in p.events:
        yield (
            "clinical_event",
            (
                e.key,
                e.kind,
                e.clinical,
                e.part,
                e.state,
                e.concept,
                e.model_dump_json(),
            ),
        )
    for s in p.evidence:
        yield (
            "evidence",
            (
                s.key,
                s.source,
                s.revision,
                s.kind,
                s.issued,
                s.available,
                s.locator,
                s.extractor,
                s.origin,
                s.model_dump_json(),
            ),
        )
        yield "event_evidence", (s.claim.key, s.key, s.role, s.related)
    for x in p.projections:
        yield (
            "projection",
            (x.event, x.format, x.disposition, x.target, x.report, x.status),
        )
    for m in p.mappings:
        yield (
            "mapping_decision",
            (
                m.event,
                m.system,
                m.edition,
                m.code,
                m.source_id,
                list(m.targets),
                m.domain,
                m.status,
            ),
        )
    r = p.registry
    yield (
        "registry_decision",
        (
            r.policy,
            r.eligible,
            list(r.qualifying),
            list(r.lost_support),
            r.first_qualified,
            r.refuted,
        ),
    )
    for review in p.reviews:
        yield "review", (review.target, review.reason)


def _omop(db, p):
    db.execute(
        """insert into person(person_id,gender_concept_id,year_of_birth,
        race_concept_id,ethnicity_concept_id,person_source_value) values (1,0,?,0,0,?)""",
        [p.birth_year, p.patient],
    )
    db.execute("insert into observation_period values(1,1,?,?,32817)", [p.start, p.end])
    events = {e.key: e for e in p.events}
    for x in p.projections:
        if x.format != "omop" or not x.target:
            continue
        e = events[x.event]
        table, key = x.target.split("/")
        if table == "measurement":
            test = standard("LOINC", e.concept, "Measurement")
            unit = standard("UCUM", e.unit, "Unit")
            db.execute(
                """insert into measurement(measurement_id,person_id,measurement_concept_id,
                measurement_date,measurement_type_concept_id,value_as_number,unit_concept_id,
                measurement_source_value,measurement_source_concept_id,unit_source_value,
                unit_source_concept_id,value_source_value) values (?,1,?,?,32856,?,?,?,?,?,?,?)""",
                [
                    int(key),
                    test,
                    e.clinical,
                    e.value,
                    unit,
                    e.concept,
                    test,
                    e.unit,
                    unit,
                    str(e.value),
                ],
            )
        elif table == "drug_exposure":
            drug = standard("RxNorm", e.concept, "Drug")
            db.execute(
                """insert into drug_exposure(drug_exposure_id,person_id,drug_concept_id,
                drug_exposure_start_date,drug_exposure_end_date,drug_type_concept_id,
                drug_source_value,drug_source_concept_id) values (?,1,?,?,?,32818,?,?)""",
                [int(key), drug, e.clinical, e.clinical, e.concept, drug],
            )
        else:
            raise ValueError("unknown_target")
    for table, values in audit_rows(p):
        db.execute(
            f"insert into audit.{table} values ({','.join('?' for _ in values)})",
            values,
        )


def _coding(system, code):
    return {"coding": [{"system": system, "code": code}]}


def bundle(p: Plan):
    entries = []

    def add(target, description, **fields):
        kind, key = target.split("/")
        resource = dict(
            resourceType=kind, id=key, text=narrative(description), **fields
        )
        entries.append({"fullUrl": BASE + target, "resource": resource})

    patient = "Patient/" + p.patient
    add(patient, "Synthetic patient", birthDate=str(p.birth_year))
    subject = {"reference": BASE + patient}
    reports = defaultdict(list)
    events = {e.key: e for e in p.events}
    for x in p.projections:
        if x.format != "fhir" or not x.target:
            continue
        e = events[x.event]
        day = e.clinical.isoformat()
        if e.kind == "code":
            add(
                x.target,
                f"Recorded ICD-10-CM {e.concept} on {day}.",
                subject=subject,
                code=_coding(ICD, e.concept),
                recordedDate=day,
            )
            continue
        common = {"subject": subject, "status": x.status, "effectiveDateTime": day}
        if e.kind == "lab":
            add(
                x.target,
                f"Final serum CEA on {day}, {e.value} {e.unit}.",
                **common,
                code=_coding(LOINC, e.concept),
                valueQuantity={
                    "value": float(e.value),
                    "unit": e.unit,
                    "system": UCUM,
                    "code": e.unit,
                },
            )
        elif e.kind == "mar":
            add(
                x.target,
                f"Oxaliplatin administration completed on {day}.",
                **common,
                medicationCodeableConcept=_coding(RXNORM, e.concept),
            )
        elif e.kind == "pathology":
            finding = {
                "positive": "Metastatic adenocarcinoma of colorectal origin",
                "negative": "Negative for carcinoma",
                "insufficient": "Insufficient tissue",
            }[e.state]
            label = f"Liver pathology, part {e.part}"
            add(
                x.target,
                f"{label}. {finding}.",
                **common,
                code={"text": label},
                valueCodeableConcept={"text": finding},
            )
            reports[x.report].append((x, day))
        else:
            raise ValueError("unknown_target")
    for report, parts in reports.items():
        (day,) = {d for _, d in parts}
        status = "amended" if any(x.status == "amended" for x, _ in parts) else "final"
        add(
            report,
            f"Liver pathology, {status}. Specimen collected on {day}.",
            status=status,
            subject=subject,
            code={"text": "Liver pathology"},
            effectiveDateTime=day,
            result=[{"reference": BASE + x.target} for x, _ in parts],
        )
    return {"resourceType": "Bundle", "type": "collection", "entry": entries}


def write(directory, p):
    import json

    with duckdb.connect(directory / DB) as db:
        db.execute("begin")
        schema(db)
        _omop(db, p)
        db.execute("commit")
    # DuckDB creates its own file inside the owner-only staging directory.
    (directory / DB).chmod(0o600)
    for name, payload in (
        ("bundle.json", json.dumps(bundle(p), indent=2)),
        ("lineage.json", p.model_dump_json(indent=2)),
    ):
        path = directory / name
        path.touch(mode=0o600, exist_ok=False)
        path.write_text(payload + "\n")

"""Inspect a saved, synthetic candidate in read-only mode."""

import json
import sys
from pathlib import Path

import duckdb

run = Path(sys.argv[1])
with duckdb.connect(str(run / "clinical.duckdb"), read_only=True) as db:
    db.sql("""SELECT e.source,e.revision,e.locator,link.event_id,m.measurement_id,
        m.measurement_concept_id,m.measurement_date,m.value_as_number,
        m.unit_source_value,l.fhir_id
        FROM evidence e JOIN event_evidence link USING(evidence_id)
        JOIN lineage l USING(event_id) JOIN measurement m USING(measurement_id)""").show(
        max_width=180
    )
    from clinical_evidence.publication.demo import validate

    validate(db, json.loads((run / "bundle.json").read_text()))
    print("Saved OMOP, evidence and FHIR values agree.")

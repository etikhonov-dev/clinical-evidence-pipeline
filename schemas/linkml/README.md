# LinkML Clinical Evidence & Biomarker Schema

[clinical_evidence.yaml](clinical_evidence.yaml) expresses the pipeline’s core conceptual data model as a declarative, version-controlled **LinkML** schema with explicit ontology bindings (`LOINC`, `UCUM`, `SNOMEDCT`, `ICD10CM`, `RXNORM`, `MONDO`, `NCIT`, `UBERON`, `OMOP`, `PROV`).

## Why maintain a LinkML layer alongside Pydantic and SQL?

In biomedical data curation and FAIR harmonization workflows, domain scientists and ontologists review data models in pull requests without reading Python validators or DuckDB DDL. This LinkML schema acts as a human-readable, machine-checkable contract for:

| Class | Pipeline surface validated | Ontology / standard anchors |
|---|---|---|
| `BiomarkerMeasurement` | Structured serum CEA lab inputs (`fixtures/cea.json`) | `NCIT:C16342`, `LOINC:2039-6`, `UCUM:ng/mL`, `UBERON:0001977` |
| `PathologyManifestation` | Reconciled pathology findings & assertions (`audit.clinical_event`) | `NCIT:C17610`, `MONDO:0004993`, `MONDO:0005575`, `UBERON:0002107` |
| `TerminologyMapping` | Governed vocabulary mappings (`src/clinical_evidence/publication/mappings.json`) | `OMOP:concept_id`, `PROV:Entity`, `review_multiple_targets` |
| `EvidenceProvenance` | FAIR lineage from source locator to immutable release (`audit.evidence`) | `PROV:Entity`, `PROV:wasDerivedFrom` |

## Validate offline (zero additional dependencies)

Run the standalone validator from the repository root to verify LinkML metamodel integrity (prefixes, CURIEs, slot ranges, enums) and validate live repository fixtures and R1/R2 publication audit records against the schema:

```sh
uv run --offline --no-sync python scripts/validate_linkml.py
uv run --offline --no-sync pytest -q tests/test_linkml.py
```

## Using with the upstream LinkML CLI (optional)

`clinical_evidence.yaml` follows the standard LinkML 1.x metamodel (`imports: [linkml:types]`). In an environment with `linkml` installed, you can generate JSON Schema, Pydantic, or SQL artifacts directly:

```sh
gen-json-schema schemas/linkml/clinical_evidence.yaml
gen-pydantic schemas/linkml/clinical_evidence.yaml
```

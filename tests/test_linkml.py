"""Verify LinkML schema integrity and repository instance conformance."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import validate_linkml as v


def test_linkml_schema_structure_and_ontology_curies():
    schema = v.load_schema()
    v.validate_schema(schema)
    assert set(schema["classes"]) == {
        "BiomarkerMeasurement",
        "PathologyManifestation",
        "TerminologyMapping",
        "EvidenceProvenance",
    }
    assert {"LOINC", "UCUM", "SNOMEDCT", "ICD10CM", "RXNORM", "MONDO", "NCIT", "UBERON", "PROV"} <= set(
        schema["prefixes"]
    )


def test_stdlib_yaml_fallback_matches_pyyaml():
    yaml = pytest.importorskip("yaml")
    raw = v.SCHEMA_PATH.read_text()
    assert v._load_yaml_fallback(raw) == yaml.safe_load(raw)


def test_repository_fixtures_and_releases_conform_to_linkml():
    counts = v.validate_repository(ROOT)
    assert counts == {
        "BiomarkerMeasurement": 1,
        "TerminologyMapping": 5,
        "PathologyManifestation": 4,
        "EvidenceProvenance": 4,
    }


@pytest.mark.parametrize(
    "override",
    [
        {"numeric_value": "-999"},
        {"unit": None},
        {"unit": "mg/L"},
        {"status": "unknown"},
        {"loinc_code": "invalid"},
        {"collected_date": "2025/01/04"},
        {"extra_unmodeled_field": "canary"},
    ],
)
def test_linkml_rejects_invalid_biomarker_records(override):
    schema = v.load_schema()
    valid = {
        "record_id": "synthetic-lab-01",
        "patient_id": "SYN-001",
        "issuer": "synthetic-lab",
        "origin": "synthetic",
        "status": "final",
        "specimen": "serum",
        "loinc_code": "2039-6",
        "numeric_value": "9.8",
        "unit": "ng/mL",
        "collected_date": "2025-01-04",
        "issued_date": "2025-01-05",
        "available_date": "2025-01-05",
        "coverage_start": "2025-01-01",
        "coverage_end": "2025-01-19",
        "locator": "/value",
    }
    with pytest.raises(ValueError):
        v.validate_instance(schema, "BiomarkerMeasurement", valid | override)


def test_linkml_rejects_undeclared_ontology_prefix():
    schema = v.load_schema()
    broken = dict(schema)
    broken["classes"] = dict(schema["classes"])
    broken["classes"]["BiomarkerMeasurement"] = {
        **schema["classes"]["BiomarkerMeasurement"],
        "exact_mappings": ["UNDECLARED:12345"],
    }
    with pytest.raises(ValueError, match="undeclared prefix"):
        v.validate_schema(broken)

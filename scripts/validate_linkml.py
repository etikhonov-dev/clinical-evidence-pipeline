"""Offline LinkML schema and instance validator for clinical-evidence-pipeline.

Uses PyYAML when installed and falls back to a strict stdlib subset parser so
validation runs identically under the locked minimal core environment.
"""

from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schemas/linkml/clinical_evidence.yaml"
BUILTIN_TYPES = {"string", "integer", "decimal", "boolean", "date", "uri", "uriorcurie"}


def _parse_scalar(raw: str):
    text = raw.strip()
    if text in {"true", "True"}:
        return True
    if text in {"false", "False"}:
        return False
    if text in {"null", "~", ""}:
        return None
    if (text.startswith('"') and text.endswith('"')) or (
        text.startswith("'") and text.endswith("'")
    ):
        return text[1:-1]
    if re.fullmatch(r"-?[0-9]+", text):
        return int(text)
    if re.fullmatch(r"-?[0-9]+\.[0-9]+", text):
        return float(text)
    return text


def _load_yaml_fallback(text: str) -> dict:
    """Parse the clean LinkML YAML subset (mappings, sequences, folded strings)."""
    lines = text.splitlines()
    root: dict = {}
    stack: list[tuple[int, object]] = [(-1, root)]
    i = 0
    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
        container = stack[-1][1]

        if stripped.startswith("- "):
            assert isinstance(container, list), f"Unexpected list item at line {i + 1}"
            container.append(_parse_scalar(stripped[2:]))
            i += 1
            continue

        key, sep, rest = stripped.partition(":")
        if not sep:
            raise ValueError(f"Invalid YAML line {i + 1}: {raw}")
        key = key.strip()
        val_str = rest.strip()

        if val_str == ">-":
            folded: list[str] = []
            i += 1
            while i < len(lines):
                nxt = lines[i]
                if not nxt.strip():
                    i += 1
                    continue
                nxt_indent = len(nxt) - len(nxt.lstrip(" "))
                if nxt_indent <= indent:
                    break
                folded.append(nxt.strip())
                i += 1
            assert isinstance(container, dict)
            container[key] = " ".join(folded)
            continue

        if val_str == "":
            # Peek next non-empty line to decide between list and dict
            j = i + 1
            child: object = {}
            while j < len(lines) and (
                not lines[j].strip() or lines[j].strip().startswith("#")
            ):
                j += 1
            if j < len(lines):
                nxt_indent = len(lines[j]) - len(lines[j].lstrip(" "))
                if nxt_indent > indent and lines[j].strip().startswith("- "):
                    child = []
            assert isinstance(container, dict)
            container[key] = child
            stack.append((indent, child))
            i += 1
            continue

        assert isinstance(container, dict)
        container[key] = _parse_scalar(val_str)
        i += 1

    return root


def load_schema(path: Path = SCHEMA_PATH) -> dict:
    text = path.read_text()
    try:
        import yaml
    except ImportError:
        return _load_yaml_fallback(text)
    return yaml.safe_load(text)


def _check_curie(curie: str, prefixes: dict[str, str], context: str) -> None:
    if ":" not in curie:
        raise ValueError(f"{context}: invalid CURIE {curie!r}")
    prefix = curie.split(":", 1)[0]
    if prefix not in prefixes:
        raise ValueError(f"{context}: undeclared prefix {prefix!r} in {curie!r}")


def validate_schema(schema: dict) -> None:
    for required_key in (
        "id",
        "name",
        "prefixes",
        "default_prefix",
        "classes",
        "slots",
        "enums",
    ):
        if required_key not in schema or not schema[required_key]:
            raise ValueError(f"Missing required LinkML schema key: {required_key}")

    prefixes = schema["prefixes"]
    if schema["default_prefix"] not in prefixes:
        raise ValueError("default_prefix must be declared in prefixes")

    classes = schema["classes"]
    slots = schema["slots"]
    enums = schema["enums"]
    default_range = schema.get("default_range", "string")
    valid_ranges = BUILTIN_TYPES | set(classes) | set(enums)

    for slot_name, slot_def in slots.items():
        slot_range = slot_def.get("range", default_range)
        if slot_range not in valid_ranges:
            raise ValueError(f"Slot {slot_name!r} has unknown range {slot_range!r}")
        for field in ("exact_mappings", "close_mappings"):
            for curie in slot_def.get(field, []):
                _check_curie(curie, prefixes, f"slot {slot_name}.{field}")

    for class_name, class_def in classes.items():
        for slot_name in class_def.get("slots", []):
            if slot_name not in slots:
                raise ValueError(
                    f"Class {class_name!r} references undeclared slot {slot_name!r}"
                )
        for field in ("exact_mappings", "close_mappings"):
            for curie in class_def.get(field, []):
                _check_curie(curie, prefixes, f"class {class_name}.{field}")

    for enum_name, enum_def in enums.items():
        values = enum_def.get("permissible_values", {})
        if not values:
            raise ValueError(f"Enum {enum_name!r} has no permissible_values")
        for val_name, val_def in values.items():
            if isinstance(val_def, dict) and "meaning" in val_def:
                _check_curie(
                    val_def["meaning"], prefixes, f"enum {enum_name}.{val_name}.meaning"
                )


def _validate_scalar_value(
    value, slot_name: str, slot_def: dict, enums: dict, default_range: str
) -> None:
    slot_range = slot_def.get("range", default_range)

    if slot_range in enums:
        allowed = enums[slot_range]["permissible_values"]
        if value not in allowed:
            raise ValueError(
                f"{slot_name}: {value!r} not in {slot_range} ({sorted(allowed)})"
            )
        return

    if slot_range == "boolean":
        if not isinstance(value, bool):
            raise ValueError(f"{slot_name}: expected bool, got {type(value).__name__}")
        return

    if slot_range == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{slot_name}: expected int, got {value!r}")
        if "minimum_value" in slot_def and value < slot_def["minimum_value"]:
            raise ValueError(
                f"{slot_name}: {value} < minimum_value {slot_def['minimum_value']}"
            )
        return

    if slot_range == "decimal":
        if isinstance(value, bool):
            raise ValueError(f"{slot_name}: expected decimal, got bool")
        try:
            dec = Decimal(str(value))
        except InvalidOperation as exc:
            raise ValueError(f"{slot_name}: invalid decimal {value!r}") from exc
        if not dec.is_finite():
            raise ValueError(f"{slot_name}: non-finite decimal {value!r}")
        if "minimum_value" in slot_def and dec < Decimal(str(slot_def["minimum_value"])):
            raise ValueError(
                f"{slot_name}: {dec} < minimum_value {slot_def['minimum_value']}"
            )
        return

    if slot_range == "date":
        if not isinstance(value, str):
            raise ValueError(f"{slot_name}: expected ISO date string, got {value!r}")
        if "pattern" in slot_def and not re.fullmatch(slot_def["pattern"], value):
            raise ValueError(f"{slot_name}: {value!r} does not match pattern")
        date.fromisoformat(value)
        return

    # string / uri / uriorcurie
    if not isinstance(value, str):
        raise TypeError(f"{slot_name}: expected string, got {type(value).__name__}")
    if "pattern" in slot_def and not re.fullmatch(slot_def["pattern"], value):
        raise ValueError(
            f"{slot_name}: {value!r} does not match {slot_def['pattern']!r}"
        )


def validate_instance(schema: dict, class_name: str, record: dict) -> None:
    classes = schema["classes"]
    slots = schema["slots"]
    enums = schema["enums"]
    default_range = schema.get("default_range", "string")

    if class_name not in classes:
        raise ValueError(f"Unknown LinkML class: {class_name}")

    allowed_slots = set(classes[class_name].get("slots", []))
    extra = set(record) - allowed_slots
    if extra:
        raise ValueError(f"{class_name}: unexpected fields {sorted(extra)}")

    for slot_name in classes[class_name].get("slots", []):
        slot_def = slots[slot_name]
        if slot_name not in record or record[slot_name] is None:
            if slot_def.get("required"):
                raise ValueError(f"{class_name}: missing required slot {slot_name!r}")
            continue
        value = record[slot_name]
        if slot_def.get("multivalued"):
            if not isinstance(value, list) or not value:
                raise ValueError(
                    f"{class_name}.{slot_name}: expected non-empty list"
                )
            for item in value:
                _validate_scalar_value(item, slot_name, slot_def, enums, default_range)
        else:
            _validate_scalar_value(value, slot_name, slot_def, enums, default_range)


def validate_repository(root: Path = ROOT) -> dict[str, int]:
    schema = load_schema(root / "schemas/linkml/clinical_evidence.yaml")
    validate_schema(schema)
    counts = {
        "BiomarkerMeasurement": 0,
        "TerminologyMapping": 0,
        "PathologyManifestation": 0,
        "EvidenceProvenance": 0,
    }

    # 1. Validate synthetic serum CEA biomarker fixture
    cea = json.loads((root / "fixtures/cea.json").read_text())
    validate_instance(
        schema,
        "BiomarkerMeasurement",
        {
            "record_id": cea["source"],
            "patient_id": cea["patient"],
            "issuer": "synthetic-lab",
            "origin": cea["origin"],
            "status": cea["status"],
            "specimen": cea["specimen"],
            "loinc_code": cea["loinc"],
            "numeric_value": cea["value"],
            "unit": cea["unit"],
            "collected_date": cea["collected"],
            "issued_date": cea["issued"],
            "available_date": cea["available"],
            "coverage_start": cea["coverage_start"],
            "coverage_end": cea["coverage_end"],
            "locator": "/value",
        },
    )
    counts["BiomarkerMeasurement"] += 1

    # 2. Validate governed OHDSI terminology mappings
    mappings = json.loads(
        (root / "src/clinical_evidence/publication/mappings.json").read_text()
    )
    for system in ("LOINC", "UCUM", "RxNorm", "SNOMED", "ICD10CM"):
        row = mappings[system]
        validate_instance(
            schema,
            "TerminologyMapping",
            {
                "source_system": system,
                "vocabulary_edition": row["edition"],
                "source_code": row["code"],
                "source_concept_id": row["source_id"],
                "target_domain": row["domain"],
                "target_concept_ids": row["targets"],
                "mapping_disposition": row["status"],
            },
        )
        counts["TerminologyMapping"] += 1

    # 3. Validate live R1 and R2 pathology manifestations & provenance from DuckDB audit
    from clinical_evidence.demos.reconciliation_demo import load_inputs
    from clinical_evidence.publication.publication import publish

    inputs = load_inputs()
    journey = json.loads((root / "fixtures/publication/v1/inputs.json").read_text())[
        "journey"
    ]
    rows = inputs.select(journey)
    with TemporaryDirectory() as tmp:
        out = Path(tmp)
        publish(out, "R1", rows, date(2025, 1, 17))
        publish(out, "R2", rows, date(2025, 1, 18))
        for release_id in ("R1", "R2"):
            db_path = out / "releases" / release_id / "clinical.duckdb"
            with duckdb.connect(str(db_path), read_only=True) as db:
                records = db.sql(
                    """
                    select e.event_id, e.part, e.state, ev.evidence_id, ev.source_id,
                           ev.revision, ev.origin, ev.locator, d.eligible
                    from audit.clinical_event e
                    join audit.event_evidence l using (event_id)
                    join audit.evidence ev using (evidence_id)
                    cross join audit.registry_decision d
                    where e.kind = 'pathology' and l.role = 'supports'
                    order by e.part
                    """
                ).fetchall()
            for (
                event_id,
                part,
                state,
                evidence_id,
                source_id,
                revision,
                origin,
                locator,
                eligible,
            ) in records:
                validate_instance(
                    schema,
                    "PathologyManifestation",
                    {
                        "event_id": event_id,
                        "specimen_part": part,
                        "anatomy_site": "liver",
                        "finding": "colorectal_liver_metastasis",
                        "assertion_state": state,
                        "revision": revision,
                        "locator": locator,
                        "registry_eligible": eligible,
                    },
                )
                counts["PathologyManifestation"] += 1
                validate_instance(
                    schema,
                    "EvidenceProvenance",
                    {
                        "evidence_id": evidence_id,
                        "source_document_id": source_id,
                        "revision": revision,
                        "origin": origin,
                        "locator": locator,
                        "release_id": release_id,
                    },
                )
                counts["EvidenceProvenance"] += 1

    return counts


def main() -> None:
    counts = validate_repository()
    print(json.dumps({"schema": str(SCHEMA_PATH.relative_to(ROOT)), "validated": counts}, indent=2))


if __name__ == "__main__":
    main()

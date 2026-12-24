"""Reconcile reviewed examples against previously downloaded OHDSI WebAPI responses."""

import json
import sys
from pathlib import Path

cache = Path(sys.argv[1])


def read(name):
    return json.loads((cache / (str(name) + ".json")).read_text())


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


reviewed = json.loads(
    (
        Path(__file__).resolve().parents[1] / "src/clinical_evidence/publication/mappings.json"
    ).read_text()
)
versions = {v["VOCABULARY_ID"]: v["VOCABULARY_VERSION"] for v in read("vocabularies")}
require(versions["None"] == "v5.0 27-FEB-25", "vocabulary release drift")
for system in ("LOINC", "UCUM", "RxNorm", "SNOMED", "ICD10CM"):
    mapping = reviewed[system]
    code = mapping["code"]
    src = mapping["source_id"]
    results = [read(src)] if system in ("LOINC", "UCUM") else read(code)
    (row,) = [
        r for r in results if r["CONCEPT_CODE"] == code and r["VOCABULARY_ID"] == system
    ]
    require(row["CONCEPT_ID"] == src and row["INVALID_REASON"] == "V", "source changed")
    if mapping["status"] == "standard":
        targets = [row]
    else:
        require(row["STANDARD_CONCEPT"] == "N", "source standard status changed")
        targets = [
            r
            for r in read(f"{src}-related")
            if any(
                t["RELATIONSHIP_NAME"] == "Non-standard to Standard map (OMOP)"
                for t in r["RELATIONSHIPS"]
            )
        ]
    require(
        sorted(r["CONCEPT_ID"] for r in targets) == sorted(mapping["targets"]),
        "target set changed",
    )
    require(
        all(
            r["DOMAIN_ID"] == mapping["domain"]
            and r["STANDARD_CONCEPT"] == "S"
            and r["INVALID_REASON"] == "V"
            for r in targets
        ),
        "target status or domain changed",
    )
    print(system, code, src, mapping["status"], mapping["targets"], mapping["domain"])
types = [
    (32817, "EHR"),
    (32856, "Lab"),
]
if "--publication" in sys.argv or (cache / "32818.json").is_file():
    require(
        (cache / "32818.json").is_file(),
        "missing administration type 32818, see docs/publication.md",
    )
    types.append((32818, "EHR administration record"))
else:
    print(
        "Day 1 cache only. Administration type 32818 unchecked. Use --publication to require it."
    )
for concept, label in types:
    row = read(concept)
    require(
        (
            row["CONCEPT_ID"],
            row["CONCEPT_NAME"],
            row["DOMAIN_ID"],
            row["STANDARD_CONCEPT"],
            row["INVALID_REASON"],
        )
        == (concept, label, "Type Concept", "S", "V"),
        "provenance type changed",
    )

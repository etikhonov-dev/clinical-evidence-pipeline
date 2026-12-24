"""Frozen synthetic publication regression suite and local demonstration."""

import json
from hashlib import sha256
from pathlib import Path

from . import reconciliation_demo as source

ROOT = Path(__file__).resolve().parents[3] / "fixtures/publication/v1"
PIN = "c93b3eabe809ad6f13479e284cefe2add0aed25498ab11f18ddd6f8e35dd5e15"


def frozen(root=ROOT):
    manifest = (root / "SHA256SUMS").read_bytes()
    if sha256(manifest).hexdigest() != PIN:
        raise ValueError("changed_manifest")
    files = {}
    for line in manifest.decode().splitlines():
        digest, name = line.split("  ")
        files[name] = (root / name).read_bytes()
        if sha256(files[name]).hexdigest() != digest:
            raise ValueError("changed_fixture")
    if json.loads(files["inputs.json"])["reconciliation_manifest"] != source.PIN:
        raise ValueError("changed_source")
    return files


def _read(directory):
    return [
        x["resource"]
        for x in json.loads((directory / "bundle.json").read_bytes())["entry"]
    ]


def score(directory):
    import duckdb

    resources = _read(directory)
    with duckdb.connect(directory / "clinical.duckdb", read_only=True) as db:
        eligible, refuted = db.sql(
            "select eligible,refuted from audit.registry_decision"
        ).fetchone()
        if refuted:
            raise RuntimeError("incorrect_refutation")

        def count(table):
            return db.sql(f"select count(*) from {table}").fetchone()[0]

        parts = db.sql("""select part,state,status from audit.clinical_event join audit.projection
            using(event_id) where kind='pathology' and format='fhir' order by part,state""").fetchall()
        return [
            directory.name,
            eligible,
            count("measurement"),
            count("drug_exposure"),
            count("condition_occurrence"),
            len(resources),
            sum(r["resourceType"] == "DiagnosticReport" for r in resources),
            [":".join(row) for row in parts],
            count("audit.event_evidence where role='supports'"),
            count("audit.event_evidence where role='superseded'"),
            [
                r[0]
                for r in db.sql(
                    "select reason from audit.review order by reason"
                ).fetchall()
            ],
            str(
                db.sql(
                    "select observation_period_end_date from observation_period"
                ).fetchone()[0]
            ),
        ]


def _damage(stage, fault, first):
    import duckdb

    if fault == "drug_as_lab":
        with duckdb.connect(stage / "clinical.duckdb") as db:
            db.execute("update measurement set measurement_concept_id=1318011")
        return
    if fault == "drop_lineage":
        (stage / "lineage.json").unlink()
        return
    path = stage / "bundle.json"
    b = json.loads(path.read_bytes())
    resources = [x["resource"] for x in b["entry"]]
    lab = next(r for r in resources if "valueQuantity" in r)
    if fault == "missing_patient":
        lab["subject"]["reference"] = "Patient/missing"
    elif fault == "omit_part":
        next(r for r in resources if "result" in r)["result"].pop()
    elif fault == "cea_times_ten":
        lab["valueQuantity"]["value"] = 98
    elif fault == "wrong_ucum":
        lab["valueQuantity"]["code"] = "mg/mL"
    elif fault == "unshifted_day":
        lab["effectiveDateTime"] = "2025-01-04"
    elif fault == "restore_positive":
        part = next(
            r
            for r in resources
            if r.get("valueCodeableConcept", {}).get("text") == "Insufficient tissue"
        )
        part.update(next(r for r in _read(first) if r["id"] == part["id"]))
    elif fault == "inject_accession":
        resources[0]["identifier"] = [{"value": "LAB-234"}]
    else:
        raise RuntimeError("unknown fault")
    path.write_text(json.dumps(b, indent=2) + "\n")


def _crash(root):
    import os
    from datetime import date
    from unittest.mock import patch

    from ..publication.publication import publish

    rows = source.load_inputs().select(json.loads(frozen()["inputs.json"])["journey"])
    replace = os.replace

    def stop(src, dst):
        if dst == root / "CURRENT":
            os._exit(73)
        return replace(src, dst)

    with patch.object(os, "replace", stop):
        publish(root, "R2", rows, date(2025, 1, 18))


def _failure(root, rows, fault, first):
    import subprocess
    import sys
    from datetime import date
    from unittest.mock import patch

    from ..publication import projection
    from ..publication.publication import current, publish
    from ..publication.release import prepare
    from ..publication.release_validation import validate

    def snapshot():
        return {x.name: sha256(x.read_bytes()).digest() for x in first.iterdir()}

    before = snapshot()
    if fault == "exit_before_replace":
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; from pathlib import Path; from clinical_evidence.demos.publication_demo import _crash; _crash(Path(sys.argv[1]))",
                str(root),
            ],
            check=False,
            timeout=60,
        )
        if proc.returncode != 73 or not (root / "releases/R2/manifest.json").is_file():
            raise RuntimeError("missed_crash_point")
        reason = "interrupted"
    else:
        original = projection.write

        def damaged(stage, p):
            original(stage, p)
            _damage(stage, fault, first)

        with patch.object(projection, "write", damaged):
            try:
                publish(
                    root, "R1" if fault == "reuse_id" else "R2", rows, date(2025, 1, 18)
                )
            except ValueError as exc:
                reason = str(exc)
            else:
                raise RuntimeError("unexpected_publication")
    pinned = current(root)
    if first != pinned or snapshot() != before:
        raise RuntimeError("previous_release_changed")
    validate(pinned, prepare(rows, date(2025, 1, 17)))
    return [pinned.name, reason, "intact"]


def evaluate(root):
    from datetime import date

    from ..publication.publication import current, publish

    files = frozen()
    inputs = json.loads(files["inputs.json"])
    data = source.load_inputs()
    base = data.select(inputs["journey"])
    predictions = {}
    for name, recipe in inputs["cases"].items():
        directory = root / name
        directory.mkdir(parents=True)
        fault = recipe.get("fault")
        baseline = fault or recipe.get("baseline")
        if baseline:
            first = publish(directory, "R1", base, date(2025, 1, 17))
        if fault:
            predictions[name] = _failure(directory, base, fault, first)
            continue
        selected = recipe["sources"]
        rows = base if selected == "journey" else data.select(selected)
        publish(
            directory,
            "R2" if baseline else "R1",
            rows + data.select(recipe.get("add", [])),
            date(2025, 1, recipe["day"]),
        )
        predictions[name] = score(current(directory))
    answers = json.loads(files["answers.json"])
    failed = [
        k
        for k in answers.keys() | predictions.keys()
        if answers.get(k) != predictions.get(k)
    ]
    if failed:
        raise RuntimeError(f"publication regression {sorted(failed)}")
    return len(predictions)


def main():
    import argparse
    from datetime import date
    from tempfile import TemporaryDirectory

    from ..publication.publication import current, publish

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="Fresh local publication root")
    parser.add_argument(
        "--hl7",
        type=Path,
        help="Local CLI jar and cached home, required to pass when supplied",
    )
    args = parser.parse_args()
    if args.hl7 and not args.out:
        parser.error("--hl7 requires --out")
    with TemporaryDirectory() as tmp:
        result = {"challenges_passed": evaluate(Path(tmp))}
    if args.out:
        args.out.mkdir(mode=0o700, parents=True)
        rows = source.load_inputs().select(
            json.loads(frozen()["inputs.json"])["journey"]
        )
        for version, day in (("R1", 17), ("R2", 18)):
            directory = publish(
                args.out, version, rows, date(2025, 1, day), hl7=args.hl7
            )
            values = score(directory)
            result[version] = {
                "eligible": values[1],
                "measurements": values[2],
                "administrations": values[3],
                "omop_conditions": values[4],
                "resources": values[5],
                "parts": values[7],
                "reviews": values[10],
                "hl7": json.loads((directory / "validation.json").read_bytes())["hl7"],
            }
        result["current"] = current(args.out).name
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

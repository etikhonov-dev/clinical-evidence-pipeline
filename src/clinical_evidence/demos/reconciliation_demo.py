"""Trusted synthetic input recipes, isolated from the reconciliation engine."""

import json
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from pathlib import Path

from ..privacy.privacy import Blocked
from ..reconciliation.reconcile import Crosswalk, Delivery

ROOT = Path(__file__).resolve().parents[3] / "fixtures/reconciliation/v1"
PIN = "9f3fa08b8f02f9a07905e7deb1e127d1dfa65f0dfecfe299a2133037f9ac60d6"


@dataclass(frozen=True)
class SyntheticInputs:
    crosswalk: Crosswalk
    documents: dict[str, Delivery]
    cases: dict

    def select(self, names):
        return tuple(self.documents[n] for n in names)


def frozen(root):
    manifest = (root / "SHA256SUMS").read_bytes()
    if sha256(manifest).hexdigest() != PIN:
        raise Blocked("changed_manifest")
    files = {}
    for line in manifest.decode().splitlines():
        digest, name = line.split("  ")
        files[name] = (root / name).read_bytes()
        if sha256(files[name]).hexdigest() != digest:
            raise Blocked("changed_fixture")
    return files


def _inputs(raw, root):
    data = json.loads(raw)
    lab = (root.parents[1] / "cea.json").read_bytes()
    if sha256(lab).hexdigest() != data["lab_sha256"]:
        raise Blocked("changed_lab")
    walk = Crosswalk(
        patient=data["patient"], entries=tuple(map(tuple, data["crosswalk"]))
    )
    docs = {}
    for name, row in data["documents"].items():
        payload = row.pop("payload")
        for key in ("available", "clinical", "issued"):
            row[key] = date.fromisoformat(row[key])
        row["scope"] = tuple(row.get("scope", ()))
        docs[name] = Delivery(
            **row,
            received=row["available"],
            payload=lab if payload == "@cea" else payload.encode(),
        )
    for name, repeat in data["repeat_deliveries"].items():
        docs[name] = docs[repeat["document"]].model_copy(
            update={"received": date.fromisoformat(repeat["received"])}
        )
    return SyntheticInputs(walk, docs, data["cases"])


def load_inputs(root=ROOT):
    return _inputs(frozen(root)["inputs.json"], root)


def _label(event):
    if event.kind == "lab":
        return event.part
    source = event.key.split("/")[1]
    return f"{source}/{event.part}" if event.part else source


def _scorecard(snap):
    from collections import Counter

    counts = Counter(link.role for link in snap.links)
    return {
        "events": sorted(f"{_label(e)}/{e.state}" for e in snap.events),
        "qualifying": sorted(
            _label(e) for e in snap.events if e.key in snap.qualifying
        ),
        "eligible": snap.eligible,
        "reviews": sorted(r.reason for r in snap.reviews),
        "copies": counts["dependent_copy"],
        "replays": snap.replays,
        "superseded": counts["superseded"],
        "supports": counts["supports"],
    }


def evaluate(root=ROOT):
    from random import Random

    from ..reconciliation.reconcile import reconcile

    files = frozen(root)
    data = _inputs(files["inputs.json"], root)
    predictions = {}
    for name, recipe in data.cases.items():
        rows = list(data.select(recipe["deliveries"]))
        cutoff = date.fromisoformat(recipe["as_of"])
        snap = reconcile(rows, cutoff, data.crosswalk)
        for seed in recipe.get("shuffle_seeds", []):
            Random(seed).shuffle(rows)
            if reconcile(rows, cutoff, data.crosswalk) != snap:
                raise RuntimeError("unstable_snapshot")
        predictions[name] = _scorecard(snap)
    answers = json.loads(files["answers.json"])
    if predictions != answers:
        failed = sorted(
            k
            for k in answers.keys() | predictions.keys()
            if predictions.get(k) != answers.get(k)
        )
        raise RuntimeError(f"reconciliation regression {failed}")
    return len(predictions)


def journey():
    """Fixed fictional release schedule, independent of the scoring answers."""
    from ..reconciliation.reconcile import history

    data = load_inputs()
    deliveries = data.select(
        ["lab", "scan", "ct", "note", "mar", "path", "code", "copy", "amend", "replay"]
    )
    schedule = {"R1": 17, "R2": 18, "replay": 19, "independent": 18}
    return {
        name: history(
            (*deliveries, data.documents["independent"])
            if name == "independent"
            else deliveries,
            date(2025, 1, day),
            data.crosswalk,
        )
        for name, day in schedule.items()
    }


def main():
    import argparse

    from ..reconciliation.journey_store import write

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, help="New directory for an internal synthetic DuckDB file"
    )
    args = parser.parse_args()
    passed = evaluate()
    snapshots = journey()
    if args.out:
        write(snapshots, args.out)
    print(
        json.dumps(
            {
                "passed": passed,
                "source_clock": "synthetic UTC days",
                "snapshots": {
                    name: dict(
                        _scorecard(s),
                        as_of=s.as_of,
                        first_qualified=s.first_qualified,
                        lost_support=s.lost_support,
                        refuted=s.refuted,
                    )
                    for name, s in snapshots.items()
                },
            },
            indent=2,
            default=str,
        )
    )


if __name__ == "__main__":
    main()

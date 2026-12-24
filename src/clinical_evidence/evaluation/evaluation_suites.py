"""Visible synthetic suites and independent event-identity diagnostics."""

import json
from collections import Counter
from datetime import date
from itertools import combinations
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from ..demos import reconciliation_demo as source
from ..reconciliation.reconcile import reconcile
from . import evaluation as ev
from .evaluation_adapter import predict


def save(path, data):
    with path.open("x") as f:
        json.dump(data, f, indent=2, sort_keys=True, allow_nan=False)
        f.write("\n")


def clinical(folder, model=None):
    base = ev.ROOT / "fixtures/challenges/v1"
    inputs = json.loads((base / "inputs.json").read_bytes())
    models = {"rules": None}
    if model is not None:
        models["hybrid"] = model
    predictions = {}
    for name, engine in models.items():
        rows = []
        traces = {}
        for row in inputs:
            key = row["id"]
            try:
                output, trace = predict(
                    row["kind"], row["text"], row.get("structured"), model=engine
                )
            except (RuntimeError, ValueError, OSError) as exc:
                traces[key] = {"failure": type(exc).__name__}
                continue
            rows.append(dict(id=key, **output))
            traces[key] = trace
        save(folder / f"{name}.predictions.json", rows)
        save(folder / f"{name}.traces.json", traces)
        predictions[name] = rows
    gold = json.loads((base / "answers.json").read_bytes())
    scores = {name: ev.synthetic(gold, rows) for name, rows in predictions.items()}
    if model is not None:
        scores["paired"] = ev.paired(
            ev.fact_set(gold),
            ev.fact_set(predictions["rules"]),
            ev.fact_set(predictions["hybrid"]),
        )
    return scores


def assignments(groups, snapshot, documents):
    """Match inputs by immutable revision and part, independently of event ID."""
    links = {
        link.evidence: link.event
        for link in snapshot.links
        if link.role in {"supports", "superseded"}
    }
    result = {}
    for group in groups:
        for alias in group:
            name, _, part = alias.partition("/")
            revision = documents[name].key
            result[alias] = [
                links[e.key]
                for e in snapshot.evidence
                if e.revision == revision
                and (not part or e.claim.part == part)
                and e.key in links
            ]
    return result


def pairs(groups, mapping):
    expected = {alias: i for i, g in enumerate(groups) for alias in g}
    result = {
        "same": 0,
        "distinct": 0,
        "false_merges": 0,
        "false_splits": 0,
        "unassigned_pairs": 0,
    }
    for a, b in combinations(expected, 2):
        same = expected[a] == expected[b]
        result["same" if same else "distinct"] += 1
        left, right = mapping.get(a, []), mapping.get(b, [])
        if len(left) != 1 or len(right) != 1:
            result["unassigned_pairs"] += 1
        elif (left == right) != same:
            result["false_splits" if same else "false_merges"] += 1
    return result


def reconciliation():
    data = source.load_inputs()
    snapshots = {}
    failed = set()
    for key, recipe in data.cases.items():
        rows = list(data.select(recipe["deliveries"]))
        cutoff = date.fromisoformat(recipe["as_of"])
        snap = reconcile(rows, cutoff, data.crosswalk)
        snapshots[key] = snap
        for seed in recipe.get("shuffle_seeds", []):
            Random(seed).shuffle(rows)
            if reconcile(rows, cutoff, data.crosswalk) != snap:
                failed.add(key)
    answers = json.loads(source.frozen(source.ROOT)["answers.json"])
    grouping = json.loads(
        (ev.ROOT / "fixtures/evaluation/v1/grouping.json").read_bytes()
    )
    totals = Counter()
    inflation, stale, conflicts = [], [], []
    if snapshots.keys() != answers.keys():
        raise ValueError("incomplete reconciliation")
    for key, snap in snapshots.items():
        actual = source._scorecard(snap)
        ref = answers[key]
        if ev._typed(actual) != ev._typed(ref):
            failed.add(key)
        if key in grouping:
            groups = grouping[key]
            counts = pairs(groups, assignments(groups, snap, data.documents))
            if (
                counts["false_splits"]
                or counts["false_merges"]
                or counts["unassigned_pairs"]
            ):
                failed.add(key)
            totals.update(counts)
        if (ref["copies"] or ref["replays"]) and actual["supports"] > ref["supports"]:
            inflation.append(key)
        if "value_conflict" in ref["reviews"] and (
            actual["supports"] or actual["events"]
        ):
            conflicts.append(key)
        if ref["superseded"] and "PATH-101/A/positive" in actual["events"]:
            stale.append(key)
    eligible = {k for k, v in answers.items() if v["eligible"]}
    predicted = {k for k, v in snapshots.items() if v.eligible}
    return {
        "passed": len(answers) - len(failed),
        "failed": sorted(failed),
        "pairs": dict(totals),
        "eligibility": ev._counts(eligible, predicted),
        "inflated_support": inflation,
        "stale_positives": stale,
        "conflict_leaks": conflicts,
    }


def privacy(model):
    from ..demos.privacy_demo import evaluate

    result = evaluate(model)
    for key in ("rules", "model", "combined"):
        if key in result:
            counts = result[key]
            counts.pop("median_ms")
            counts.update(
                ev.metrics(
                    counts.pop("exact"), counts.pop("extra"), counts.pop("missed")
                )
            )
    result.update(passed=result["accepted"] + result["quarantined"], texts=9, scans=3)
    return result


def publication():
    from ..demos.publication_demo import evaluate, frozen

    with TemporaryDirectory() as tmp:
        passed = evaluate(Path(tmp))
    recipes = json.loads(frozen()["inputs.json"])["cases"]
    faults = sum("fault" in row for row in recipes.values())
    return {"passed": passed, "readbacks": passed - faults, "prior_intact": faults}


def run(folder, model=None, phi=None, *, full=True):
    config = ev.contract()
    scores = clinical(folder, model)
    from ..privacy.phi_model import REVISION as phi_revision
    from ..publication.publication import _code

    results = {
        "contract": ev.PIN,
        "challenges": scores,
        "scope": "all_synthetic" if full else "clinical_only",
        "code_sha256": _code(),
        "models": {
            "ner": ev.REVISION if model is not None else None,
            "phi": phi_revision if phi is not None else None,
        },
    }

    success = all(
        v["passed"] == config["suites"]["challenges"]
        for k, v in scores.items()
        if k != "paired"
    )
    if full:
        from ..demos import imaging_demo

        for name, check in [
            ("privacy", lambda: privacy(phi)),
            ("imaging", imaging_demo.evaluate),
            ("reconciliation", reconciliation),
            ("publication", publication),
        ]:
            try:
                result = check()
            except (RuntimeError, ValueError, OSError, ImportError, KeyError) as exc:
                # A failed legacy control yields no trustworthy partial denominator.
                result = {"failure": type(exc).__name__}
            results[name] = result
            success &= result.get("passed") == config["suites"][name]
    results["passed"] = success
    save(folder / "scores.json", results)
    return results

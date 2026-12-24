"""Frozen synthetic challenge runner. Emit aggregate counts only."""

import argparse
import json
from hashlib import sha256
from pathlib import Path
from statistics import median
from time import perf_counter

from ..extraction.clinical import Span
from ..modalities.alignment import reconstruct
from ..modalities.ocr import read_page
from ..privacy.privacy import (
    Blocked,
    Identity,
    detect,
    merge,
    resolve,
    transform,
    verify_text,
)
from ..privacy.privacy_pdf import sanitize
from ..publication.demo import DEMO_SHIFT
from .ocr_demo import FULL
from .privacy_fixture import scan

ROOT = Path(__file__).resolve().parents[3] / "fixtures/privacy/v1"
PIN = "3996be39b7c231bc16330c12b14754e3ff4f44256b9e64a3194f89fec0f15e7b"
PERSON = Identity(patient="syn-001", days=DEMO_SHIFT.days)
LINKS = {("ehr", "X400"): PERSON, ("lab", "Y400"): PERSON}


def check_freeze(root):
    manifest = (root / "SHA256SUMS").read_bytes()
    if sha256(manifest).hexdigest() != PIN:
        raise Blocked("changed_manifest")
    for line in manifest.decode().splitlines():
        digest, name = line.split("  ")
        if sha256((root / name).read_bytes()).hexdigest() != digest:
            raise Blocked("changed_fixture")


def score(regions, spans):
    actual = {(r.span.start, r.span.end, r.category) for r in regions}
    expected = {(a, b, c) for a, b, c, _ in spans}
    covered = sum(
        all(any(x <= i < y for x, y, _ in actual) for i in range(a, b))
        for a, b, _ in expected
    )
    return (
        len(actual & expected),
        len(expected - actual),
        len(actual - expected),
        covered,
    )


def _scan(row):
    pdf = scan(row)
    aligned = read_page(pdf, FULL)
    if row.get("omit_left_ocr"):
        words = tuple(w for w in aligned.page.words if w.box.left >= 660)
        aligned = reconstruct(aligned.page.model_copy(update={"words": words}))
        if row["identifier"] in aligned.text:
            raise Blocked("miss_not_injected")
    result = sanitize(pdf, aligned, clinical=row["clinical"])
    return result.reading, bool(row.get("omit_left_ocr") and not result.masks)


def _text(row):
    text = row["text"]
    identity = PERSON
    if "sources" in row:
        identities = {resolve(LINKS, *pair) for pair in row["sources"]}
        if len(identities) != 1:
            raise Blocked("identity_conflict")
        identity = identities.pop()
    protect = ()
    if "protected" in row:
        start = text.index(row["protected"])
        protect = (Span(start=start, end=start + len(row["protected"])),)
    plan = transform(text, identity, known=row.get("known"), protected=protect)
    # Simulate post-transformation corruption before the verification boundary.
    staged = (plan.text + row.get("inject", "")).encode().decode()
    forbidden = tuple(v for values in row.get("known", {}).values() for v in values)
    return verify_text(plan, staged, forbidden=forbidden)


def evaluate(model=None):
    check_freeze(ROOT)
    rows = json.loads((ROOT / "inputs.json").read_bytes())
    predictions = {"rules": []}
    if model:
        predictions.update(model=[], combined=[])
    elapsed = {name: [] for name in predictions}
    outcomes = []
    protected = 0
    for row in rows:
        if "text" in row:
            text = row["text"]
            start = perf_counter()
            hits = detect(text, row.get("known"))
            predictions["rules"].append(merge(hits, len(text)))
            elapsed["rules"].append(perf_counter() - start)
            if model:
                start = perf_counter()
                neural = model.predict(text)
                predictions["model"].append(merge(neural, len(text)))
                elapsed["model"].append(perf_counter() - start)
                start = perf_counter()
                predictions["combined"].append(
                    merge(
                        (*detect(text, row.get("known")), *model.predict(text)),
                        len(text),
                    )
                )
                elapsed["combined"].append(perf_counter() - start)
        try:
            if "scan" in row:
                value, miss = _scan(row["scan"])
                protected += int(miss)
            else:
                value = _text(row)
            outcomes.append(("accept", value))
        except Blocked as exc:
            outcomes.append(("quarantine", str(exc)))
    # All predictions and staged decisions precede opening any labels for scoring.
    gold = json.loads((ROOT / "answers.json").read_bytes())
    for outcome, answer in zip(outcomes, gold, strict=True):
        if outcome[0] != answer["decision"] or (
            outcome[0] == "accept"
            and outcome[1] != answer.get("expected", answer.get("reading"))
        ):
            raise Blocked("unexpected_outcome")
    reasons = [v for decision, v in outcomes if decision == "quarantine"]
    if reasons != ["clinical_overlap", "artifact_changed"] or protected != 1:
        raise Blocked("wrong_control")
    result = {
        "accepted": len(rows) - len(reasons),
        "quarantined": len(reasons),
        "reasons": reasons,
        "ocr_miss_protected": protected,
    }
    refs = [a["spans"] for a in gold if "spans" in a]
    for name, preds in predictions.items():
        counts = [score(p, g) for p, g in zip(preds, refs, strict=True)]
        result[name] = dict(
            zip(
                ("exact", "missed", "extra", "covered"),
                map(sum, zip(*counts, strict=True)),
                strict=True,
            )
        )
        result[name]["median_ms"] = round(1000 * median(elapsed[name]), 3)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path)
    args = parser.parse_args()
    model = None
    try:
        if args.model:
            check_freeze(ROOT)
            from ..privacy.phi_model import LocalPHI

            model = LocalPHI.load(args.model)
        print(json.dumps(evaluate(model), indent=2))
    except (ValueError, RuntimeError, OSError, KeyError, ImportError):
        raise SystemExit(
            "Synthetic privacy checks failed. No derivative released."
        ) from None


if __name__ == "__main__":
    main()

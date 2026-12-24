"""Synthetic template-drift suite and batch operational drift monitor."""

import argparse
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

from pydantic import ValidationError

from ..modalities.numeric import StructuredCEA, compare_cea
from ..publication.demo import Lab, interpret
from . import evaluation as ev
from .evaluation_adapter import FIELDS, predict
from .probes import require

FOLDER = ev.ROOT / "fixtures/drift/v2"
WORKBOOK_COLUMNS = (
    "Patient-ID",
    "carcinoembryonic_antigen",
    "chemo_before_liver_resection",
    "progression_or_recurrence",
)


def verify_fixture(folder: Path = FOLDER) -> dict:
    raw = (folder / "cases.json").read_bytes()
    digest = sha256(raw).hexdigest()
    expected = (folder / "SHA256SUMS").read_text().strip()
    if expected != f"{digest}  cases.json":
        raise ValueError("drift fixture checksum mismatch")
    return json.loads(raw)


def _check_workbook_headers(headers: list[str]) -> None:
    require(
        all(headers.count(col) == 1 for col in WORKBOOK_COLUMNS),
        "workbook schema drift",
    )


def evaluate_case(case: dict, *, model=None) -> dict:
    """Run one synthetic baseline or drifted case through the real intake surface."""
    surface = case["surface"]
    case_id = case["id"]
    if surface == "pathology":
        out, trace = predict("pathology", case["text"], model=model)
        actual_facts = sorted([f[k] for k in FIELDS] for f in out["facts"])
        expected_facts = sorted(case["expected_facts"])
        actual_reviews = sorted({r["reason"] for r in trace["graph"]["reviews"]})
        expected_reviews = sorted(case["expected_reviews"])
        # Labeled canaries only. An unrelated review cannot excuse an extra
        # linked fact or the loss of a required review on a partial extraction.
        extra = Counter(map(tuple, actual_facts)) - Counter(map(tuple, expected_facts))
        silent_corruption = bool(
            extra
            or set(expected_reviews).difference(actual_reviews)
            or (not actual_reviews and actual_facts != expected_facts)
        )
        passed = (
            actual_facts == expected_facts
            and actual_reviews == expected_reviews
            and not silent_corruption
        )
        return {
            "id": case_id,
            "surface": surface,
            "drift_kind": case.get("drift_kind"),
            "passed": passed,
            "linked_facts": len(actual_facts),
            "reviews": actual_reviews,
            "abstained": len(actual_facts) == 0,
            "rejected": False,
            "silent_corruption": silent_corruption,
        }
    if surface == "ocr_lab":
        structured = StructuredCEA.model_validate(case["structured"])
        comparison = compare_cea(
            case["text"],
            structured,
            trusted_pair=True,
            document_id=case_id,
            revision=1,
            origin="synthetic",
            model=model,
        )
        actual_resolved = (
            None if comparison.resolved is None else str(comparison.resolved)
        )
        expected_resolved = case["expected_resolved"]
        expected_review = case["expected_review"]
        silent_corruption = (
            actual_resolved is not None and actual_resolved != expected_resolved
        ) or (
            comparison.review is None
            and (expected_review is not None or actual_resolved != expected_resolved)
        )
        passed = (
            actual_resolved == expected_resolved
            and comparison.review == expected_review
            and not silent_corruption
        )
        return {
            "id": case_id,
            "surface": surface,
            "drift_kind": case.get("drift_kind"),
            "passed": passed,
            "linked_facts": 1 if actual_resolved is not None else 0,
            "reviews": [comparison.review] if comparison.review else [],
            "abstained": actual_resolved is None,
            "rejected": False,
            "silent_corruption": silent_corruption,
        }
    if surface == "structured_lab":
        try:
            lab = Lab.model_validate(case["payload"])
            interpret(lab)
            accepted = True
            reason = None
        except (ValidationError, ValueError):
            accepted = False
            reason = "schema_validation"
        expected = case["expected_accepted"]
        silent_corruption = bool(not expected and accepted)
        return {
            "id": case_id,
            "surface": surface,
            "drift_kind": case.get("drift_kind"),
            "passed": accepted == expected and not silent_corruption,
            "linked_facts": 1 if accepted else 0,
            "reviews": [reason] if reason else [],
            "abstained": not accepted,
            "rejected": not accepted,
            "silent_corruption": silent_corruption,
        }
    if surface == "workbook":
        try:
            _check_workbook_headers(case["headers"])
            accepted = True
            reason = None
        except ValueError:
            accepted = False
            reason = "workbook_schema_drift"
        expected = case["expected_accepted"]
        silent_corruption = bool(not expected and accepted)
        return {
            "id": case_id,
            "surface": surface,
            "drift_kind": case.get("drift_kind"),
            "passed": accepted == expected and not silent_corruption,
            "linked_facts": 0,
            "reviews": [reason] if reason else [],
            "abstained": not accepted,
            "rejected": not accepted,
            "silent_corruption": silent_corruption,
        }
    raise ValueError(f"unsupported surface: {surface}")


def summarize_cases(results: list[dict]) -> dict:
    text_cases = [r for r in results if r["surface"] in {"pathology", "ocr_lab"}]
    pathology_cases = [r for r in results if r["surface"] == "pathology"]
    schema_cases = [
        r for r in results if r["surface"] in {"structured_lab", "workbook"}
    ]
    reviewed_text = sum(1 for r in text_cases if r["reviews"])
    abstained_path = sum(1 for r in pathology_cases if r["abstained"])
    path_facts = sum(r["linked_facts"] for r in pathology_cases)
    rejected_schema = sum(1 for r in schema_cases if r["rejected"])
    reasons = Counter(reason for r in results for reason in r["reviews"])
    return {
        "cases": len(results),
        "passed": sum(1 for r in results if r["passed"]),
        "text_cases": len(text_cases),
        "pathology_cases": len(pathology_cases),
        "schema_cases": len(schema_cases),
        "reviewed_text_cases": reviewed_text,
        "abstained_pathology_cases": abstained_path,
        "linked_facts": path_facts,
        "rejected_schema_cases": rejected_schema,
        "review_rate": reviewed_text / len(text_cases) if text_cases else 0.0,
        "abstention_rate": (
            abstained_path / len(pathology_cases) if pathology_cases else 0.0
        ),
        "fact_yield_per_pathology": (
            path_facts / len(pathology_cases) if pathology_cases else 0.0
        ),
        "rejection_rate": rejected_schema / len(schema_cases) if schema_cases else 0.0,
        "silent_corruption_count": sum(1 for r in results if r["silent_corruption"]),
        "review_reasons": dict(sorted(reasons.items())),
        "results": results,
    }


def monitor_drift(
    baseline: dict,
    candidate: dict,
    *,
    max_review_rate_delta: float = 0.20,
    min_fact_yield_ratio: float = 0.75,
    max_rejection_rate_delta: float = 0.05,
) -> dict:
    """Compare candidate batch telemetry against a frozen baseline template batch."""
    alerts = []
    review_delta = candidate["review_rate"] - baseline["review_rate"]
    if review_delta > max_review_rate_delta:
        alerts.append("review_rate_spike")
    base_yield = baseline["fact_yield_per_pathology"]
    yield_ratio = (
        candidate["fact_yield_per_pathology"] / base_yield if base_yield > 0 else 1.0
    )
    if base_yield > 0 and yield_ratio < min_fact_yield_ratio:
        alerts.append("extraction_yield_drop")
    rejection_delta = candidate["rejection_rate"] - baseline["rejection_rate"]
    if rejection_delta > max_rejection_rate_delta:
        alerts.append("schema_rejection_spike")
    # Unlabeled telemetry has no ground truth for this metric.
    corruption = candidate.get("silent_corruption_count")
    if corruption is not None and corruption > 0:
        alerts.append("silent_corruption")
    return {
        "drift_detected": bool(alerts),
        "alerts": alerts,
        "thresholds": {
            "max_review_rate_delta": max_review_rate_delta,
            "min_fact_yield_ratio": min_fact_yield_ratio,
            "max_rejection_rate_delta": max_rejection_rate_delta,
        },
        "review_rate_delta": round(review_delta, 4),
        "fact_yield_ratio": round(yield_ratio, 4),
        "rejection_rate_delta": round(rejection_delta, 4),
        "silent_corruption_count": corruption,
    }


def run_suite(folder: Path = FOLDER, *, model=None) -> dict:
    fixture = verify_fixture(folder)
    baseline_rows = [evaluate_case(c, model=model) for c in fixture["baseline"]]
    drifted_rows = [evaluate_case(c, model=model) for c in fixture["drifted"]]
    baseline = summarize_cases(baseline_rows)
    drifted = summarize_cases(drifted_rows)
    monitor = monitor_drift(baseline, drifted)
    passed = (
        baseline["passed"] == baseline["cases"]
        and drifted["passed"] == drifted["cases"]
        and baseline["silent_corruption_count"] == 0
        and drifted["silent_corruption_count"] == 0
        and monitor["drift_detected"] is True
        and "silent_corruption" not in monitor["alerts"]
    )
    return {
        "passed": passed,
        "variant": "hybrid" if model is not None else "rules",
        "baseline": baseline,
        "drifted": drifted,
        "monitor": monitor,
    }


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ner", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    model = None
    if args.ner is not None:
        from ..extraction.inference import LocalClinicalNER

        config = ev.contract(ev.ROOT)
        model = LocalClinicalNER.load(
            args.ner,
            threads=config["ner"]["threads"],
            batch_size=config["ner"]["batch_size"],
        )
    report = run_suite(model=model)
    payload = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with args.out.open("x") as f:
            f.write(payload)
    else:
        print(payload, end="")
    if not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

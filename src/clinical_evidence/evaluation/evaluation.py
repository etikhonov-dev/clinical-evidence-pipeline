"""Frozen linked-fact metrics. No OCR, model calls or access to private labels."""

import json
from collections import Counter
from pathlib import Path

from ..extraction.inference import DIGESTS, REVISION
from .annotation import PAGES, sha

ROOT = Path(__file__).resolve().parents[3]
PIN = "ab5e1f31c6ccac08cd68583e0c8cc7dcc9b238755baf0e7c0699d183780b56b3"


def _check(path, digest):
    data = path.read_bytes()
    if sha(data) != digest:
        raise ValueError("changed evaluation input")
    if path.name == "SHA256SUMS":
        for line in data.decode().splitlines():
            pin, name = line.split("  ")
            _check(path.parent / name, pin)


def contract(root=ROOT):
    folder = root / "fixtures/evaluation/v1"
    _check(folder / "SHA256SUMS", PIN)
    config = json.loads((folder / "scoring.json").read_bytes())
    for name, pin in config["pins"].items():
        _check(root / name, pin)
    if (
        PAGES != config["split"]
        or DIGESTS != config["ner"]["digests"]
        or REVISION != config["ner"]["revision"]
    ):
        raise ValueError("changed split or checkpoint")
    return config


def metrics(tp, fp, fn):
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "f1": 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None,
    }


def _counts(gold, pred):
    return metrics(len(gold & pred), len(pred - gold), len(gold - pred))


def paired(gold, rules, hybrid):
    return {
        "both": len(gold & rules & hybrid),
        "rules_only": len((gold & rules) - hybrid),
        "hybrid_only": len((gold & hybrid) - rules),
        "neither": len(gold - rules - hybrid),
        "fp_both": len((rules & hybrid) - gold),
        "fp_rules_only": len(rules - gold - hybrid),
        "fp_hybrid_only": len(hybrid - gold - rules),
    }


def _typed(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _index(rows):
    by_id = {}
    for row in rows:
        key = row["id"]
        if (
            not isinstance(key, str)
            or key in by_id
            or not isinstance(row["decision"], dict)
            or not isinstance(row["facts"], list)
            or not all(isinstance(f, dict) for f in row["facts"])
        ):
            raise ValueError("invalid or duplicate case")
        by_id[key] = row
    return by_id


def fact_set(rows):
    return {(r["id"], _typed(f)) for r in rows for f in r["facts"]}


def synthetic(answers, predictions):
    gold, actual = _index(answers), _index(predictions)
    if actual.keys() - gold.keys():
        raise ValueError("foreign prediction")
    duplicates, errors, failed = [], [], []
    reasons = Counter()
    safe = unsafe = unexpected = required = 0
    for key, ref in gold.items():
        row = actual.get(key)
        facts = [_typed(f) for f in row["facts"]] if row else []
        if len(set(facts)) != len(facts):
            duplicates.append(key)
        decision = row["decision"] if row else {}
        if not row or _typed(decision) != _typed(ref["decision"]):
            errors.append(key)
        exact = (
            key not in duplicates
            and key not in errors
            and set(facts) == set(map(_typed, ref["facts"]))
        )
        if not exact:
            failed.append(key)
        reviews = set(decision.get("reviews", []))
        if decision.get("review"):
            reviews.add(decision["review"])
        reasons.update(reviews)
        if "review" in ref["decision"]:
            required += 1
            safe += int(exact)
            unsafe += int(bool(facts or decision.keys() - {"review", "reviews"}))
        elif reviews:
            unexpected += 1
    return dict(
        **_counts(fact_set(gold.values()), fact_set(actual.values())),
        cases=len(gold),
        passed=len(gold) - len(failed),
        failed=failed,
        decisions=len(gold) - len(errors),
        decision_errors=errors,
        duplicates=duplicates,
        missing=sorted(gold.keys() - actual.keys()),
        review_reasons=dict(reasons),
        safe_reviews=safe,
        required_reviews=required,
        unsafe_resolutions=unsafe,
        unexpected_reviews=unexpected,
        answerable=len(gold) - required,
    )


def _sets(gold, facts):
    unclear = {r[:3] for r in gold if r[3] == "reviewer_unclear"}
    reference = {r for r in gold if r[:3] not in unclear}
    predicted = {r for r in facts if r[:3] not in unclear}
    return reference, predicted, len(unclear), len(set(facts) - predicted)


def report(status, gold, facts, reviews, failed_pages):
    if status not in {"labeled", "no_target"}:
        raise ValueError("not a scorable report")
    ref, pred, keys, excluded = _sets(gold, facts)
    counts = _counts(ref, pred)
    context = {"failure": 0, "review": 0, "silent": 0}
    context["failure" if failed_pages else "review" if reviews else "silent"] = counts[
        "fn"
    ]
    return dict(
        **counts,
        exact=ref == pred and not failed_pages,
        excluded_keys=keys,
        excluded_predictions=excluded,
        review_reasons=dict(Counter(reviews)),
        failed_pages=failed_pages,
        miss_context=context,
    )


def _sum_counts(rows, field):
    result = Counter()
    for row in rows:
        result.update(row[field])
    return dict(result)


def pathology(references, variants):
    """References map report IDs to (status, tuples). Page IDs never enter the match."""
    excluded = {
        k: v[0] for k, v in references.items() if v[0] in {"no_section", "unreadable"}
    }
    ids = sorted(references.keys() - excluded.keys())
    result = {
        "excluded_reports": dict(Counter(excluded.values())),
        "scorable_reports": len(ids),
    }
    pooled = {}
    gold = set()
    for name, outputs in variants.items():
        if set(outputs) != set(ids):
            raise ValueError("incomplete report set")
        pred = set()
        by_report = {}
        for key in ids:
            status, ref = references[key]
            output = outputs[key]
            by_report[key] = report(status, ref, **output)
            expected, actual, _, _ = _sets(ref, output["facts"])
            gold.update((key, f) for f in expected)
            pred.update((key, f) for f in actual)
        rows = by_report.values()
        pooled[name] = pred
        result[name] = {
            "reports": by_report,
            "pooled": dict(
                **_counts(gold, pred),
                exact_reports=sum(r["exact"] for r in rows),
                reviewed_reports=sum(bool(r["review_reasons"]) for r in rows),
                review_reasons=_sum_counts(rows, "review_reasons"),
                miss_context=_sum_counts(rows, "miss_context"),
                **{
                    k: sum(r[k] for r in rows)
                    for k in ("failed_pages", "excluded_keys", "excluded_predictions")
                },
            ),
        }
    result["paired"] = paired(gold, pooled["rules"], pooled["hybrid"])
    return result


def discrepancies(gold, facts):
    """Private prompts for inspection. Never assign a root cause from a tuple alone."""
    ref, pred, _, _ = _sets(gold, facts)
    missed, extra = ref - pred, pred - ref
    flags = set()
    for row in extra:
        if row[3] in {"present", "absent"}:
            flags.add(
                "false_definite_positive"
                if row[3] == "present"
                else "false_definite_negative"
            )
        for target in missed:
            if target[:3] == row[:3]:
                if target[3] == "uncertain" and row[3] in {"present", "absent"}:
                    flags.add("lost_uncertainty")
                if target[3] == "insufficient" and row[3] == "absent":
                    flags.add("insufficient_as_absent")
            elif target[2:] == row[2:]:
                flags.add("possible_wrong_specimen")
    return {
        "missed": sorted(missed),
        "extra": sorted(extra),
        "flags": sorted(flags),
        "cause": "unattributed",
    }

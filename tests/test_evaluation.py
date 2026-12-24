import json
import shutil
from pathlib import Path

import pytest

from clinical_evidence.evaluation import evaluation as ev

ROOT = Path(__file__).resolve().parents[1]
EX = json.loads((ROOT / "fixtures/evaluation/v1/examples.json").read_bytes())


def facts(keys):
    return [tuple(EX["legend"][k]) for k in keys]


def row(keys, decision):
    name = "review" if isinstance(decision, str) else "value"
    return {
        "id": "X",
        "facts": [{"key": k} for k in keys],
        "decision": {name: decision},
    }


@pytest.mark.parametrize("case", EX["synthetic"], ids=lambda c: c[0])
def test_synthetic(case):
    _, gold, decision, predicted, actual, tp, fp, fn, correct, passed = case
    out = [] if predicted is None else [row(predicted, actual)]
    score = ev.synthetic([row(gold, decision)], out)
    assert [score[k] for k in ("tp", "fp", "fn", "decisions", "passed")] == [
        tp,
        fp,
        fn,
        int(correct),
        int(passed),
    ]
    assert score["decision_errors"] == ([] if correct else ["X"])
    assert score["duplicates"] == (["X"] if case[0] == "duplicate" else [])
    assert score["unsafe_resolutions"] == int(case[0] == "unsafe")
    assert score["unexpected_reviews"] == int(case[0] == "unexpected")
    assert score["safe_reviews"] == int(case[0] == "required")
    assert score["missing"] == (["X"] if predicted is None else [])


@pytest.mark.parametrize("case", EX["pathology"], ids=lambda c: c[0])
def test_pathology(case):
    (
        _,
        status,
        gold,
        predicted,
        failures,
        reviews,
        tp,
        fp,
        fn,
        exact,
        unclear,
        excluded,
    ) = case
    score = ev.report(
        status, facts(gold), facts(predicted), ["ambiguous_part"] * reviews, failures
    )
    assert [
        score[k]
        for k in ("tp", "fp", "fn", "exact", "excluded_keys", "excluded_predictions")
    ] == [tp, fp, fn, exact, unclear, excluded]
    context = "failure" if failures else "review" if reviews else "silent"
    assert score["miss_context"][context] == fn
    assert sum(score["miss_context"].values()) == fn


@pytest.mark.parametrize("case", EX["ratios"])
def test_ratios(case):
    score = ev.metrics(*case[:3])
    assert [score[k] for k in ("precision", "recall", "f1")] == case[3:]


def test_foreign_duplicate_or_draft():
    gold = row("a", True)
    for predictions in [[gold, gold], [dict(gold, id="Y")]]:
        with pytest.raises(ValueError):
            ev.synthetic([gold], predictions)
    with pytest.raises(ValueError):
        ev.report("draft", [], [], [], 0)


def test_pooled_does_not_match_between_reports():
    refs = {
        "X": ("labeled", facts("a")),
        "Y": ("no_target", []),
        "Z": ("unreadable", []),
        "W": ("no_section", []),
    }
    predictions = {
        "X": {"facts": [], "reviews": [], "failed_pages": 0},
        "Y": {"facts": facts("a"), "reviews": [], "failed_pages": 0},
    }
    score = ev.pathology(refs, {"rules": predictions, "hybrid": predictions})
    assert score["excluded_reports"] == {"no_section": 1, "unreadable": 1}
    pooled = score["rules"]["pooled"]
    assert (pooled["tp"], pooled["fp"], pooled["fn"]) == (0, 1, 1)
    assert score["paired"]["neither"] == score["paired"]["fp_both"] == 1
    with pytest.raises(ValueError):
        ev.pathology(refs, {"rules": predictions, "hybrid": {}})


def test_paired_uses_fact_identity_and_exclusions():
    refs = {"X": ("labeled", facts("ab")), "Y": ("labeled", facts("u"))}

    def variant(keys):
        return {
            k: {"facts": facts(v), "reviews": [], "failed_pages": 0}
            for k, v in [("X", keys), ("Y", "a")]
        }

    result = ev.pathology(refs, {"rules": variant("ac"), "hybrid": variant("bd")})
    assert result["paired"] == {
        "both": 0,
        "rules_only": 1,
        "hybrid_only": 1,
        "neither": 0,
        "fp_both": 0,
        "fp_rules_only": 1,
        "fp_hybrid_only": 1,
    }
    assert result["rules"]["pooled"]["recall"] == 0.5


@pytest.mark.parametrize(
    "path",
    [
        "fixtures/evaluation/v1/SHA256SUMS",
        "fixtures/evaluation/v1/grouping.json",
        "fixtures/privacy/v1/answers.json",
        "docs/annotation.md",
    ],
)
def test_drift(tmp_path, path):
    for folder in ("docs", "fixtures"):
        shutil.copytree(ROOT / folder, tmp_path / folder)
    assert ev.contract(tmp_path)["suites"]["challenges"] == 12
    with (tmp_path / path).open("ab") as f:
        f.write(b" ")
    with pytest.raises(ValueError, match="changed"):
        ev.contract(tmp_path)


def test_discrepancies_keep_unclear_out_and_signal_consequences():
    gold = facts("i") + [
        ("B", "liver", "carcinoma", "uncertain"),
        ("C", "node", "nodal_spread", "present"),
        ("D", "bowel", "carcinoma", "reviewer_unclear"),
    ]
    predicted = facts("c") + [
        ("B", "liver", "carcinoma", "present"),
        ("E", "node", "nodal_spread", "present"),
        ("D", "bowel", "carcinoma", "absent"),
    ]
    errors = ev.discrepancies(gold, predicted)
    assert len(errors["missed"]) == len(errors["extra"]) == 3
    assert set(errors["flags"]) == {
        "false_definite_positive",
        "false_definite_negative",
        "lost_uncertainty",
        "insufficient_as_absent",
        "possible_wrong_specimen",
    }
    assert errors["cause"] == "unattributed"


def test_compound_reviews_count_once_and_empty_decision_is_no_resolution():
    output = row("", False)
    output["decision"] = {"reviews": ["ambiguous_part", "uncertain_context"]}
    result = ev.synthetic([row("a", True)], [output])
    assert result["unexpected_reviews"] == 1
    assert result["review_reasons"] == {"ambiguous_part": 1, "uncertain_context": 1}
    output["decision"] = {}
    result = ev.synthetic([row("", "value_conflict")], [output])
    assert result["unsafe_resolutions"] == 0 and result["passed"] == 0

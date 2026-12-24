import json

import pytest

from clinical_evidence.evaluation import evaluation_suites as suites


def test_pair_denominators_and_errors():
    groups = [["a", "b"], ["c"]]
    result = suites.pairs(groups, {"a": ["1"], "b": ["2"], "c": ["1"]})
    assert result == {
        "same": 1,
        "distinct": 2,
        "false_splits": 1,
        "false_merges": 1,
        "unassigned_pairs": 0,
    }
    assert suites.pairs(groups, {"a": ["1", "2"], "c": ["3"]})["unassigned_pairs"] == 3


def test_real_reconciliation_recipes():
    r = suites.reconciliation()
    assert r["passed"] == 18 and not r["failed"]
    assert r["pairs"] == {
        "same": 4,
        "distinct": 10,
        "false_merges": 0,
        "false_splits": 0,
        "unassigned_pairs": 0,
    }
    assert r["eligibility"]["tp"] == 4
    assert not any(
        r[k] for k in ("conflict_leaks", "inflated_support", "stale_positives")
    )


def test_equal_counts_cannot_hide_swapped_links(monkeypatch):
    original = suites.assignments

    def changed(*args):
        mapping = original(*args)
        if "other_lab" in mapping:
            mapping["other_lab"] = mapping["lab"]
        return mapping

    monkeypatch.setattr(suites, "assignments", changed)
    result = suites.reconciliation()
    assert result["pairs"]["false_merges"] == 1
    assert result["failed"] == ["R04"]


def test_output_written_before_answers_and_no_ids(tmp_path, monkeypatch):
    original = suites.predict
    seen = []

    def spy(kind, text, structured=None, *, model=None):
        seen.append(kind)
        return original(kind, text, structured, model=model)

    monkeypatch.setattr(suites, "predict", spy)
    original_loads = json.loads

    def loads(data, *args, **kwargs):
        if b'"active_patient_diagnosis"' in (
            data if isinstance(data, bytes) else data.encode()
        ):
            assert len(seen) == 12
            assert (tmp_path / "rules.predictions.json").exists()
            assert (tmp_path / "rules.traces.json").exists()
        return original_loads(data, *args, **kwargs)

    monkeypatch.setattr(json, "loads", loads)
    out = suites.clinical(tmp_path)
    assert out["rules"]["passed"] == 12
    assert "hybrid" not in out
    with pytest.raises(FileExistsError):
        suites.clinical(tmp_path)


def test_model_failure_leaves_explicit_missing_outputs(tmp_path):
    class Broken:
        def predict_batch(self, *args):
            raise RuntimeError("unavailable")

    result = suites.clinical(tmp_path, Broken())
    assert result["hybrid"]["passed"] == 0
    assert result["hybrid"]["fn"] == 13
    assert len(result["hybrid"]["missing"]) == 12
    assert result["paired"]["rules_only"] == 13


def test_cli_rules_only(tmp_path, capsys):
    from clinical_evidence.demos.evaluation_demo import main

    path = tmp_path / "clinical"
    main(["synthetic", "--clinical-only", "--out", str(path)])
    scores = json.loads((path / "scores.json").read_bytes())
    assert scores["passed"] and scores["challenges"]["rules"]["tp"] == 13
    assert "hybrid" not in scores["challenges"]
    with pytest.raises(SystemExit):
        main(["synthetic", "--clinical-only", "--out", str(path)])


def test_failed_suite_cannot_pass(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace

    import clinical_evidence.demos

    def failure():
        raise ValueError("untrusted detail")

    fake_imaging = SimpleNamespace(evaluate=lambda: {"passed": 14})
    monkeypatch.setattr(suites, "privacy", lambda _: failure())
    monkeypatch.setattr(
        clinical_evidence.demos,
        "imaging_demo",
        fake_imaging,
        raising=False,
    )
    monkeypatch.setitem(
        sys.modules, "clinical_evidence.demos.imaging_demo", fake_imaging
    )
    monkeypatch.setattr(suites, "publication", lambda: {"passed": 20})
    result = suites.run(tmp_path)
    assert result["passed"] is False
    assert result["privacy"] == {"failure": "ValueError"}
    assert "untrusted" not in (tmp_path / "scores.json").read_text()


def test_synthetic_provenance(tmp_path):
    result = suites.run(tmp_path, full=False)
    assert result["scope"] == "clinical_only"
    assert result["models"] == {"ner": None, "phi": None}
    assert len(result["code_sha256"]) == 64

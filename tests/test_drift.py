"""Synthetic template-drift detection and fail-safe abstention tests."""

import json
import os
from hashlib import sha256
from pathlib import Path

import pytest

from clinical_evidence import drift

V1_FOLDER = Path(__file__).resolve().parents[1] / "fixtures/drift/v1"
FOLDER = Path(__file__).resolve().parents[1] / "fixtures/drift/v2"


def test_drift_fixture_checksum():
    for folder in (V1_FOLDER, FOLDER):
        data = (folder / "cases.json").read_bytes()
        digest = sha256(data).hexdigest()
        assert (folder / "SHA256SUMS").read_text() == f"{digest}  cases.json\n"


def test_run_suite_detects_template_drift_without_silent_corruption():
    report = drift.run_suite(FOLDER)
    assert report["passed"] is True
    assert report["baseline"]["cases"] == 6
    assert report["baseline"]["passed"] == 6
    assert report["baseline"]["review_rate"] == 0.0
    assert report["baseline"]["rejection_rate"] == 0.0
    assert report["baseline"]["silent_corruption_count"] == 0

    assert report["drifted"]["cases"] == 13
    assert report["drifted"]["passed"] == 13
    assert report["drifted"]["review_rate"] == 1.0
    assert report["drifted"]["rejection_rate"] == 1.0
    assert report["drifted"]["silent_corruption_count"] == 0

    monitor = report["monitor"]
    assert monitor["drift_detected"] is True
    assert set(monitor["alerts"]) == {
        "review_rate_spike",
        "extraction_yield_drop",
        "schema_rejection_spike",
    }
    assert monitor["silent_corruption_count"] == 0


def test_monitor_drift_quiet_on_matching_baseline():
    baseline = drift.summarize_cases(
        [
            drift.evaluate_case(c)
            for c in json.loads((FOLDER / "cases.json").read_bytes())["baseline"]
        ]
    )
    monitor = drift.monitor_drift(baseline, baseline)
    assert monitor["drift_detected"] is False
    assert monitor["alerts"] == []


def test_monitor_drift_flags_silent_corruption():
    baseline = {
        "cases": 4,
        "text_cases": 2,
        "schema_cases": 2,
        "reviewed_text_cases": 0,
        "abstained_pathology_cases": 0,
        "pathology_cases": 2,
        "linked_facts": 4,
        "rejected_schema_cases": 0,
        "review_rate": 0.0,
        "abstention_rate": 0.0,
        "fact_yield_per_pathology": 2.0,
        "rejection_rate": 0.0,
        "silent_corruption_count": 0,
    }
    corrupted = dict(baseline, silent_corruption_count=1)
    monitor = drift.monitor_drift(baseline, corrupted)
    assert monitor["drift_detected"] is True
    assert "silent_corruption" in monitor["alerts"]


def test_cli_writes_create_only_report(tmp_path):
    out = tmp_path / "drift-report.json"
    drift.main(["--out", str(out)])
    saved = json.loads(out.read_bytes())
    assert saved["passed"] is True
    assert saved["monitor"]["drift_detected"] is True
    with pytest.raises(FileExistsError):
        drift.main(["--out", str(out)])


def test_optional_hybrid_template_drift():
    ner = os.environ.get("TEST_NER_DIR")
    if not ner:
        pytest.skip("set TEST_NER_DIR to exercise hybrid template drift")
    from clinical_evidence.inference import LocalClinicalNER

    model = LocalClinicalNER.load(Path(ner), threads=2, batch_size=4)
    report = drift.run_suite(FOLDER, model=model)
    assert report["passed"] is True
    assert report["drifted"]["silent_corruption_count"] == 0
    assert report["monitor"]["drift_detected"] is True

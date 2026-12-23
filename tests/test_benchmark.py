"""Tests for cold/warm performance, CPU, throughput and process-tree memory benchmarking."""

import json
import os
import subprocess
import sys

import pytest

from clinical_evidence import benchmark


def test_maxrss_normalization_darwin_vs_linux():
    assert benchmark.maxrss_to_bytes(1048576, "darwin") == 1048576
    assert benchmark.maxrss_to_bytes(1024, "linux") == 1048576


def test_percentile_and_phase_summary_math():
    assert benchmark.percentile([0.1, 0.2, 0.3, 0.4, 0.5], 50) == pytest.approx(0.3)
    assert benchmark.percentile([0.1, 0.2, 0.3, 0.4, 0.5], 95) == pytest.approx(0.48)
    summary = benchmark.summarize_phase(
        mode="warm",
        iterations=4,
        items_per_iteration=12,
        item_unit="documents",
        iteration_wall_seconds=[0.10, 0.12, 0.11, 0.15],
        total_wall_seconds=0.48,
        cpu_user_seconds=0.36,
        cpu_system_seconds=0.06,
        peak_tree_rss_bytes=200 * 1024**2,
        rusage_self_maxrss_bytes=180 * 1024**2,
        rusage_children_maxrss_bytes=40 * 1024**2,
        max_live_processes=2,
        samples=10,
    )
    assert summary["items_total"] == 48
    assert summary["throughput_per_minute"] == pytest.approx(48 / 0.48 * 60.0)
    assert summary["cpu_total_seconds"] == pytest.approx(0.42)
    assert summary["cpu_utilization_cores"] == pytest.approx(0.42 / 0.48)
    assert summary["rusage_upper_bound_bytes"] == 220 * 1024**2
    assert summary["within_memory_target"] is True
    assert summary["memory_target_bytes"] == 6 * 1024**3


def test_phase_summary_flags_memory_target_breach():
    over = 6 * 1024**3 + 1024
    summary = benchmark.summarize_phase(
        mode="cold",
        iterations=1,
        items_per_iteration=1,
        item_unit="pages",
        iteration_wall_seconds=[1.0],
        total_wall_seconds=1.0,
        cpu_user_seconds=0.5,
        cpu_system_seconds=0.1,
        peak_tree_rss_bytes=over,
        rusage_self_maxrss_bytes=over,
        rusage_children_maxrss_bytes=0,
        max_live_processes=1,
        samples=2,
    )
    assert summary["within_memory_target"] is False
    assert summary["headroom_bytes"] == -1024


def test_process_tree_sampler_tracks_parent_and_child_rss():
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "import subprocess, sys, time; "
                "c = subprocess.Popen([sys.executable, '-c', 'import time; buf = bytearray(8*1024*1024); time.sleep(0.25)']); "
                "time.sleep(0.25); c.wait()"
            ),
        ]
    )
    sampler = benchmark.ProcessTreeSampler(proc.pid, interval_seconds=0.01)
    sampler.start()
    try:
        assert proc.wait(timeout=10) == 0
    finally:
        stats = sampler.stop()
    assert stats["samples"] >= 1
    assert stats["peak_tree_rss_bytes"] > 8 * 1024**2
    assert stats["max_live_processes"] >= 2


def test_benchmark_clinical_rules_cold_and_warm(tmp_path):
    report = benchmark.run_benchmarks(
        workloads=("clinical_rules",),
        warm_iterations=2,
    )
    assert report["memory_target_gib"] == 6.0
    assert report["all_within_memory_target"] is True
    entry = report["workloads"]["clinical_rules"]
    assert entry["cold"]["iterations"] == 1
    assert entry["warm"]["iterations"] == 2
    assert entry["cold"]["wall_seconds"] > 0
    assert entry["warm"]["mean_wall_seconds"] > 0
    assert entry["warm"]["throughput_per_minute"] > 0
    assert entry["cold"]["peak_tree_rss_bytes"] > 0
    assert entry["cold"]["rusage_upper_bound_bytes"] < benchmark.MEMORY_TARGET_BYTES

    out = tmp_path / "bench.json"
    benchmark.main(
        ["--workloads", "clinical_rules", "--warm-iterations", "2", "--out", str(out)]
    )
    saved = json.loads(out.read_bytes())
    assert saved["all_within_memory_target"] is True
    assert "clinical_rules" in saved["workloads"]


def test_optional_ocr_benchmark_observes_child_processes():
    if os.environ.get("TEST_OCR") != "1":
        pytest.skip("set TEST_OCR=1 to exercise Poppler/Tesseract benchmark")
    report = benchmark.run_benchmarks(
        workloads=("ocr_rules", "end_to_end_rules"),
        warm_iterations=2,
    )
    entry = report["workloads"]["ocr_rules"]
    assert entry["cold"]["rusage_children_maxrss_bytes"] > 0
    assert entry["warm"]["within_memory_target"] is True
    assert entry["warm"]["throughput_per_minute"] > 0
    e2e = report["workloads"]["end_to_end_rules"]
    assert e2e["cold"]["within_memory_target"] is True
    assert e2e["warm"]["within_memory_target"] is True

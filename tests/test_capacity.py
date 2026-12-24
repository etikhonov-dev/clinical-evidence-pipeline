"""Tests for peak-arrival capacity, utilization, hardware and review cost modeling."""

import json

import pytest

from clinical_evidence.evaluation import capacity


def _sample_timings(variant="rules"):
    return capacity.MeasuredTimings(
        variant=variant,
        text_doc_seconds=0.002 if variant == "rules" else 0.05,
        ocr_page_seconds=0.35 if variant == "rules" else 0.42,
        publish_release_seconds=0.25,
        peak_worker_memory_gib=0.25 if variant == "rules" else 0.85,
    )


def test_model_scenario_computes_exact_arrivals_utilization_and_costs():
    timings = _sample_timings("rules")
    scenario = capacity.WorkloadScenario(
        name="center",
        documents_per_day=250,
        operating_days_per_year=260,
        daily_operating_hours=10.0,
        peak_burst_multiplier=3.0,
        scanned_pdf_fraction=0.20,
        pages_per_scanned_pdf=2.0,
        releases_per_day=4,
        review_rate=0.20,
    )
    hw = capacity.HardwareAssumptions()
    review = capacity.ReviewCostAssumptions()
    out = capacity.model_scenario(timings, scenario, hw, review)

    assert out["arrivals"]["average_docs_per_hour"] == pytest.approx(25.0)
    assert out["arrivals"]["peak_docs_per_hour"] == pytest.approx(75.0)
    assert out["arrivals"]["annual_documents"] == 65000

    # Expected extract seconds/doc = 0.8*0.002 + 0.2*(2*0.35) = 0.0016 + 0.14 = 0.1416
    assert out["service"]["expected_extract_seconds_per_doc"] == pytest.approx(0.1416)
    assert out["sizing"]["required_extract_workers"] == 1
    assert out["sizing"]["required_nodes"] == 1
    assert out["sizing"]["peak_extract_utilization"] < 0.01
    assert out["sizing"]["duckdb_writer_within_target"] is True

    # Review: 65,000 * 0.20 = 13,000 docs * 4 min / 60 = 866.6667 hrs * $65 = $56,333.33
    assert out["costs"]["annual_reviewed_docs"] == 13000
    assert out["costs"]["annual_review_hours"] == pytest.approx(
        13000 * 4.0 / 60.0, abs=0.01
    )
    assert out["costs"]["annual_review_cost_usd"] == pytest.approx(
        13000 * (4.0 / 60.0) * 65.0, abs=0.02
    )
    assert out["costs"]["review_share_of_total_on_prem"] > 0.95


def test_high_burst_scales_workers_and_nodes_to_keep_utilization_bounded():
    timings = capacity.MeasuredTimings(
        variant="hybrid",
        text_doc_seconds=0.05,
        ocr_page_seconds=2.0,
        publish_release_seconds=0.5,
        peak_worker_memory_gib=1.0,
    )
    heavy = capacity.WorkloadScenario(
        name="heavy_ocr_burst",
        documents_per_day=50000,
        operating_days_per_year=260,
        daily_operating_hours=10.0,
        peak_burst_multiplier=3.0,
        scanned_pdf_fraction=1.0,
        pages_per_scanned_pdf=2.0,
        releases_per_day=24,
        review_rate=0.50,
    )
    hw = capacity.HardwareAssumptions(
        node_vcpus=8,
        node_ram_gib=16.0,
        worker_memory_cap_gib=6.0,
        worker_threads=2,
        max_target_utilization=0.70,
    )
    out = capacity.model_scenario(timings, heavy, hw, capacity.ReviewCostAssumptions())
    # 15,000 peak docs/hr * 4.0s/doc = 60,000 worker-s/hr = 16.67 workers at 100% -> 24 workers at <=70%
    assert out["sizing"]["required_extract_workers"] == 24
    assert out["sizing"]["workers_per_node"] == 2
    assert out["sizing"]["required_nodes"] == 12
    assert out["sizing"]["peak_extract_utilization"] <= 0.70


def test_from_benchmark_extracts_timings_for_both_variants():
    fake_bench = {
        "workloads": {
            "clinical_rules": {
                "warm": {
                    "mean_wall_seconds": 0.024,
                    "items_per_iteration": 12,
                    "peak_tree_rss_bytes": 128 * 1024**2,
                    "rusage_upper_bound_bytes": 160 * 1024**2,
                }
            },
            "ocr_rules": {
                "warm": {
                    "mean_wall_seconds": 0.40,
                    "items_per_iteration": 1,
                    "peak_tree_rss_bytes": 140 * 1024**2,
                    "rusage_upper_bound_bytes": 200 * 1024**2,
                }
            },
            "reconcile_publish": {
                "warm": {
                    "mean_wall_seconds": 0.50,
                    "items_per_iteration": 2,
                    "peak_tree_rss_bytes": 150 * 1024**2,
                    "rusage_upper_bound_bytes": 180 * 1024**2,
                }
            },
        }
    }
    timings = capacity.MeasuredTimings.from_benchmark(fake_bench, "rules")
    assert timings.text_doc_seconds == pytest.approx(0.002)
    assert timings.ocr_page_seconds == pytest.approx(0.40)
    assert timings.publish_release_seconds == pytest.approx(0.25)
    assert timings.peak_worker_memory_gib == pytest.approx(200 / 1024, rel=1e-3)


def test_review_sensitivity_increases_monotonically_with_review_rate():
    timings = _sample_timings("rules")
    base = capacity.default_scenarios()[0]
    sweep = capacity.review_sensitivity(
        timings, base, capacity.HardwareAssumptions(), capacity.ReviewCostAssumptions()
    )
    costs = [row["annual_review_cost_usd"] for row in sweep]
    assert costs == sorted(costs)
    assert sweep[0]["review_rate"] == 0.0 and sweep[0]["annual_review_cost_usd"] == 0.0
    assert sweep[-1]["review_rate"] == 1.0 and sweep[-1]["annual_review_cost_usd"] > 0


def test_cli_generates_capacity_report_from_benchmark_file(tmp_path):
    bench_file = tmp_path / "bench.json"
    bench_file.write_text(
        json.dumps(
            {
                "workloads": {
                    "clinical_rules": {
                        "warm": {
                            "mean_wall_seconds": 0.024,
                            "items_per_iteration": 12,
                            "peak_tree_rss_bytes": 100 * 1024**2,
                            "rusage_upper_bound_bytes": 120 * 1024**2,
                        }
                    },
                    "ocr_rules": {
                        "warm": {
                            "mean_wall_seconds": 0.40,
                            "items_per_iteration": 1,
                            "peak_tree_rss_bytes": 120 * 1024**2,
                            "rusage_upper_bound_bytes": 180 * 1024**2,
                        }
                    },
                    "reconcile_publish": {
                        "warm": {
                            "mean_wall_seconds": 0.50,
                            "items_per_iteration": 2,
                            "peak_tree_rss_bytes": 130 * 1024**2,
                            "rusage_upper_bound_bytes": 150 * 1024**2,
                        }
                    },
                }
            }
        )
    )
    out = tmp_path / "capacity.json"
    capacity.main(["--benchmark", str(bench_file), "--out", str(out)])
    saved = json.loads(out.read_bytes())
    assert "rules" in saved["variants"]
    assert len(saved["variants"]["rules"]["scenarios"]) >= 4
    assert len(saved["variants"]["rules"]["review_sensitivity"]) == 6


@pytest.mark.parametrize(
    "peak,hardware", [(20, {}), (1, {"worker_threads": 9}), (1, {"node_ram_gib": 4})]
)
def test_one_worker_must_fit_the_node(peak, hardware):
    timings = _sample_timings().model_copy(update={"peak_worker_memory_gib": peak})
    with pytest.raises(ValueError, match="infeasible"):
        capacity.model_scenario(
            timings,
            capacity.default_scenarios()[0],
            capacity.HardwareAssumptions(**hardware),
            capacity.ReviewCostAssumptions(),
        )


def test_composite_peak_informs_memory_for_new_and_recorded_names():
    from pathlib import Path

    report = json.loads(
        (
            Path(__file__).resolve().parents[1] / "examples/benchmark-v1.json"
        ).read_bytes()
    )
    for key in ["end_to_end_rules", "composite_rules"]:
        workloads = report["workloads"]
        workloads[key] = workloads.pop("end_to_end_rules")
        workloads[key]["warm"]["peak_tree_rss_bytes"] = 3 * 1024**3
        assert (
            capacity.MeasuredTimings.from_benchmark(
                report, "rules"
            ).peak_worker_memory_gib
            == 3
        )

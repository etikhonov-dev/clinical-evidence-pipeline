"""Peak-arrival capacity, utilization, hardware sizing and human review cost model."""

import argparse
import json
import math
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Assumption(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class MeasuredTimings(Assumption):
    variant: Literal["rules", "hybrid"]
    text_doc_seconds: float = Field(gt=0)
    ocr_page_seconds: float = Field(gt=0)
    publish_release_seconds: float = Field(gt=0)
    peak_worker_memory_gib: float = Field(gt=0)

    @classmethod
    def from_benchmark(
        cls, report: dict, variant: Literal["rules", "hybrid"]
    ) -> "MeasuredTimings":
        workloads = report["workloads"]
        clin = workloads[f"clinical_{variant}"]["warm"]
        ocr = workloads[f"ocr_{variant}"]["warm"]
        pub = workloads["reconcile_publish"]["warm"]
        relevant = [clin, ocr, pub]
        # benchmark-v1 used the legacy end_to_end name for this composite.
        for key in (f"composite_{variant}", f"end_to_end_{variant}"):
            if key in workloads:
                relevant.append(workloads[key]["warm"])
        peak_bytes = max(
            max(w["peak_tree_rss_bytes"], w["rusage_upper_bound_bytes"])
            for w in relevant
        )
        return cls(
            variant=variant,
            text_doc_seconds=clin["mean_wall_seconds"] / clin["items_per_iteration"],
            ocr_page_seconds=ocr["mean_wall_seconds"] / ocr["items_per_iteration"],
            publish_release_seconds=pub["mean_wall_seconds"]
            / pub["items_per_iteration"],
            peak_worker_memory_gib=peak_bytes / (1024**3),
        )


class WorkloadScenario(Assumption):
    name: str
    documents_per_day: int = Field(gt=0)
    operating_days_per_year: int = Field(default=260, gt=0)
    daily_operating_hours: float = Field(default=10.0, gt=0, le=24.0)
    peak_burst_multiplier: float = Field(default=3.0, ge=1.0)
    scanned_pdf_fraction: float = Field(ge=0.0, le=1.0)
    pages_per_scanned_pdf: float = Field(default=2.0, gt=0)
    releases_per_day: int = Field(default=4, gt=0)
    review_rate: float = Field(ge=0.0, le=1.0)


class HardwareAssumptions(Assumption):
    node_profile: str = "8 vCPU / 16 GiB RAM local workstation or single CPU VM"
    node_vcpus: int = Field(default=8, gt=0)
    node_ram_gib: float = Field(default=16.0, gt=0)
    worker_memory_cap_gib: float = Field(default=6.0, gt=0)
    worker_threads: int = Field(default=2, gt=0)
    max_target_utilization: float = Field(default=0.70, gt=0.0, lt=1.0)
    on_prem_node_usd_per_year: float = Field(default=1200.0, ge=0.0)
    cloud_vm_usd_per_hour: float = Field(default=0.38, ge=0.0)


class ReviewCostAssumptions(Assumption):
    minutes_per_flagged_review: float = Field(default=4.0, gt=0.0)
    minutes_per_full_manual_abstraction: float = Field(default=12.0, gt=0.0)
    reviewer_hourly_usd: float = Field(default=65.0, ge=0.0)
    fte_hours_per_year: float = Field(default=1920.0, gt=0.0)


def default_scenarios() -> tuple[WorkloadScenario, ...]:
    """Explicit planning scenarios spanning observed synthetic and held-out regimes."""
    return (
        WorkloadScenario(
            name="single_center_in_template",
            documents_per_day=250,
            operating_days_per_year=260,
            daily_operating_hours=10.0,
            peak_burst_multiplier=3.0,
            scanned_pdf_fraction=0.25,
            pages_per_scanned_pdf=2.0,
            releases_per_day=4,
            review_rate=round(2 / 12, 4),
        ),
        WorkloadScenario(
            name="single_center_current_real_pathology",
            documents_per_day=250,
            operating_days_per_year=260,
            daily_operating_hours=10.0,
            peak_burst_multiplier=3.0,
            scanned_pdf_fraction=1.0,
            pages_per_scanned_pdf=2.0,
            releases_per_day=4,
            review_rate=1.0,
        ),
        WorkloadScenario(
            name="regional_network_10x",
            documents_per_day=2500,
            operating_days_per_year=260,
            daily_operating_hours=10.0,
            peak_burst_multiplier=3.0,
            scanned_pdf_fraction=0.25,
            pages_per_scanned_pdf=2.0,
            releases_per_day=10,
            review_rate=0.25,
        ),
        WorkloadScenario(
            name="backlog_replay_stress",
            documents_per_day=10000,
            operating_days_per_year=260,
            daily_operating_hours=10.0,
            peak_burst_multiplier=3.0,
            scanned_pdf_fraction=1.0,
            pages_per_scanned_pdf=2.0,
            releases_per_day=24,
            review_rate=0.25,
        ),
    )


def model_scenario(
    timings: MeasuredTimings,
    scenario: WorkloadScenario,
    hardware: HardwareAssumptions,
    review: ReviewCostAssumptions,
) -> dict:
    avg_docs_per_hour = scenario.documents_per_day / scenario.daily_operating_hours
    peak_docs_per_hour = avg_docs_per_hour * scenario.peak_burst_multiplier
    annual_docs = scenario.documents_per_day * scenario.operating_days_per_year

    expected_sec = (
        1.0 - scenario.scanned_pdf_fraction
    ) * timings.text_doc_seconds + scenario.scanned_pdf_fraction * (
        scenario.pages_per_scanned_pdf * timings.ocr_page_seconds
    )
    worker_docs_per_hour = 3600.0 / expected_sec

    effective_mem_gib = max(
        hardware.worker_memory_cap_gib, timings.peak_worker_memory_gib
    )
    by_ram = int(hardware.node_ram_gib // effective_mem_gib)
    by_measured_ram = int(hardware.node_ram_gib // timings.peak_worker_memory_gib)
    by_cpu = hardware.node_vcpus // hardware.worker_threads
    workers_per_node = min(by_ram, by_cpu)
    if not workers_per_node:
        raise ValueError("infeasible node: one worker exceeds RAM or CPU budget")

    required_workers = max(
        1,
        math.ceil(
            peak_docs_per_hour
            / (worker_docs_per_hour * hardware.max_target_utilization)
        ),
    )
    required_nodes = math.ceil(required_workers / workers_per_node)
    peak_extract_util = peak_docs_per_hour / (required_workers * worker_docs_per_hour)
    single_node_peak_util = peak_docs_per_hour / (
        workers_per_node * worker_docs_per_hour
    )

    # Single DuckDB writer architecture constraint: releases serialize on one writer.
    peak_releases_per_hour = max(
        1.0,
        (scenario.releases_per_day / scenario.daily_operating_hours)
        * scenario.peak_burst_multiplier,
    )
    writer_daily_seconds = scenario.releases_per_day * timings.publish_release_seconds
    writer_peak_util = (
        peak_releases_per_hour * timings.publish_release_seconds
    ) / 3600.0

    annual_on_prem_usd = required_nodes * hardware.on_prem_node_usd_per_year
    annual_cloud_always_on_usd = (
        required_nodes * hardware.cloud_vm_usd_per_hour * 24.0 * 365.0
    )
    annual_cloud_batch_usd = (
        required_nodes
        * hardware.cloud_vm_usd_per_hour
        * scenario.daily_operating_hours
        * scenario.operating_days_per_year
    )

    annual_reviewed_docs = round(annual_docs * scenario.review_rate)
    annual_review_hours = annual_reviewed_docs * (
        review.minutes_per_flagged_review / 60.0
    )
    required_reviewer_ftes = annual_review_hours / review.fte_hours_per_year
    annual_review_cost_usd = annual_review_hours * review.reviewer_hourly_usd
    baseline_manual_cost_usd = (
        annual_docs
        * (review.minutes_per_full_manual_abstraction / 60.0)
        * review.reviewer_hourly_usd
    )
    total_on_prem_usd = annual_on_prem_usd + annual_review_cost_usd
    total_cloud_batch_usd = annual_cloud_batch_usd + annual_review_cost_usd

    return {
        "scenario": scenario.model_dump(),
        "arrivals": {
            "average_docs_per_hour": round(avg_docs_per_hour, 2),
            "peak_docs_per_hour": round(peak_docs_per_hour, 2),
            "annual_documents": annual_docs,
        },
        "service": {
            "expected_extract_seconds_per_doc": round(expected_sec, 6),
            "single_worker_docs_per_hour": round(worker_docs_per_hour, 2),
            "publish_release_seconds": round(timings.publish_release_seconds, 6),
        },
        "sizing": {
            "max_workers_per_node_by_cap_ram": by_ram,
            "max_workers_per_node_by_measured_rss": by_measured_ram,
            "max_workers_per_node_by_cpu": by_cpu,
            "workers_per_node": workers_per_node,
            "required_extract_workers": required_workers,
            "required_nodes": required_nodes,
            "peak_extract_utilization": round(peak_extract_util, 4),
            "single_node_peak_utilization": round(single_node_peak_util, 4),
            "duckdb_writer_daily_seconds": round(writer_daily_seconds, 3),
            "duckdb_writer_peak_utilization": round(writer_peak_util, 6),
            "duckdb_writer_within_target": (
                writer_peak_util <= hardware.max_target_utilization
            ),
        },
        "costs": {
            "annual_on_prem_hardware_usd": round(annual_on_prem_usd, 2),
            "annual_cloud_batch_usd": round(annual_cloud_batch_usd, 2),
            "annual_cloud_always_on_usd": round(annual_cloud_always_on_usd, 2),
            "annual_reviewed_docs": annual_reviewed_docs,
            "annual_review_hours": round(annual_review_hours, 2),
            "required_reviewer_ftes": round(required_reviewer_ftes, 3),
            "annual_review_cost_usd": round(annual_review_cost_usd, 2),
            "baseline_full_manual_cost_usd": round(baseline_manual_cost_usd, 2),
            "total_annual_on_prem_plus_review_usd": round(total_on_prem_usd, 2),
            "total_annual_cloud_batch_plus_review_usd": round(total_cloud_batch_usd, 2),
            "review_share_of_total_on_prem": round(
                annual_review_cost_usd / total_on_prem_usd
                if total_on_prem_usd > 0
                else 0.0,
                4,
            ),
            "hardware_usd_per_doc_on_prem": round(annual_on_prem_usd / annual_docs, 5),
            "review_usd_per_doc": round(annual_review_cost_usd / annual_docs, 4),
            "total_usd_per_doc_on_prem": round(total_on_prem_usd / annual_docs, 4),
        },
    }


def review_sensitivity(
    timings: MeasuredTimings,
    base_scenario: WorkloadScenario,
    hardware: HardwareAssumptions,
    review: ReviewCostAssumptions,
    rates: tuple[float, ...] = (0.0, 0.10, 0.1667, 0.30, 0.50, 1.0),
) -> list[dict]:
    rows = []
    for rate in rates:
        s = base_scenario.model_copy(update={"review_rate": rate})
        modeled = model_scenario(timings, s, hardware, review)
        rows.append(
            {
                "review_rate": rate,
                "annual_reviewed_docs": modeled["costs"]["annual_reviewed_docs"],
                "annual_review_hours": modeled["costs"]["annual_review_hours"],
                "required_reviewer_ftes": modeled["costs"]["required_reviewer_ftes"],
                "annual_review_cost_usd": modeled["costs"]["annual_review_cost_usd"],
                "review_share_of_total_on_prem": modeled["costs"][
                    "review_share_of_total_on_prem"
                ],
                "total_usd_per_doc_on_prem": modeled["costs"][
                    "total_usd_per_doc_on_prem"
                ],
            }
        )
    return rows


def build_report(
    benchmark_report: dict,
    *,
    hardware: HardwareAssumptions | None = None,
    review: ReviewCostAssumptions | None = None,
    scenarios: tuple[WorkloadScenario, ...] | None = None,
) -> dict:
    hw = hardware or HardwareAssumptions()
    rev = review or ReviewCostAssumptions()
    chosen = scenarios or default_scenarios()
    variants = {}
    for name in ("rules", "hybrid"):
        if (
            f"clinical_{name}" in benchmark_report["workloads"]
            and f"ocr_{name}" in benchmark_report["workloads"]
            and "reconcile_publish" in benchmark_report["workloads"]
        ):
            timings = MeasuredTimings.from_benchmark(benchmark_report, name)
            variant_hw = hw.model_copy(
                update={"worker_threads": 1 if name == "rules" else hw.worker_threads}
            )
            variants[name] = {
                "timings": timings.model_dump(),
                "worker_threads": variant_hw.worker_threads,
                "scenarios": [
                    model_scenario(timings, sc, variant_hw, rev) for sc in chosen
                ],
                "review_sensitivity": review_sensitivity(
                    timings, chosen[0], variant_hw, rev
                ),
            }
    if not variants:
        raise ValueError(
            "benchmark report missing clinical_*, ocr_*, or reconcile_publish workloads"
        )
    return {
        "scope": "capacity_and_review_cost_model",
        "disclaimer": (
            "Illustrative planning model parameterized by local synthetic benchmark "
            "measurements and explicit cost assumptions; not a vendor quote or "
            "hospital SLA."
        ),
        "assumptions": {
            "hardware": hw.model_dump(),
            "review_cost": rev.model_dump(),
        },
        "variants": variants,
    }


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--benchmark", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    bench = json.loads(args.benchmark.read_bytes())
    report = build_report(bench)
    payload = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with args.out.open("x") as f:
            f.write(payload)
    else:
        print(payload, end="")


if __name__ == "__main__":
    main()

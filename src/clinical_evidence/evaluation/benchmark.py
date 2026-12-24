"""Cold and warm runtime, CPU, throughput and process-tree memory benchmarks."""

import argparse
import ctypes
import json
import os
import platform
import resource
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import date
from importlib import util
from pathlib import Path
from tempfile import TemporaryDirectory

from . import evaluation as ev

MEMORY_TARGET_BYTES = 6 * 1024**3
_PROC_PIDTASKINFO = 4
_PROC_PPID_ONLY = 6


class _ProcTaskInfo(ctypes.Structure):
    _fields_ = [
        ("pti_virtual_size", ctypes.c_uint64),
        ("pti_resident_size", ctypes.c_uint64),
        ("pti_total_user", ctypes.c_uint64),
        ("pti_total_system", ctypes.c_uint64),
        ("pti_threads_user", ctypes.c_uint64),
        ("pti_threads_system", ctypes.c_uint64),
        ("pti_policy", ctypes.c_int32),
        ("pti_faults", ctypes.c_int32),
        ("pti_pageins", ctypes.c_int32),
        ("pti_cow_faults", ctypes.c_int32),
        ("pti_messages_sent", ctypes.c_int32),
        ("pti_messages_received", ctypes.c_int32),
        ("pti_syscalls_mach", ctypes.c_int32),
        ("pti_syscalls_unix", ctypes.c_int32),
        ("pti_csw", ctypes.c_int32),
        ("pti_threadnum", ctypes.c_int32),
        ("pti_numrunning", ctypes.c_int32),
        ("pti_priority", ctypes.c_int32),
    ]


_LIBPROC = ctypes.CDLL("/usr/lib/libproc.dylib") if sys.platform == "darwin" else None


def maxrss_to_bytes(ru_maxrss: int, platform_name: str | None = None) -> int:
    """Normalize resource.getrusage().ru_maxrss to bytes across macOS and Linux."""
    plat = sys.platform if platform_name is None else platform_name
    return int(ru_maxrss) if plat == "darwin" else int(ru_maxrss) * 1024


def _darwin_children(pid: int) -> list[int]:
    buf = (ctypes.c_int32 * 256)()
    nbytes = _LIBPROC.proc_listpids(_PROC_PPID_ONLY, pid, buf, ctypes.sizeof(buf))
    if nbytes <= 0:
        return []
    return [buf[i] for i in range(nbytes // 4) if buf[i] > 0]


def _darwin_rss(pid: int) -> int | None:
    info = _ProcTaskInfo()
    ret = _LIBPROC.proc_pidinfo(
        pid, _PROC_PIDTASKINFO, 0, ctypes.byref(info), ctypes.sizeof(info)
    )
    return int(info.pti_resident_size) if ret == ctypes.sizeof(info) else None


def _linux_children(pid: int) -> list[int]:
    children = []
    task_dir = Path(f"/proc/{pid}/task")
    if not task_dir.exists():
        return []
    for entry in task_dir.iterdir():
        try:
            text = (entry / "children").read_text().strip()
        except OSError:
            continue
        for token in text.split():
            if token.isdigit():
                children.append(int(token))
    return children


def _linux_rss(pid: int) -> int | None:
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                parts = line.split()
                return int(parts[1]) * 1024
    except OSError:
        return None
    return None


def sample_process_tree(root_pid: int) -> tuple[int, int]:
    """Return (summed RSS in bytes, live process count) for root_pid and descendants."""
    if sys.platform == "darwin" and _LIBPROC is not None:
        get_children, get_rss = _darwin_children, _darwin_rss
    elif sys.platform.startswith("linux"):
        get_children, get_rss = _linux_children, _linux_rss
    else:
        return 0, 0
    seen: set[int] = set()
    queue = deque([root_pid])
    total_rss = 0
    live = 0
    while queue:
        pid = queue.popleft()
        if pid in seen:
            continue
        seen.add(pid)
        rss = get_rss(pid)
        if rss is None:
            continue
        total_rss += rss
        live += 1
        for child in get_children(pid):
            if child not in seen:
                queue.append(child)
    return total_rss, live


class ProcessTreeSampler:
    """Poll live process-tree RSS in a background thread until stopped."""

    def __init__(self, root_pid: int, *, interval_seconds: float = 0.01):
        self.root_pid = root_pid
        self.interval_seconds = interval_seconds
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self.samples = 0
        self.peak_tree_rss_bytes = 0
        self.max_live_processes = 0

    def _poll(self) -> None:
        rss, live = sample_process_tree(self.root_pid)
        if live > 0:
            self.samples += 1
            self.peak_tree_rss_bytes = max(self.peak_tree_rss_bytes, rss)
            self.max_live_processes = max(self.max_live_processes, live)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._poll()
            self._stop.wait(self.interval_seconds)

    def start(self) -> None:
        self._poll()
        self._thread.start()

    def stop(self) -> dict:
        self._stop.set()
        self._thread.join(timeout=2.0)
        self._poll()
        return {
            "samples": self.samples,
            "peak_tree_rss_bytes": self.peak_tree_rss_bytes,
            "max_live_processes": self.max_live_processes,
        }


def percentile(values: list[float], p: float) -> float:
    if not values:
        raise ValueError("empty series")
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (p / 100.0) * (len(ordered) - 1)
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    weight = rank - low
    return ordered[low] + weight * (ordered[high] - ordered[low])


def summarize_phase(
    *,
    mode: str,
    iterations: int,
    items_per_iteration: int,
    item_unit: str,
    iteration_wall_seconds: list[float],
    total_wall_seconds: float,
    cpu_user_seconds: float,
    cpu_system_seconds: float,
    peak_tree_rss_bytes: int,
    rusage_self_maxrss_bytes: int,
    rusage_children_maxrss_bytes: int,
    max_live_processes: int,
    samples: int,
    memory_target_bytes: int = MEMORY_TARGET_BYTES,
) -> dict:
    items_total = iterations * items_per_iteration
    cpu_total = cpu_user_seconds + cpu_system_seconds
    upper_bound = rusage_self_maxrss_bytes + rusage_children_maxrss_bytes
    effective_peak = max(peak_tree_rss_bytes, upper_bound)
    mib = 1024**2
    gib = 1024**3
    return {
        "mode": mode,
        "iterations": iterations,
        "items_per_iteration": items_per_iteration,
        "items_total": items_total,
        "item_unit": item_unit,
        "wall_seconds": round(total_wall_seconds, 6),
        "mean_wall_seconds": round(
            sum(iteration_wall_seconds) / len(iteration_wall_seconds), 6
        ),
        "p50_wall_seconds": round(percentile(iteration_wall_seconds, 50), 6),
        "p95_wall_seconds": round(percentile(iteration_wall_seconds, 95), 6),
        "cpu_user_seconds": round(cpu_user_seconds, 6),
        "cpu_system_seconds": round(cpu_system_seconds, 6),
        "cpu_total_seconds": round(cpu_total, 6),
        "cpu_utilization_cores": round(
            cpu_total / total_wall_seconds if total_wall_seconds > 0 else 0.0, 4
        ),
        "throughput_per_minute": round(
            (items_total / total_wall_seconds) * 60.0
            if total_wall_seconds > 0
            else 0.0,
            2,
        ),
        "peak_tree_rss_bytes": peak_tree_rss_bytes,
        "peak_tree_rss_mib": round(peak_tree_rss_bytes / mib, 2),
        "rusage_self_maxrss_bytes": rusage_self_maxrss_bytes,
        "rusage_self_maxrss_mib": round(rusage_self_maxrss_bytes / mib, 2),
        "rusage_children_maxrss_bytes": rusage_children_maxrss_bytes,
        "rusage_children_maxrss_mib": round(rusage_children_maxrss_bytes / mib, 2),
        "rusage_upper_bound_bytes": upper_bound,
        "rusage_upper_bound_mib": round(upper_bound / mib, 2),
        "max_live_processes": max_live_processes,
        "memory_samples": samples,
        "memory_target_bytes": memory_target_bytes,
        "headroom_bytes": memory_target_bytes - effective_peak,
        "headroom_gib": round((memory_target_bytes - effective_peak) / gib, 3),
        "within_memory_target": effective_peak <= memory_target_bytes,
    }


def _workload_meta(name: str) -> tuple[int, str, bool, bool]:
    """Return (items_per_iteration, item_unit, needs_ner, needs_ocr)."""
    table = {
        "clinical_rules": (12, "documents", False, False),
        "clinical_hybrid": (12, "documents", True, False),
        "ocr_rules": (1, "pages", False, True),
        "ocr_hybrid": (1, "pages", True, True),
        "reconcile_publish": (2, "releases", False, False),
        "composite_rules": (1, "composite_batches", False, True),
        "composite_hybrid": (1, "composite_batches", True, True),
    }
    if name not in table:
        raise ValueError(f"unknown workload: {name}")
    return table[name]


def _make_runner(name: str, *, ner: Path | None, pdf_path: Path | None):
    """Build a callable executing one iteration of the requested synthetic workload."""
    _, _, needs_ner, needs_ocr = _workload_meta(name)
    model = None
    if needs_ner:
        if ner is None:
            raise ValueError(f"{name} requires --ner")
        from ..extraction.inference import LocalClinicalNER

        config = ev.contract(ev.ROOT)
        model = LocalClinicalNER.load(
            ner,
            threads=config["ner"]["threads"],
            batch_size=config["ner"]["batch_size"],
        )

    clinical_inputs = None
    if name in {
        "clinical_rules",
        "clinical_hybrid",
        "composite_rules",
        "composite_hybrid",
    }:
        clinical_inputs = json.loads(
            (ev.ROOT / "fixtures/challenges/v1/inputs.json").read_bytes()
        )

    pdf_bytes = None
    if needs_ocr:
        if pdf_path is None:
            raise ValueError(f"{name} requires synthetic PDF path")
        pdf_bytes = pdf_path.read_bytes()

    journey_rows = None
    if name in {"reconcile_publish", "composite_rules", "composite_hybrid"}:
        from ..demos import publication_demo as pub_demo
        from ..demos import reconciliation_demo as rec_demo

        journey = json.loads(pub_demo.frozen()["inputs.json"])["journey"]
        journey_rows = rec_demo.load_inputs().select(journey)

    def run_clinical() -> None:
        from .evaluation_adapter import predict

        for row in clinical_inputs:
            result = predict(
                row["kind"], row["text"], row.get("structured"), model=model
            )
            if result is None:
                raise RuntimeError("missing clinical result")

    def run_ocr() -> None:
        from ..extraction.clinical import OCRBox
        from ..modalities.alignment import extract_page
        from ..modalities.ocr import read_page

        box = OCRBox(page=1, left=0, top=0, right=1000, bottom=1000)
        page = read_page(pdf_bytes, box, dpi=300, psm=6)
        result = extract_page(
            page,
            document_id="bench-scan",
            revision=1,
            origin="synthetic",
            kind="ocr",
            model=model,
        )

        if result is None:
            raise RuntimeError("missing OCR result")

    def run_reconcile_publish() -> None:
        from ..publication.publication import current, publish

        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "pub"
            root.mkdir(mode=0o700)
            for version, day in (("R1", 17), ("R2", 18)):
                publish(root, version, journey_rows, date(2025, 1, day))
            if current(root).name != "R2":
                raise RuntimeError("unexpected release head")

    def run_imaging_once() -> None:
        from ..demos.imaging_fixture import render, reopen
        from ..modalities.imaging import measure

        recipe = json.loads((ev.ROOT / "fixtures/imaging/v1/inputs.json").read_bytes())
        files = render(recipe, "baseline")
        if measure(*reopen(files), source="synthetic", revision=1) is None:
            raise RuntimeError("missing imaging result")

    if name in {"clinical_rules", "clinical_hybrid"}:
        return run_clinical
    if name in {"ocr_rules", "ocr_hybrid"}:
        return run_ocr
    if name == "reconcile_publish":
        return run_reconcile_publish

    def run_composite() -> None:
        # Independent fixtures run in sequence. Publication uses journey_rows.
        run_ocr()
        run_clinical()
        run_imaging_once()
        run_reconcile_publish()

    return run_composite


def _cpu_times() -> tuple[float, float]:
    self_ru = resource.getrusage(resource.RUSAGE_SELF)
    child_ru = resource.getrusage(resource.RUSAGE_CHILDREN)
    return (
        self_ru.ru_utime + child_ru.ru_utime,
        self_ru.ru_stime + child_ru.ru_stime,
    )


def _worker_main(args) -> None:
    if args.mode == "cold":
        t0 = time.perf_counter()
        u0, s0 = _cpu_times()
        fn = _make_runner(args.worker, ner=args.ner, pdf_path=args.pdf_path)
        fn()
        u1, s1 = _cpu_times()
        elapsed = time.perf_counter() - t0
        iter_times = [elapsed]
        total_wall = elapsed
        cpu_user, cpu_sys = u1 - u0, s1 - s0
    else:
        fn = _make_runner(args.worker, ner=args.ner, pdf_path=args.pdf_path)
        fn()  # unmeasured warmup
        iter_times = []
        u0, s0 = _cpu_times()
        t_start = time.perf_counter()
        for _ in range(args.iterations):
            t_iter = time.perf_counter()
            fn()
            iter_times.append(time.perf_counter() - t_iter)
        total_wall = time.perf_counter() - t_start
        u1, s1 = _cpu_times()
        cpu_user, cpu_sys = u1 - u0, s1 - s0

    self_ru = resource.getrusage(resource.RUSAGE_SELF)
    child_ru = resource.getrusage(resource.RUSAGE_CHILDREN)
    payload = {
        "iteration_wall_seconds": iter_times,
        "total_wall_seconds": total_wall,
        "cpu_user_seconds": max(0.0, cpu_user),
        "cpu_system_seconds": max(0.0, cpu_sys),
        "rusage_self_maxrss_bytes": maxrss_to_bytes(self_ru.ru_maxrss),
        "rusage_children_maxrss_bytes": maxrss_to_bytes(child_ru.ru_maxrss),
    }
    Path(args.result_file).write_text(json.dumps(payload))


def _run_phase(
    workload: str,
    mode: str,
    *,
    iterations: int,
    ner: Path | None,
    pdf_path: Path | None,
) -> dict:
    items_per_iteration, item_unit, _, _ = _workload_meta(workload)
    with TemporaryDirectory() as tmp:
        result_file = Path(tmp) / "result.json"
        cmd = [
            sys.executable,
            "-m",
            "clinical_evidence.evaluation.benchmark",
            "--worker",
            workload,
            "--mode",
            mode,
            "--iterations",
            str(iterations),
            "--result-file",
            str(result_file),
        ]
        if ner is not None:
            cmd.extend(["--ner", str(ner)])
        if pdf_path is not None:
            cmd.extend(["--pdf-path", str(pdf_path)])
        env = dict(os.environ)
        env.setdefault("HF_HUB_OFFLINE", "1")
        env.setdefault("TOKENIZERS_PARALLELISM", "false")
        t_launch = time.perf_counter()
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env
        )
        sampler = ProcessTreeSampler(proc.pid, interval_seconds=0.01)
        sampler.start()
        try:
            _, stderr = proc.communicate(timeout=300)
        finally:
            tree = sampler.stop()
        launch_wall = time.perf_counter() - t_launch
        if proc.returncode != 0:
            raise RuntimeError(
                f"benchmark worker failed ({workload}/{mode}, rc={proc.returncode}): "
                f"{stderr.decode(errors='replace')[-400:]}"
            )
        worker = json.loads(result_file.read_bytes())

    # Cold total wall time includes Python interpreter startup + module imports.
    total_wall = launch_wall if mode == "cold" else worker["total_wall_seconds"]
    iter_times = [launch_wall] if mode == "cold" else worker["iteration_wall_seconds"]
    return summarize_phase(
        mode=mode,
        iterations=1 if mode == "cold" else iterations,
        items_per_iteration=items_per_iteration,
        item_unit=item_unit,
        iteration_wall_seconds=iter_times,
        total_wall_seconds=total_wall,
        cpu_user_seconds=worker["cpu_user_seconds"],
        cpu_system_seconds=worker["cpu_system_seconds"],
        peak_tree_rss_bytes=tree["peak_tree_rss_bytes"],
        rusage_self_maxrss_bytes=worker["rusage_self_maxrss_bytes"],
        rusage_children_maxrss_bytes=worker["rusage_children_maxrss_bytes"],
        max_live_processes=tree["max_live_processes"],
        samples=tree["samples"],
    )


def default_workloads(*, ner: Path | None) -> tuple[str, ...]:
    has_ocr = bool(shutil.which("pdftoppm") and shutil.which("tesseract"))
    chosen = ["clinical_rules", "reconcile_publish"]
    if ner is not None:
        chosen.append("clinical_hybrid")
    if has_ocr:
        imaging = all(util.find_spec(pkg) for pkg in ("pydicom", "numpy"))
        for variant in ("rules", "hybrid") if ner is not None else ("rules",):
            chosen.append(f"ocr_{variant}")
            if imaging:
                chosen.append(f"composite_{variant}")
    return tuple(chosen)


def _host_info() -> dict:
    mem_bytes = None
    if sys.platform == "darwin":
        try:
            out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], timeout=5)
            mem_bytes = int(out.decode().strip())
        except (OSError, ValueError, subprocess.SubprocessError):
            mem_bytes = None
    elif hasattr(os, "sysconf"):
        try:
            mem_bytes = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        except (OSError, ValueError):
            mem_bytes = None
    return {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "cpu_cores": os.cpu_count(),
        "ram_gib": round(mem_bytes / (1024**3), 2) if mem_bytes else None,
    }


def run_benchmarks(
    *,
    workloads: tuple[str, ...] | None = None,
    ner: Path | None = None,
    warm_iterations: int = 5,
) -> dict:
    selected = tuple(workloads) if workloads is not None else default_workloads(ner=ner)
    needs_ocr = any(_workload_meta(w)[3] for w in selected)
    results = {}
    with TemporaryDirectory() as tmp:
        pdf_path = None
        if needs_ocr:
            from ..demos.ocr_demo import synthetic_pdf

            pdf_path = Path(tmp) / "synthetic-scan.pdf"
            pdf_path.write_bytes(synthetic_pdf())
        for name in selected:
            cold = _run_phase(name, "cold", iterations=1, ner=ner, pdf_path=pdf_path)
            warm = _run_phase(
                name,
                "warm",
                iterations=warm_iterations,
                ner=ner,
                pdf_path=pdf_path,
            )
            results[name] = {
                "cold": cold,
                "warm": warm,
                "cold_to_warm_speedup": round(
                    cold["mean_wall_seconds"] / warm["mean_wall_seconds"]
                    if warm["mean_wall_seconds"] > 0
                    else 0.0,
                    2,
                ),
            }
    all_within = all(
        w["cold"]["within_memory_target"] and w["warm"]["within_memory_target"]
        for w in results.values()
    )
    return {
        "scope": "synthetic_benchmarks",
        "host": _host_info(),
        "memory_target_bytes": MEMORY_TARGET_BYTES,
        "memory_target_gib": round(MEMORY_TARGET_BYTES / (1024**3), 2),
        "all_within_memory_target": all_within,
        "workloads": results,
    }


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", help=argparse.SUPPRESS)
    parser.add_argument("--mode", choices=("cold", "warm"), help=argparse.SUPPRESS)
    parser.add_argument("--iterations", type=int, default=5, help=argparse.SUPPRESS)
    parser.add_argument("--result-file", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--pdf-path", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--ner", type=Path)
    parser.add_argument("--workloads", nargs="+")
    parser.add_argument("--warm-iterations", type=int, default=5)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    if args.worker:
        _worker_main(args)
        return
    report = run_benchmarks(
        workloads=tuple(args.workloads) if args.workloads else None,
        ner=args.ner,
        warm_iterations=args.warm_iterations,
    )
    payload = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with args.out.open("x") as f:
            f.write(payload)
    else:
        print(payload, end="")
    if not report["all_within_memory_target"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

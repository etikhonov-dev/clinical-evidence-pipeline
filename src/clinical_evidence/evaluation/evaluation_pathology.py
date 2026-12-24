"""Private, explicitly gated evaluation of manually selected pathology regions."""

import json
import os
import platform
import re
import shutil
import subprocess
from importlib.metadata import version
from pathlib import Path
from tempfile import mkdtemp

from ..extraction.clinical import OCRBox
from ..modalities.alignment import extract_page
from ..modalities.ocr import read_page
from . import annotation as ann
from . import evaluation as ev
from .evaluation_adapter import collapse, pathology_rows


def extract(pdf, boxes, model):
    """No labels, report status, identifiers or reference counts cross this interface."""
    if model is None:
        raise ValueError("paired model required")
    models = {"rules": None, "hybrid": model}
    results = {name: {"facts": [], "reviews": [], "failed_pages": 0} for name in models}
    traces = []
    for box in boxes:
        trace = {"page": box.page}
        traces.append(trace)
        try:
            page = read_page(pdf, box, dpi=300, psm=6)
        except (RuntimeError, ValueError, OSError):
            trace["failure"] = "ocr"
            for result in results.values():
                result["failed_pages"] += 1
            continue
        trace["ocr"] = page.page.model_dump(mode="json", exclude={"pdf_sha256"})
        for name, engine in models.items():
            output = results[name]
            try:
                linked = extract_page(
                    page,
                    document_id="region",
                    revision=1,
                    origin="observed",
                    kind="pathology",
                    model=engine,
                )
                facts, reviews = pathology_rows(linked.extraction)
            except (RuntimeError, ValueError, OSError):
                trace[name] = {"failure": "extraction"}
                output["failed_pages"] += 1
                continue
            trace[name] = linked.extraction.model_dump(mode="json")
            output["facts"].extend(facts)
            output["reviews"].extend(reviews)
    for result in results.values():
        result["facts"], conflicts = collapse(result["facts"])
        result["reviews"].extend(conflicts)
    return results, traces


def environment(root):
    """Bind the effective offline tools as well as the package lock and source."""

    def tool(name, *args):
        path = Path(shutil.which(name) or "")
        proc = subprocess.run(
            [str(path), *args], capture_output=True, check=True, timeout=10
        )
        output = (proc.stdout + proc.stderr).decode()
        return {"sha256": ann.sha(path.read_bytes()), "version": output.splitlines()[0]}

    langs = subprocess.run(
        ["tesseract", "--list-langs"], capture_output=True, check=True, timeout=10
    )
    path = re.search(r'"([^"]+)"', langs.stdout.decode())
    if not path or "eng" not in langs.stdout.decode().splitlines():
        raise ValueError("missing English OCR data")
    files = [
        root / "uv.lock",
        root / "pyproject.toml",
        *sorted((root / "src/clinical_evidence").rglob("*.py")),
    ]
    return {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "packages": {
            name: version(name)
            for name in (
                "pydantic",
                "pydantic-core",
                "torch",
                "transformers",
                "safetensors",
                "tokenizers",
                "numpy",
            )
        },
        "files": {str(f.relative_to(root)): ann.sha(f.read_bytes()) for f in files},
        "poppler": tool("pdftoppm", "-v"),
        "tesseract": tool("tesseract", "--version"),
        "english": ann.sha((Path(path[1]) / "eng.traineddata").read_bytes()),
    }


def _reference(root, primary):
    ev.contract(root)
    sources = ann.sources(root)
    # Rebuild the worksheet protocol from public pins. DEV never opens an H PDF.
    split = {k: [pin, ann.PAGES[k]] for k, (_, pin) in sources.items()}
    pin = ann.sha((root / "docs/annotation.md").read_bytes() + ann.encode(split))
    folder = root / ".local/annotation-v1"
    digest = ann.verify(folder, pin)
    payload = json.loads((folder / "frozen.json").read_bytes())
    if payload.pop("sha256") != digest or ann.sha(ann.encode(payload)) != digest:
        raise ValueError("changed reference")
    keys = ("H1", "H2", "H3") if primary else ("DEV",)
    cases = {
        key: ann.Case.model_validate(payload["study"]["reports"][key]) for key in keys
    }
    inputs = {k: sources[k] for k in keys}
    ann.check_sources(inputs)
    manifest = {
        "contract": ev.PIN,
        "reference": digest,
        "protocol": pin,
        "environment": environment(root),
    }
    return manifest, cases, inputs


def _base(root):
    base = root / ".local/evaluation-v1"
    if (root / ".local").is_symlink() or base.is_symlink():
        raise ValueError("invalid private directory")
    base.mkdir(mode=0o700, exist_ok=True)
    if base.stat().st_mode & 0o077:
        raise ValueError("private output permissions")
    return base


def _save(path, data):
    with open(
        path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)
    ) as file:
        file.write(ann.encode(data))


def lock(root):
    manifest, _, _ = _reference(root, True)
    _save(_base(root) / "lock.json", manifest)


def _boxes(case):
    return [
        OCRBox(
            page=r.page, left=r.box[0], top=r.box[1], right=r.box[2], bottom=r.box[3]
        )
        for r in sorted(case.regions, key=lambda r: r.page)
    ]


def run(root, model, *, primary):
    if model is None:
        raise ValueError("paired model required")
    base = _base(root)
    manifest, cases, inputs = _reference(root, primary)
    if primary:
        if (base / "lock.json").read_bytes() != ann.encode(manifest):
            raise ValueError("changed run lock")
        folder = base / "primary"
        folder.mkdir(mode=0o700)
    else:
        folder = Path(mkdtemp(prefix="dev-", dir=base))
    _save(folder / "manifest.json", manifest)
    outputs = {"rules": {}, "hybrid": {}}
    for key, case in cases.items():
        boxes = _boxes(case)
        if not boxes:
            continue
        source, pin = inputs[key]
        pdf = source.read_bytes()
        if ann.sha(pdf) != pin:
            raise ValueError("changed PDF")
        predictions, trace = extract(pdf, boxes, model)
        _save(folder / f"{key}.trace.json", trace)
        for name, result in predictions.items():
            outputs[name][key] = result
    _save(folder / "predictions.json", outputs)
    references = {
        k: (case.status, [f.key() for f in case.facts]) for k, case in cases.items()
    }
    score = ev.pathology(references, outputs)
    _save(folder / "scores.json", score)
    errors = {
        name: {
            key: ev.discrepancies(references[key][1], output["facts"])
            for key, output in rows.items()
            if not score[name]["reports"][key]["exact"]
        }
        for name, rows in outputs.items()
    }
    _save(folder / "discrepancies.json", errors)
    return folder

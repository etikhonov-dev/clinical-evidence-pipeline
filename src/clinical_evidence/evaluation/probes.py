"""Offline checks for trusted, local research inputs. Return aggregates only."""

import io
import json
import math
import subprocess
import tempfile
import zipfile
from pathlib import Path


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def summarize(rows):
    ids = set()
    counts = {key: {"yes": 0, "no": 0, "blank": 0} for key in ("chemo", "recurrence")}
    cea = {"sentinel": 0, "blank": 0, "numeric_without_unit": 0}
    for case, value, chemo, recurrence in rows:
        require(
            isinstance(case, str) and case.strip() and case.strip() not in ids,
            "missing or duplicate case",
        )
        ids.add(case.strip())
        if value is None:
            cea["blank"] += 1
        elif value == -999:
            cea["sentinel"] += 1
        else:
            require(
                type(value) in (int, float) and math.isfinite(value) and value >= 0,
                "unexpected CEA",
            )
            cea["numeric_without_unit"] += 1
        for key, flag in [("chemo", chemo), ("recurrence", recurrence)]:
            require(flag in (0, 1, None), "unexpected flag")
            counts[key][{1: "yes", 0: "no", None: "blank"}[flag]] += 1
    return dict(unique_cases=len(ids), cea=cea, **counts)


def workbook(path):
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = book["TCIA_n=197"].values
        fields = next(rows)
        columns = [
            "Patient-ID",
            "carcinoembryonic_antigen",
            "chemo_before_liver_resection",
            "progression_or_recurrence",
        ]
        require(all(fields.count(k) == 1 for k in columns), "workbook schema drift")
        indices = [fields.index(k) for k in columns]
        result = summarize(tuple(row[i] for i in indices) for row in rows)
        require(result["unique_cases"] == 197, "unexpected cohort size")
        return result
    finally:
        book.close()


def dicoms(path):
    from pydicom import dcmread

    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if name.lower().endswith(".dcm"):
                yield dcmread(io.BytesIO(archive.read(name)))


def imaging(folder):
    import numpy as np

    (seg,) = dicoms(folder / "SEG.zip")
    (series,) = seg.ReferencedSeriesSequence
    require(
        seg.Modality == "SEG" and seg.SegmentationType == "BINARY",
        "unsupported segmentation",
    )
    ct = {}
    for d in dicoms(folder / "CT.zip"):
        require(
            d.Modality == "CT"
            and d.StudyInstanceUID == seg.StudyInstanceUID
            and d.FrameOfReferenceUID == seg.FrameOfReferenceUID
            and d.SeriesInstanceUID == series.SeriesInstanceUID
            and d.PatientID == seg.PatientID,
            "CT linkage mismatch",
        )
        require(
            d.SOPInstanceUID not in ct
            and d.pixel_array.shape == (seg.Rows, seg.Columns),
            "duplicate or misaligned CT",
        )
        ct[d.SOPInstanceUID] = d.ImagePositionPatient
    refs = {r.ReferencedSOPInstanceUID for r in series.ReferencedInstanceSequence}
    require(refs and refs <= ct.keys(), "unknown referenced CT slice")
    frames = seg.pixel_array
    require(
        len(frames) == len(seg.PerFrameFunctionalGroupsSequence) and frames.any(),
        "empty or incomplete SEG",
    )
    for frame in seg.PerFrameFunctionalGroupsSequence:
        (src,) = frame.DerivationImageSequence[0].SourceImageSequence
        uid = src.ReferencedSOPInstanceUID
        require(
            uid in refs
            and np.allclose(
                ct[uid],
                frame.PlanePositionSequence[0].ImagePositionPatient,
                rtol=0,
                atol=0.001,
            ),
            "SEG frame position mismatch",
        )
    return {
        "ct_slices": len(ct),
        "referenced_slices": len(refs),
        "seg_frames": len(frames),
        "tumor_labels": sum(
            s.SegmentLabel.startswith("Tumor_") for s in seg.SegmentSequence
        ),
    }


def pdf(path):
    with tempfile.TemporaryDirectory() as work:
        target = Path(work) / "page"
        rendered = subprocess.run(
            [
                "pdftoppm",
                "-scale-to",
                "2200",
                "-singlefile",
                "-png",
                str(path),
                str(target),
            ],
            capture_output=True,
            check=True,
        )
        ocr = subprocess.run(
            ["tesseract", str(target) + ".png", "stdout", "-l", "eng"],
            capture_output=True,
            check=True,
        )
        require(ocr.stdout.strip(), "no OCR output")
        return {
            "first_page_ocr_bytes": len(ocr.stdout),
            "render_diagnostics": len(rendered.stderr.splitlines()),
        }


def model(path):
    import torch
    from transformers import AutoModelForTokenClassification, AutoTokenizer

    torch.set_num_threads(2)
    tok = AutoTokenizer.from_pretrained(path, local_files_only=True)
    ner = AutoModelForTokenClassification.from_pretrained(
        path, local_files_only=True, use_safetensors=True
    ).eval()
    batch = tok(
        "The patient received oxaliplatin for colorectal cancer.", return_tensors="pt"
    )
    with torch.inference_mode():
        out = ner(**batch).logits
    require(
        torch.isfinite(out).all().item() and out.shape[:2] == batch.input_ids.shape,
        "invalid logits",
    )
    return {
        "device": out.device.type,
        "shape": list(out.shape),
        "predicted_labels": sorted(
            {ner.config.id2label[i] for i in out.argmax(-1)[0].tolist()}
        ),
    }


if __name__ == "__main__":
    import sys

    root = Path(sys.argv[1])
    for key, probe, path in [
        ("workbook", workbook, "clinical.xlsx"),
        ("imaging", imaging, "."),
        ("pdf", pdf, "dev.pdf"),
        ("ner", model, "ner"),
    ]:
        print(json.dumps({key: probe(root / path)}), flush=True)

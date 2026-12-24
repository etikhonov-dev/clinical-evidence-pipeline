"""Frozen synthetic checks and an opt-in, local-only CT/SEG aggregate."""

import argparse
import json
import math
from collections import Counter
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from ..modalities.imaging import ImagingReview, measure, require, restricted_parser
from ..privacy.imaging_privacy import sanitize, verify
from ..privacy.privacy import Blocked
from .imaging_fixture import encode, render, reopen

ROOT = Path(__file__).resolve().parents[3] / "fixtures/imaging/v1"
PIN = "dfda5304d55160a256b838ec88bdd283759116e12a58fe0b52b471c3e3183b45"
PRIVACY = {
    "private_nested_overlay_icon",
    "remap_and_shift",
    "no_ocr_hits",
    "mask_into_lesion",
    "restore_name_after_write",
}


def _summary(e):
    return {
        "lesions": [[m.segment, m.nonempty_planes, m.voxels, m.ml] for m in e.lesions],
        "union_voxels": e.union_voxels,
        "union_ml": e.union_ml,
        "overlap_voxels": e.overlap_voxels,
    }


def _predict(recipe, change):
    files = render(recipe, change)
    try:
        if change not in PRIVACY:
            return _summary(measure(*reopen(files), source="synthetic", revision=1))
        rows = (0, 11) if change == "mask_into_lesion" else tuple(recipe["mask_rows"])
        clean = sanitize(files, mask_rows=rows)
        ct, seg = reopen(clean)
        if change == "restore_name_after_write":
            seg.PatientName = recipe["name"]
            verify(files, (*clean[:-1], encode(seg)))
        result = {"privacy": "verified"}
        if change == "remap_and_shift":
            result["dates"] = [str(ct[0].StudyDate), str(seg.ContentDate)]
        return result
    except ImagingReview as exc:
        return {"review": str(exc)}
    except Blocked as exc:
        return {"blocked": str(exc)}


def matches(actual, expected):
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return expected.keys() == actual.keys() and all(
            matches(actual[k], v) for k, v in expected.items()
        )
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(
            matches(a, b) for a, b in zip(actual, expected, strict=True)
        )
    if isinstance(expected, float):
        return math.isclose(actual, expected, rel_tol=0, abs_tol=1e-12)
    return actual == expected


def evaluate(root=ROOT):
    manifest = (root / "SHA256SUMS").read_bytes()
    if sha256(manifest).hexdigest() != PIN:
        raise Blocked("changed_manifest")
    frozen = {}
    for line in manifest.decode().splitlines():
        digest, name = line.split("  ")
        frozen[name] = (root / name).read_bytes()
        if sha256(frozen[name]).hexdigest() != digest:
            raise Blocked("changed_fixture")
    recipe = json.loads(frozen["inputs.json"])
    predictions = {
        key: _predict(recipe, change) for key, change in recipe["cases"].items()
    }
    answers = json.loads(frozen["answers.json"])
    counts = Counter()
    for key, actual in predictions.items():
        expected = answers[key]
        if "same_as" in expected:
            expected = answers[expected["same_as"]]
        if not matches(actual, expected):
            raise RuntimeError(f"synthetic regression {key}")
        counts["passed"] += 1
        counts[
            {
                "lesions": "measurements",
                "review": "reviews",
                "privacy": "verified",
                "blocked": "blocked",
            }[next(iter(actual))]
        ] += 1
    return dict(counts)


def _members(path, limit):
    with ZipFile(path) as archive:
        entries = [m for m in archive.infolist() if m.filename.lower().endswith(".dcm")]
        require(
            0 < len(entries) <= limit
            and sum(m.file_size for m in entries) <= 64 * 1024**2,
            "archive_limit",
        )
        files = []
        for member in entries:
            with archive.open(member) as stream:
                raw = stream.read(member.file_size + 1)
            require(len(raw) == member.file_size, "archive_limit")
            files.append(raw)
        return tuple(files)


def local(folder):
    """Only for the operator's trusted, preselected TCIA pair. Never emit DICOM."""
    try:
        with restricted_parser():
            files = (
                *_members(folder / "CT.zip", 256),
                *_members(folder / "SEG.zip", 1),
            )
            evidence = measure(*reopen(files), source="local-ct-seg", revision=1)
    except ImagingReview:
        raise
    except Exception:  # noqa: BLE001 - prevent parser messages exposing restricted content
        raise ImagingReview("invalid_archive") from None
    return {
        **_summary(evidence),
        "shape": evidence.grid.shape,
        "spacing_mm": evidence.grid.spacing_mm,
        "frames": len(evidence.grid.frames),
        "origin": evidence.origin,
        "pixel_release": "blocked",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--local",
        type=Path,
        help="Folder containing the preselected CT.zip and SEG.zip",
    )
    args = parser.parse_args()
    try:
        print(json.dumps({"synthetic": evaluate()}, sort_keys=True))
        if args.local:
            print(
                json.dumps({"restricted_aggregate": local(args.local)}, sort_keys=True)
            )
    except (ImagingReview, Blocked) as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()

import json
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("pydicom")
from clinical_evidence.demos.imaging_fixture import render, reopen

ROOT = Path(__file__).resolve().parents[1] / "fixtures/imaging/v1"
RECIPE = json.loads((ROOT / "inputs.json").read_bytes())


def study(change="baseline"):
    return reopen(render(RECIPE, change))


def test_fixture_is_deterministic_and_pixel_aligned():
    assert render(RECIPE, "baseline") == render(RECIPE, "baseline")
    ct, seg = study()
    assert [int(d.ImagePositionPatient[2]) for d in ct] == [0, 4, 8]
    assert [int(p.sum()) for p in seg.pixel_array] == [91, 4, 4, 6]
    assert all((d.pixel_array[:6] > 0).any() for d in ct)
    assert seg.file_meta.MediaStorageSOPInstanceUID == seg.SOPInstanceUID
    assert (
        seg.PerFrameFunctionalGroupsSequence[-1]
        .DerivationImageSequence[0]
        .SourceImageSequence[0]
        .ReferencedSOPInstanceUID
        == ct[1].SOPInstanceUID
    )


def test_geometry_uses_projected_positions_and_keeps_raw_uids_private():
    from clinical_evidence.modalities.imaging import geometry

    for change in ("baseline", "reverse_slices_and_frames", "oblique", "thickness_3"):
        ct, seg = study(change)
        grid = geometry(ct, seg)
        assert grid.spacing_mm == pytest.approx((1.5, 0.5, 4))
        assert grid.shape == (3, 16, 32)
        assert grid.voxel_mm3 == pytest.approx(3)
        assert str(ct[0].SOPInstanceUID) not in repr(grid)
        assert sorted((r.segment, r.plane) for r in grid.frames) == [
            (1, 0),
            (5, 0),
            (5, 1),
            (7, 1),
        ]


@pytest.mark.parametrize(
    "change,reason",
    [
        ("remove_middle", "missing_reference"),
        ("repeat_frame", "duplicate_frame"),
        ("rotate_seg", "grid_mismatch"),
        ("last_at_9", "irregular_spacing"),
    ],
)
def test_bad_grid_has_no_measurement(change, reason):
    from clinical_evidence.modalities.imaging import ImagingReview, geometry

    with pytest.raises(ImagingReview, match=f"^{reason}$"):
        geometry(*study(change))


@pytest.mark.parametrize(
    "field,value",
    [
        ("PatientID", "OTHER"),
        ("StudyInstanceUID", "2.25.56"),
        ("SeriesInstanceUID", "2.25.99"),
        ("FrameOfReferenceUID", "2.25.44"),
        ("PixelSpacing", [1.5, 0]),
        ("ImageOrientationPatient", [1, 0, 0, 1, 0, 0]),
        ("ImagePositionPatient", [0.01, 0, 4]),
        ("SpacingBetweenSlices", 3),
        ("Rows", 15),
        ("PixelData", b""),
    ],
)
def test_reject_inconsistent_ct(field, value):
    from clinical_evidence.modalities.imaging import ImagingReview, geometry

    ct, seg = study()
    setattr(ct[1], field, value)
    with pytest.raises(ImagingReview) as error:
        geometry(ct, seg)
    assert "OTHER" not in str(error.value)


def test_measure_tumor_only_sparse_planes_and_union():
    from clinical_evidence.modalities.imaging import measure

    ct, seg = study("overlap_one")
    evidence = measure(ct, seg, source="pair-1", revision=2)
    assert (
        evidence.source == "pair-1"
        and evidence.revision == 2
        and evidence.origin == "derived"
    )
    assert [(m.segment, m.nonempty_planes, m.voxels) for m in evidence.lesions] == [
        (5, 2, 8),
        (7, 1, 6),
    ]
    assert evidence.union_voxels == 13 and evidence.overlap_voxels == 1
    assert evidence.union_ml == pytest.approx(0.039)
    assert evidence.lesions[0].ml == pytest.approx(0.024)
    assert str(seg.StudyInstanceUID) not in repr(evidence)


def test_triple_overlap_counts_locations_once():
    import copy

    from clinical_evidence.modalities.imaging import measure

    ct, seg = study("overlap_one")
    extra = copy.deepcopy(seg.SegmentSequence[-1])
    extra.SegmentNumber = 9
    extra.SegmentLabel = "Tumor_3"
    seg.SegmentSequence.append(extra)
    group = copy.deepcopy(seg.PerFrameFunctionalGroupsSequence[-1])
    group.SegmentIdentificationSequence[0].ReferencedSegmentNumber = 9
    seg.PerFrameFunctionalGroupsSequence.append(group)
    seg.NumberOfFrames = 5
    seg.PixelData += seg.PixelData[-64:]
    result = measure(ct, seg, source="triplet", revision=1)
    assert result.overlap_voxels == 6 and result.union_voxels == 13


@pytest.mark.parametrize(
    "change",
    [
        "empty",
        "duplicate",
        "unknown",
        "nonbinary",
        "wrong_origin",
        "disallowed_overlap",
        "short_bytes",
        "no_tumors",
    ],
)
def test_no_partial_measurement(change):
    from clinical_evidence.modalities.imaging import ImagingReview, measure

    ct, seg = study("overlap_one")
    if change == "empty":
        seg.PixelData = seg.PixelData[:-64] + bytes(64)
    elif change == "duplicate":
        seg.SegmentSequence[-1].SegmentLabel = "Tumor_1"
    elif change == "unknown":
        seg.PerFrameFunctionalGroupsSequence[1].SegmentIdentificationSequence[
            0
        ].ReferencedSegmentNumber = 40
    elif change == "nonbinary":
        seg.SegmentationType = "FRACTIONAL"
    elif change == "wrong_origin":
        seg.PerFrameFunctionalGroupsSequence[1].PlanePositionSequence[
            0
        ].ImagePositionPatient[0] = 0.002
    elif change == "disallowed_overlap":
        seg.SegmentsOverlap = "NO"
    elif change == "short_bytes":
        seg.PixelData = seg.PixelData[:-2]
    else:
        for i, s in enumerate(seg.SegmentSequence):
            s.SegmentLabel = f"Other_{i}"
    with pytest.raises(ImagingReview):
        measure(ct, seg, source="pair-1", revision=1)


def test_all_frozen_outcomes_and_scoring():
    from clinical_evidence.demos.imaging_demo import evaluate, matches

    assert evaluate() == {
        "measurements": 5,
        "reviews": 4,
        "verified": 3,
        "blocked": 2,
        "passed": 14,
    }
    first = json.loads((ROOT / "answers.json").read_bytes())["I01"]
    assert not matches({**first, "union_ml": 0.04201}, first)
    assert not matches({**first, "lesions": first["lesions"] * 2}, first)


def test_archive_input_uses_only_declared_pair(tmp_path):
    from zipfile import ZipFile

    from clinical_evidence.demos.imaging_demo import local
    from clinical_evidence.modalities.imaging import ImagingReview

    raw = render(RECIPE, "baseline")
    with ZipFile(tmp_path / "CT.zip", "w") as archive:
        for i, blob in enumerate(raw[:-1]):
            archive.writestr(f"{i}.dcm", blob)
    with ZipFile(tmp_path / "SEG.zip", "w") as archive:
        archive.writestr("seg.dcm", raw[-1])
    summary = local(tmp_path)
    assert summary["union_voxels"] == 14 and summary["pixel_release"] == "blocked"
    assert "ID7" not in str(summary)
    with ZipFile(tmp_path / "SEG.zip", "a") as archive:
        archive.writestr("another.dcm", raw[-1])
    with pytest.raises(ImagingReview):
        local(tmp_path)
    (tmp_path / "SEG.zip").write_bytes(b"not a zip")
    with pytest.raises(ImagingReview, match="invalid_archive"):
        local(tmp_path)


@pytest.mark.parametrize(
    "file", ["inputs.json", "answers.json", "protocol.md", "SHA256SUMS"]
)
def test_changed_contract_is_rejected(tmp_path, file):
    from clinical_evidence.demos.imaging_demo import evaluate
    from clinical_evidence.privacy.privacy import Blocked

    for p in ROOT.iterdir():
        (tmp_path / p.name).write_bytes(p.read_bytes())
    (tmp_path / file).write_bytes((tmp_path / file).read_bytes() + b" ")
    with pytest.raises(Blocked):
        evaluate(tmp_path)


def test_reject_reused_uid_across_roles():
    from clinical_evidence.modalities.imaging import ImagingReview, geometry

    ct, seg = study()
    for d in [*ct, seg]:
        d.StudyInstanceUID = d.FrameOfReferenceUID
    with pytest.raises(ImagingReview, match="identity_mismatch"):
        geometry(ct, seg)


def test_tiny_spacing_tolerance_cannot_admit_zero():
    from clinical_evidence.modalities.imaging import ImagingReview, geometry

    ct, seg = study()
    for d in ct:
        d.PixelSpacing = [0, 0.5]
    seg.SharedFunctionalGroupsSequence[0].PixelMeasuresSequence[0].PixelSpacing = [
        0.0000001,
        0.5,
    ]
    with pytest.raises(ImagingReview):
        geometry(ct, seg)


def test_unaligned_one_bit_frames_have_no_inter_frame_padding():
    from clinical_evidence.modalities.imaging import measure

    ct, seg = study()
    masks = seg.pixel_array[:, :15, :31]
    for d in ct:
        d.PixelData = d.pixel_array[:15, :31].tobytes()
        d.Rows, d.Columns = 15, 31
    seg.Rows, seg.Columns = 15, 31
    seg.PixelData = np.packbits(masks, bitorder="little").tobytes() + b"\x00"
    result = measure(ct, seg, source="unaligned", revision=1)
    assert result.union_voxels == 14


def test_local_decoder_and_dense_union_agree():
    import os

    from clinical_evidence.demos.imaging_demo import local
    from clinical_evidence.evaluation.probes import dicoms

    if not os.getenv("TEST_DICOM_DIR"):
        pytest.skip("set TEST_DICOM_DIR to the selected local TCIA study")
    folder = Path(os.environ["TEST_DICOM_DIR"])
    estimated = local(folder)
    (seg,) = dicoms(folder / "SEG.zip")
    index = {d.SOPInstanceUID: i for i, d in enumerate(dicoms(folder / "CT.zip"))}
    assert (len(index), seg.Rows, seg.Columns) == (21, 512, 512)
    dense = np.zeros((3, 21, 512, 512), dtype=bool)
    for frame, group in zip(
        seg.pixel_array, seg.PerFrameFunctionalGroupsSequence, strict=True
    ):
        number = group.SegmentIdentificationSequence[0].ReferencedSegmentNumber
        if number in (5, 6, 7):
            uid = (
                group.DerivationImageSequence[0]
                .SourceImageSequence[0]
                .ReferencedSOPInstanceUID
            )
            dense[number - 5, index[uid]] = frame
    assert dense.sum(axis=(1, 2, 3)).tolist() == [r[2] for r in estimated["lesions"]]
    assert int(dense.any(axis=0).sum()) == estimated["union_voxels"]
    assert np.count_nonzero(dense.sum(axis=0) > 1) == estimated["overlap_voxels"]
    assert estimated["union_ml"] == pytest.approx(
        estimated["union_voxels"] * 0.765625**2 * 7.5 / 1000
    )

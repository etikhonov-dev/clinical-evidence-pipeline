import json
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("pydicom")
from clinical_evidence.demos.imaging_fixture import encode, render, reopen
from clinical_evidence.privacy.privacy import Blocked

ROOT = Path(__file__).resolve().parents[1] / "fixtures/imaging/v1"
RECIPE = json.loads((ROOT / "inputs.json").read_bytes())


def test_injection_is_present_in_original_bytes():
    for blob in render(RECIPE, "private_nested_overlay_icon"):
        assert all(
            x in blob
            for x in (
                b"PRIVATE-ID7",
                b"NESTED-ID7",
                b"OVERLAY-ID7",
                b"ICON-ID7",
                b"DESCRIPTION-ID7",
            )
        )


@pytest.mark.parametrize(
    "change", ["private_nested_overlay_icon", "no_ocr_hits", "remap_and_shift"]
)
def test_verify_reopened_output_even_without_ocr(change):
    from clinical_evidence.privacy.imaging_privacy import sanitize

    raw = render(RECIPE, change)
    clean = sanitize(raw)
    ct, seg = reopen(clean)
    orig, oldseg = reopen(raw)
    for before, after, blob in zip([*orig, oldseg], [*ct, seg], clean, strict=True):
        assert b"ID7" not in blob and b"Invented" not in blob
        assert before.StudyInstanceUID != after.StudyInstanceUID == seg.StudyInstanceUID
        assert before.SOPClassUID == after.SOPClassUID
        assert (
            after.file_meta.MediaStorageSOPInstanceUID
            == after.SOPInstanceUID
            != before.SOPInstanceUID
        )
        assert after.StudyDate == "20250112" and after.PatientID == "syn-001"
        assert not any(
            el.tag.is_private or el.tag.group == 0x6000 for el in after.iterall()
        )
        if before.Modality == "CT":
            assert not after.pixel_array[:6].any() and np.array_equal(
                after.pixel_array[6:], before.pixel_array[6:]
            )
    assert seg.ContentDate == "20250113" and seg.PixelData == oldseg.PixelData
    assert {
        r.ReferencedSOPInstanceUID
        for r in seg.ReferencedSeriesSequence[0].ReferencedInstanceSequence
    } == {d.SOPInstanceUID for d in ct}


def test_unapproved_or_unsafe_pixel_region_blocks_everything():
    from clinical_evidence.privacy.imaging_privacy import sanitize

    raw = render(RECIPE, "baseline")
    with pytest.raises(Blocked, match="clinical_overlap"):
        sanitize(raw, mask_rows=(0, 11))
    with pytest.raises(Blocked, match="unverified_pixels"):
        sanitize(raw, mask_rows=(0, 4))
    with pytest.raises(Blocked, match="unknown_template"):
        sanitize((*raw[:-1], raw[-1] + b"new"))


@pytest.mark.parametrize(
    "defect",
    [
        "name",
        "nested",
        "meta",
        "ct_pixel",
        "seg_pixel",
        "band",
        "uid",
        "date",
        "extra_bytes",
        "preamble",
        "short",
    ],
)
def test_independent_gate_rejects_bad_writer(defect):
    from clinical_evidence.privacy.imaging_privacy import sanitize, verify

    raw = render(RECIPE, "baseline")
    clean = list(sanitize(raw))
    ct, seg = reopen(clean)
    if defect == "name":
        seg.PatientName = RECIPE["name"]
    elif defect == "nested":
        seg.SegmentSequence[0].SegmentDescription = "Injected"
    elif defect == "meta":
        seg.file_meta.SourceApplicationEntityTitle = "Injected"
    elif defect == "uid":
        seg.ReferencedSeriesSequence[0].ReferencedInstanceSequence[
            0
        ].ReferencedSOPInstanceUID = ct[2].SOPInstanceUID
    elif defect == "date":
        seg.ContentDate = "20250106"
    elif defect == "seg_pixel":
        seg.PixelData = bytes(len(seg.PixelData))
    elif defect in ("ct_pixel", "band"):
        data = bytearray(ct[0].PixelData)
        data[-1 if defect == "ct_pixel" else 0] ^= 1
        ct[0].PixelData = bytes(data)
        clean[0] = encode(ct[0])
    elif defect == "preamble":
        seg.preamble = b"X" * 128
    clean[-1] = encode(seg)
    if defect == "short":
        clean.pop()
    elif defect == "extra_bytes":
        clean[-1] += b"secret"
    with pytest.raises(Blocked, match="^artifact_changed$"):
        verify(raw, tuple(clean))


def test_uid_with_original_still_visible_is_blocked():
    from clinical_evidence.privacy.imaging_privacy import sanitize, verify

    raw = render(RECIPE, "baseline")
    ct, seg = reopen(sanitize(raw))
    old_study = reopen(raw)[1].StudyInstanceUID
    for d in [*ct, seg]:
        d.StudyInstanceUID = old_study + ".1"
    with pytest.raises(Blocked, match="artifact_changed"):
        verify(raw, tuple(encode(d) for d in [*ct, seg]))

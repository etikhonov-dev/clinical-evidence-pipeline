"""Synthetic-only DICOM privacy exercise. No real DICOM export path."""

from datetime import date, datetime
from hashlib import sha256
from uuid import UUID, uuid4

from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian

from ..demos.imaging_fixture import encode, reopen
from ..modalities.imaging import measure, restricted_parser
from ..publication.demo import DEMO_SHIFT
from .privacy import Blocked

# Exact reviewed synthetic bytes, including the reserved non-clinical pixel band.
# Each digest covers four ordered SHA-256 digests with pydicom 3.0.2.
_TEMPLATES = {
    "607fb3d88138d745bc0990264dccd0b39588442282836445836e5fe9cbf18b3c",
    "a6b9c471579a269247a0d50fe486dac3d30477aab081046cd1a74d42718a1edc",
}
_IDENTIFIERS = {
    "StudyInstanceUID",
    "SeriesInstanceUID",
    "FrameOfReferenceUID",
    "SOPInstanceUID",
    "ReferencedSOPInstanceUID",
}
_RETAIN = {
    "SOPClassUID",
    "ReferencedSOPClassUID",
    "Modality",
    "InstanceNumber",
    "Rows",
    "Columns",
    "PhotometricInterpretation",
    "SamplesPerPixel",
    "BitsAllocated",
    "BitsStored",
    "HighBit",
    "PixelRepresentation",
    "ImageOrientationPatient",
    "ImagePositionPatient",
    "PixelSpacing",
    "SliceThickness",
    "SpacingBetweenSlices",
    "RescaleIntercept",
    "RescaleSlope",
    "SegmentationType",
    "SegmentsOverlap",
    "SegmentNumber",
    "SegmentLabel",
    "SegmentAlgorithmType",
    "ReferencedSegmentNumber",
    "NumberOfFrames",
}
_SEQUENCES = {
    "SegmentSequence",
    "ReferencedSeriesSequence",
    "ReferencedInstanceSequence",
    "SharedFunctionalGroupsSequence",
    "PlaneOrientationSequence",
    "PixelMeasuresSequence",
    "PerFrameFunctionalGroupsSequence",
    "SegmentIdentificationSequence",
    "PlanePositionSequence",
    "DerivationImageSequence",
    "SourceImageSequence",
}


def _original(files):
    if (
        type(files) is not tuple
        or len(files) != 4
        or not all(type(data) is bytes and len(data) < 16384 for data in files)
        or sha256(b"".join(sha256(data).digest() for data in files)).hexdigest()
        not in _TEMPLATES
    ):
        raise Blocked("unknown_template")
    return reopen(files)


def _project(d, mapping):
    clean = Dataset()
    for element in d:
        key = element.keyword
        if key in _IDENTIFIERS:
            uid = element.value
            if uid not in mapping:
                mapping[uid] = f"2.25.{uuid4().int}"
            setattr(clean, key, mapping[uid])
        elif key in _SEQUENCES:
            setattr(clean, key, [_project(child, mapping) for child in element.value])
        elif key in _RETAIN:
            clean.add(element)
        elif key in {"StudyDate", "ContentDate"}:
            shifted = datetime.strptime(str(element.value), "%Y%m%d") + DEMO_SHIFT
            setattr(clean, key, shifted.strftime("%Y%m%d"))
    return clean


def _write(d, mapping, stop):
    clean = _project(d, mapping)
    clean.file_meta = FileMetaDataset()
    clean.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    clean.PatientID = "syn-001"
    clean.PatientIdentityRemoved = "YES"
    clean.DeidentificationMethod = "Synthetic template v1"
    clean.BurnedInAnnotation = "NO"
    if d.Modality == "CT":
        pixels = d.pixel_array.copy()
        pixels[:stop] = 0
        clean.PixelData = pixels.tobytes()
    else:
        clean.PixelData = d.PixelData
    return encode(clean)


def sanitize(files, *, mask_rows=(0, 6)):
    """No OCR dependency. The entire reserved band must be erased on every slice."""
    ct, seg = _original(files)
    if (
        type(mask_rows) is not tuple
        or len(mask_rows) != 2
        or not all(type(x) is int for x in mask_rows)
    ):
        raise Blocked("unverified_pixels")
    start, stop = mask_rows
    if start != 0 or not 0 < stop <= seg.Rows:
        raise Blocked("unverified_pixels")
    if seg.pixel_array[:, :stop].any():
        raise Blocked("clinical_overlap")
    if mask_rows != (0, 6):
        raise Blocked("unverified_pixels")
    mapping = {}
    candidate = tuple(_write(d, mapping, stop) for d in [*ct, seg])
    verify(files, candidate)
    return candidate


def _check(condition):
    if not condition:
        raise Blocked("artifact_changed")


def _expected(original, candidate, links):
    # Independent inverse check. Start from the approved original and enumerate
    # every permitted difference, including sequence references and file meta.
    for tag in (
        "PatientName",
        "IssuerOfPatientID",
        "RequestAttributesSequence",
        "IconImageSequence",
        "SeriesDescription",
    ):
        if tag in original:
            del original[tag]
    original.remove_private_tags()
    if (0x6000, 0x3000) in original:
        del original[0x60003000]
    original.PatientID = "syn-001"
    original.PatientIdentityRemoved = "YES"
    original.DeidentificationMethod = "Synthetic template v1"
    original.BurnedInAnnotation = "NO"
    for key in ("StudyDate", "ContentDate"):
        shifted = date.fromisoformat(str(original.get(key))) + DEMO_SHIFT
        setattr(original, key, shifted.isoformat().replace("-", ""))
    if original.Modality == "CT":
        offset = 6 * original.Columns * 2
        original.PixelData = bytes(offset) + original.PixelData[offset:]
    # Class identifiers remain unchanged. Other UIDs must map bijectively
    # across datasets, including all references, even those nested in sequences.
    before = [e for e in original.iterall() if e.VR == "UI"]
    after = [e for e in candidate.iterall() if e.VR == "UI"]
    for old, new in zip(before, after, strict=True):
        _check(old.tag == new.tag)
        if old.keyword.endswith("ClassUID"):
            _check(old.value == new.value)
            continue
        _check(new.value.is_valid and new.value.startswith("2.25."))
        suffix = new.value.removeprefix("2.25.")
        _check(suffix.isdecimal() and UUID(int=int(suffix)).version == 4)
        _check(links.setdefault(old.value, new.value) == new.value)
        old.value = new.value
    original.file_meta.MediaStorageSOPInstanceUID = original.SOPInstanceUID
    return encode(original)


def verify(files, candidate):
    """Compare independently reconstructed bytes and remeasure the reopened pair."""
    try:
        with restricted_parser():
            ct, seg = _original(files)
            _check(
                type(candidate) is tuple
                and len(candidate) == 4
                and all(type(data) is bytes and len(data) < 16384 for data in candidate)
            )
            before = measure(ct, seg, source="synthetic", revision=1)
            new_ct, new_seg = reopen(candidate)
            links = {}
            for old, new, blob in zip(
                [*ct, seg], [*new_ct, new_seg], candidate, strict=True
            ):
                _check(_expected(old, new, links) == blob)
            _check(
                len(set(links.values())) == len(links)
                and set(links).isdisjoint(links.values())
            )
            _check(before == measure(new_ct, new_seg, source="synthetic", revision=1))
    except Blocked:
        raise
    except Exception:  # noqa: BLE001 - parser failures may contain identifying values
        # Keep parser errors and any included raw identifiers inside the boundary.
        raise Blocked("artifact_changed") from None

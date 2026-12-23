"""One aligned CT series and a sparse binary SEG. No resampling or diagnosis."""

import logging
import math
import re
import warnings
from contextlib import contextmanager
from dataclasses import dataclass
from threading import RLock

import numpy as np
from pydicom.uid import UID, CTImageStorage, ExplicitVRLittleEndian, SegmentationStorage

MM = 0.001
DIRECTION = 1e-6


_PARSER_LOCK = RLock()


class _Diagnostics(logging.Handler):
    """Retain only a failure bit. Never format or store parser messages."""

    failed = False

    def emit(self, record):
        if record.levelno >= logging.WARNING:
            self.failed = True


@contextmanager
def restricted_parser():
    """Serialize parser use in an isolated worker, including lazy attribute reads."""
    with _PARSER_LOCK, warnings.catch_warnings():
        warnings.simplefilter("error")
        parent = logging.getLogger("pydicom")
        # A parent filter misses propagated records. Children can also have
        # their own sinks or disable propagation before reaching the parent.
        loggers = [parent] + [
            child
            for name, child in logging.root.manager.loggerDict.copy().items()
            if name.startswith("pydicom.")
            and isinstance(child, logging.Logger)
            and (child.handlers or not child.propagate)
        ]
        saved = [(logger, logger.handlers, logger.propagate) for logger in loggers]
        sink = _Diagnostics()
        try:
            for logger in loggers:
                logger.handlers = [sink]
                logger.propagate = False
            yield
            if sink.failed:
                raise ValueError("parser_warning")
        finally:
            for logger, handlers, propagate in reversed(saved):
                logger.handlers = handlers
                logger.propagate = propagate
            sink.close()


class ImagingReview(ValueError):
    """Fixed reasons only. No raw identifiers, geometry or source text."""


def require(ok, reason="invalid_dicom"):
    if not ok:
        raise ImagingReview(reason)


@dataclass(frozen=True, slots=True)
class SegmentReference:
    segment: int
    plane: int


@dataclass(frozen=True, slots=True)
class CTGeometry:
    shape: tuple[int, int, int]
    spacing_mm: tuple[float, float, float]
    frames: tuple[SegmentReference, ...]

    @property
    def voxel_mm3(self):
        return math.prod(self.spacing_mm)


def _vector(values, n):
    a = np.asarray(values, dtype=float)
    require(a.shape == (n,) and np.isfinite(a).all(), "invalid_geometry")
    return a


def _match(values, expected, tolerance=MM):
    require(
        np.allclose(_vector(values, len(expected)), expected, rtol=0, atol=tolerance),
        "grid_mismatch",
    )


def _one(items):
    require(len(items) == 1, "unsupported_layout")
    return items[0]


def _native(d, sop, modality):
    require(
        d.SOPClassUID == sop
        and d.Modality == modality
        and d.file_meta.TransferSyntaxUID == ExplicitVRLittleEndian
        and d.get("AnatomicalOrientationType", "BIPED") == "BIPED",
        "unsupported_layout",
    )
    require(
        d.file_meta.MediaStorageSOPClassUID == sop
        and d.file_meta.MediaStorageSOPInstanceUID == d.SOPInstanceUID,
        "identity_mismatch",
    )
    for value in (
        d.SOPInstanceUID,
        d.SeriesInstanceUID,
        d.FrameOfReferenceUID,
        d.StudyInstanceUID,
    ):
        require(bool(value) and UID(value).is_valid, "identity_mismatch")
    require(
        d.Rows > 0
        and d.Columns > 0
        and d.SamplesPerPixel == 1
        and d.PhotometricInterpretation == "MONOCHROME2",
        "unsupported_layout",
    )
    if modality == "CT":
        require(
            int(d.get("NumberOfFrames", 1)) == 1
            and d.BitsAllocated == 16
            and 0 < d.BitsStored <= 16
            and d.HighBit == d.BitsStored - 1
            and d.PixelRepresentation in (0, 1),
            "unsupported_layout",
        )
        require(len(d.PixelData) == d.Rows * d.Columns * 2, "invalid_pixels")
    else:
        require(
            d.SegmentationType == "BINARY"
            and d.BitsStored == d.BitsAllocated == 1
            and d.HighBit == d.PixelRepresentation == 0,
            "unsupported_seg",
        )
        require(
            not any(
                key in d
                for key in (
                    "ConcatenationUID",
                    "InConcatenationNumber",
                    "InConcatenationTotalNumber",
                    "ConcatenationFrameOffsetNumber",
                    "SOPInstanceUIDOfConcatenationSource",
                )
            ),
            "unsupported_concatenation",
        )
        frames = int(d.NumberOfFrames)
        require(0 < frames == len(d.PerFrameFunctionalGroupsSequence), "invalid_frames")
        bits = d.Rows * d.Columns * frames
        require(bits <= 128 * 1024**2, "volume_limit")
        require(len(d.PixelData) == 2 * ((bits + 15) // 16), "invalid_pixels")


def _identity(d):
    require(d.PatientID and d.PatientID.strip(), "identity_mismatch")
    return (
        d.PatientID,
        d.get("IssuerOfPatientID"),
        d.StudyInstanceUID,
        d.FrameOfReferenceUID,
    )


def _index(ct, seg):
    _native(seg, SegmentationStorage, "SEG")
    series = _one(seg.ReferencedSeriesSequence)
    require(seg.SeriesInstanceUID != series.SeriesInstanceUID, "identity_mismatch")
    ids = set()
    for ref in series.ReferencedInstanceSequence:
        require(ref.ReferencedSOPClassUID == CTImageStorage, "unsupported_layout")
        require(ref.ReferencedSOPInstanceUID not in ids, "duplicate_reference")
        ids.add(ref.ReferencedSOPInstanceUID)
    slices = {}
    for d in ct:
        _native(d, CTImageStorage, "CT")
        require(
            _identity(d) == _identity(seg)
            and d.SeriesInstanceUID == series.SeriesInstanceUID,
            "identity_mismatch",
        )
        require((d.Rows, d.Columns) == (seg.Rows, seg.Columns), "grid_mismatch")
        require(
            d.SOPInstanceUID not in slices and d.SOPInstanceUID != seg.SOPInstanceUID,
            "duplicate_instance",
        )
        slices[d.SOPInstanceUID] = d
    roles = {
        seg.StudyInstanceUID,
        seg.FrameOfReferenceUID,
        seg.SeriesInstanceUID,
        series.SeriesInstanceUID,
        seg.SOPInstanceUID,
    }
    require(len(roles) == 5 and roles.isdisjoint(slices), "identity_mismatch")
    require(ids and ids <= slices.keys(), "missing_reference")
    require(len(slices) >= 2, "insufficient_planes")
    return slices, ids


def _planes(slices, seg):
    shared = _one(seg.SharedFunctionalGroupsSequence)
    measures = _one(shared.PixelMeasuresSequence)
    axes = _vector(_one(shared.PlaneOrientationSequence).ImageOrientationPatient, 6)
    row, col = axes.reshape(2, 3)
    require(
        np.allclose(
            axes.reshape(2, 3) @ axes.reshape(2, 3).T, np.eye(2), rtol=0, atol=DIRECTION
        ),
        "invalid_orientation",
    )
    normal = np.cross(row, col)
    normal /= np.linalg.norm(normal)
    spacing = _vector(measures.PixelSpacing, 2)
    require((spacing > 0).all(), "invalid_geometry")
    positions = {}
    for uid, d in slices.items():
        _match(d.ImageOrientationPatient, axes, DIRECTION)
        require((_vector(d.PixelSpacing, 2) > 0).all(), "invalid_geometry")
        _match(d.PixelSpacing, spacing, DIRECTION)
        positions[uid] = _vector(d.ImagePositionPatient, 3)
    order = sorted(positions, key=lambda uid: positions[uid] @ normal)
    coordinates = np.stack([positions[u] for u in order])
    projected = coordinates @ normal
    gaps = np.diff(projected)
    step = float(np.median(gaps))
    require(
        (gaps > MM).all() and np.allclose(gaps, step, atol=MM, rtol=0),
        "irregular_spacing",
    )
    # Reject gantry tilt or cumulative drift on this aligned-grid path.
    expected = coordinates[0] + np.outer(projected - projected[0], normal)
    require(np.allclose(coordinates, expected, rtol=0, atol=MM), "grid_mismatch")
    voxel = math.prod(float(v) for v in spacing) * step
    require(math.isfinite(voxel) and voxel > 0, "invalid_geometry")
    for d in [measures, *slices.values()]:
        if "SpacingBetweenSlices" in d:
            require(
                math.isclose(
                    float(d.SpacingBetweenSlices), step, abs_tol=MM, rel_tol=0
                ),
                "irregular_spacing",
            )
    return {uid: i for i, uid in enumerate(order)}, (
        float(spacing[0]),
        float(spacing[1]),
        step,
    )


def _references(seg, slices, ids, planes):
    numbers = {int(s.SegmentNumber) for s in seg.SegmentSequence}
    require(
        numbers and min(numbers) > 0 and len(numbers) == len(seg.SegmentSequence),
        "invalid_segments",
    )
    seen = set()
    shared = set(_one(seg.SharedFunctionalGroupsSequence).keys())
    for group in seg.PerFrameFunctionalGroupsSequence:
        require(
            shared.isdisjoint(group.keys())
            and "PixelMeasuresSequence" not in group
            and "PlaneOrientationSequence" not in group,
            "unsupported_layout",
        )
        source = _one(_one(group.DerivationImageSequence).SourceImageSequence)
        uid = source.ReferencedSOPInstanceUID
        require(
            uid in ids and source.ReferencedSOPClassUID == CTImageStorage,
            "missing_reference",
        )
        require(
            "ReferencedFrameNumber" not in source
            and source.get("SpatialLocationsPreserved", "YES") == "YES",
            "unsupported_layout",
        )
        _match(
            _one(group.PlanePositionSequence).ImagePositionPatient,
            _vector(slices[uid].ImagePositionPatient, 3),
        )
        number = int(_one(group.SegmentIdentificationSequence).ReferencedSegmentNumber)
        require(number in numbers, "unknown_segment")
        key = SegmentReference(number, planes[uid])
        require(key not in seen, "duplicate_frame")
        seen.add(key)
        yield key


def geometry(ct, seg) -> CTGeometry:
    try:
        slices, ids = _index(ct, seg)
        planes, spacing = _planes(slices, seg)
        refs = tuple(_references(seg, slices, ids, planes))
        return CTGeometry((len(slices), seg.Rows, seg.Columns), spacing, refs)
    except ImagingReview:
        raise
    except (AttributeError, IndexError, KeyError, ValueError, TypeError, OverflowError):
        raise ImagingReview("invalid_dicom") from None


@dataclass(frozen=True, slots=True)
class LesionMeasurement:
    segment: int
    nonempty_planes: int
    voxels: int
    ml: float


@dataclass(frozen=True, slots=True)
class ImagingEvidence:
    source: str
    revision: int
    grid: CTGeometry
    lesions: tuple[LesionMeasurement, ...]
    union_voxels: int
    overlap_voxels: int
    origin: str = "derived"
    extractor: str = "aligned-binary-seg-v1"

    @property
    def union_ml(self):
        return self.union_voxels * self.grid.voxel_mm3 / 1000


def _tumors(seg):
    # Explicit collection vocabulary. Unknown labels could hide a missed tumor.
    tumors = set()
    labels = set()
    for entry in seg.SegmentSequence:
        label = entry.get("SegmentLabel")
        require(isinstance(label, str) and label not in labels, "invalid_segments")
        labels.add(label)
        if re.fullmatch(r"Tumor_[1-9][0-9]*", label):
            tumors.add(int(entry.SegmentNumber))
        else:
            require(
                label in {"Liver", "Liver Remnant", "Hepatic", "Portal"},
                "unknown_label",
            )
    require(tumors, "no_tumor_labels")
    return tumors


def measure(ct, seg, *, source: str, revision: int) -> ImagingEvidence:
    """Source is a caller-assigned opaque reference to the restricted pair manifest."""
    require(
        isinstance(source, str)
        and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,63}", source)
        and type(revision) is int
        and revision >= 1,
        "invalid_source",
    )
    try:
        return _measure(ct, seg, source, revision)
    except ImagingReview:
        raise
    except (AttributeError, IndexError, KeyError, ValueError, TypeError, OverflowError):
        raise ImagingReview("invalid_dicom") from None


def _measure(ct, seg, source, revision):
    grid = geometry(ct, seg)
    tumors = _tumors(seg)
    declared = seg.get("SegmentsOverlap", "UNDEFINED")
    require(declared in ("NO", "YES", "UNDEFINED"), "invalid_segments")
    # Native 1-bit SEG frames form a single little-endian bit stream.
    size = seg.Rows * seg.Columns
    masks = np.unpackbits(
        np.frombuffer(seg.PixelData, dtype=np.uint8),
        bitorder="little",
        count=size * len(grid.frames),
    ).reshape(-1, size)
    by_plane = {}
    for i, ref in enumerate(grid.frames):
        by_plane.setdefault(ref.plane, []).append((ref.segment, i))
    counts = {n: 0 for n in tumors}
    planes = {n: 0 for n in tumors}
    union = overlap = 0
    for members in by_plane.values():
        hits = np.zeros(size, dtype=np.uint16)
        occupied = np.zeros(size, dtype=bool) if declared == "NO" else None
        for number, i in members:
            mask = masks[i]
            if occupied is not None:
                require(not np.any(occupied & mask), "overlap_conflict")
                occupied |= mask.astype(bool)
            if number in tumors:
                n = int(np.count_nonzero(mask))
                counts[number] += n
                planes[number] += int(n > 0)
                hits += mask
        union += int(np.count_nonzero(hits))
        overlap += int(np.count_nonzero(hits > 1))
    require(all(counts.values()), "empty_tumor")
    lesions = tuple(
        LesionMeasurement(n, planes[n], counts[n], counts[n] * grid.voxel_mm3 / 1000)
        for n in sorted(tumors)
    )
    return ImagingEvidence(source, revision, grid, lesions, union, overlap)

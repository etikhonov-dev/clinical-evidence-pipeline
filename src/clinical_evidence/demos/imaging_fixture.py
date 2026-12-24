"""Small deterministic Part 10 test objects, not complete clinical IODs."""

from io import BytesIO

import numpy as np
from pydicom import dcmread, dcmwrite
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, SegmentationStorage

ROOT = "2.25.27620481294852038416540201566653014821"
GLYPH = ("11101100111", "01001010001", "01001010010", "01001010100", "11101100100")


def item(**fields):
    d = Dataset()
    for key, value in fields.items():
        setattr(d, key, value)
    return d


def encode(d):
    stream = BytesIO()
    dcmwrite(stream, d, enforce_file_format=True)
    return stream.getvalue()


def reopen(files):
    *ct, seg = [dcmread(BytesIO(data)) for data in files]
    return ct, seg


def _base(recipe, index, change):
    ct = index != 0
    d = item(
        SOPClassUID=CTImageStorage if ct else SegmentationStorage,
        SOPInstanceUID=f"{ROOT}.5.{index}",
        StudyInstanceUID=f"{ROOT}.1",
        SeriesInstanceUID=f"{ROOT}.{2 if ct else 3}",
        FrameOfReferenceUID=f"{ROOT}.4",
        PatientName=recipe["name"],
        PatientID=recipe["patient"],
        IssuerOfPatientID="SYN",
        StudyDate=recipe["dates"][0],
        ContentDate=recipe["dates"][int(not ct)],
        Modality="CT" if ct else "SEG",
        InstanceNumber=index + 1,
        Rows=recipe["shape"][0],
        Columns=recipe["shape"][1],
        PhotometricInterpretation="MONOCHROME2",
        SamplesPerPixel=1,
        BitsAllocated=16 if ct else 1,
        BitsStored=16 if ct else 1,
        HighBit=15 if ct else 0,
        PixelRepresentation=int(ct),
        BurnedInAnnotation="YES" if ct else "NO",
    )
    d.file_meta = FileMetaDataset()
    d.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    if change == "private_nested_overlay_icon":
        private = d.private_block(0x0011, "SYNTHETIC", create=True)
        private.add_new(1, "LO", "PRIVATE-ID7")
        d.RequestAttributesSequence = [item(RequestedProcedureDescription="NESTED-ID7")]
        d.add_new((0x6000, 0x3000), "OW", b"OVERLAY-ID7 ")
        d.IconImageSequence = [
            item(
                ImageComments="ICON-ID7",
                BitsAllocated=8,
                Rows=1,
                Columns=8,
                PixelData=b"ICON-ID7",
            )
        ]
        d.SeriesDescription = "DESCRIPTION-ID7"
    return d


def render(recipe, change):
    if change not in recipe["cases"].values() or recipe["burned"] != "ID7":
        raise ValueError("unknown fixture")
    oblique = change == "oblique"
    axes = [1, 0, 0, 0, 0.8, 0.6] if oblique else [1, 0, 0, 0, 1, 0]
    thickness = 3 if change == "thickness_3" else 4
    ct = []
    for i, z in enumerate(recipe["positions_mm"]):
        if change == "last_at_9" and i == 2:
            z = 9
        d = _base(recipe, i + 1, change)
        d.ImageOrientationPatient = axes
        d.ImagePositionPatient = [0, -0.6 * z, 0.8 * z] if oblique else [0, 0, z]
        d.PixelSpacing = recipe["spacing_mm"]
        d.SliceThickness = thickness
        d.SpacingBetweenSlices = 4
        d.RescaleIntercept = 0
        d.RescaleSlope = 1
        pixels = np.full(recipe["shape"], 100 + i, dtype="<i2")
        pixels[:6] = 0
        pixels[:5, :11] = np.array([list(row) for row in GLYPH], dtype="<i2") * 2000
        d.PixelData = pixels.tobytes()
        ct.append(d)

    seg = _base(recipe, 0, change)
    seg.SegmentationType = "BINARY"
    seg.SegmentsOverlap = "UNDEFINED"
    seg.SegmentSequence = [
        item(SegmentNumber=int(n), SegmentLabel=label, SegmentAlgorithmType="MANUAL")
        for n, label in recipe["segments"].items()
    ]
    refs = [
        item(
            ReferencedSOPClassUID=d.SOPClassUID,
            ReferencedSOPInstanceUID=d.SOPInstanceUID,
        )
        for d in ct
    ]
    seg.ReferencedSeriesSequence = [
        item(SeriesInstanceUID=ct[0].SeriesInstanceUID, ReferencedInstanceSequence=refs)
    ]
    seg.SharedFunctionalGroupsSequence = [
        item(
            PlaneOrientationSequence=[
                item(
                    ImageOrientationPatient=[0, 1, 0, -1, 0, 0]
                    if change == "rotate_seg"
                    else axes
                )
            ],
            PixelMeasuresSequence=[
                item(
                    PixelSpacing=recipe["spacing_mm"],
                    SliceThickness=thickness,
                    SpacingBetweenSlices=4,
                )
            ],
        )
    ]
    frames = list(recipe["frames"])
    if change == "repeat_frame":
        frames.append(frames[-1])
    if change == "reverse_slices_and_frames":
        frames.reverse()
    masks = np.zeros((len(frames), *recipe["shape"]), dtype=np.uint8)
    seg.PerFrameFunctionalGroupsSequence = []
    for mask, (number, plane, y, x, bottom, right) in zip(masks, frames, strict=True):
        if change == "overlap_one" and number == 7:
            y -= 1
            bottom -= 1
        mask[y:bottom, x:right] = 1
        seg.PerFrameFunctionalGroupsSequence.append(
            item(
                SegmentIdentificationSequence=[item(ReferencedSegmentNumber=number)],
                PlanePositionSequence=[
                    item(ImagePositionPatient=ct[plane].ImagePositionPatient)
                ],
                DerivationImageSequence=[item(SourceImageSequence=[refs[plane]])],
            )
        )
    seg.NumberOfFrames = len(frames)
    seg.PixelData = np.packbits(masks, bitorder="little").tobytes()
    if change == "remove_middle":
        ct.pop(1)
    if change == "reverse_slices_and_frames":
        ct.reverse()
    return tuple(encode(d) for d in [*ct, seg])

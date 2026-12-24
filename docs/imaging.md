# From a CT and its SEG to one volume measurement

This adapter measures existing annotations in one preselected research study.
It supplies derived evidence. It does not detect tumors, establish histology,
link a study to the fictional patient or determine registry eligibility.

## Reproduce the checks

Use Python 3.12 from the checkout root. The optional probes extra contains
pydicom and NumPy. After setup the commands run offline.

```sh
uv sync --frozen --extra probes
(cd fixtures/imaging/v1 && shasum -a 256 -c SHA256SUMS)
uv run --no-sync python -m clinical_evidence.demos.imaging_demo
uv run --no-sync pytest -q tests/test_imaging*.py
```

The synthetic run should report 14 passes, comprising five measurement cases,
four reviews, three verified transformations and two blocked studies. The
local comparison test skips unless you supply the [Day 1 pair](setup-and-provenance.md#inputs-and-provenance).
To include that test and inspect only the local aggregate, run

```sh
TEST_DICOM_DIR="$PWD/.local" uv run --no-sync pytest -q tests/test_imaging*.py
uv run --no-sync python -m clinical_evidence.demos.imaging_demo --local .local
```

Use only the trusted, previously selected archives. The reader opens DICOM
members in memory, caps each archive's DICOM payload at 64 MiB, accepts at
most 256 CT files and one SEG, and limits the decoded SEG to 128 MiB.
It checks the declared total before opening members, bounds each read to the
declared length plus one byte and rejects a length mismatch. This assumes
trusted archives and does not sandbox decompression. It writes no images,
crosswalks, clinical facts or patient records.

## 1. Freeze the answer before building the adapter

Start with the [recipe](../fixtures/imaging/v1/inputs.json),
[hand calculations](../fixtures/imaging/v1/answers.json) and
[protocol](../fixtures/imaging/v1/protocol.md). The runner pins the manifest,
checks the bytes, and makes all predictions before parsing the answers.
The [renderer](../src/clinical_evidence/demos/imaging_fixture.py) makes small
Part 10 objects for the supported fields. They are incomplete clinical IODs.
These public regression cases cannot estimate performance on unseen data.

| Cases | What a correct implementation does |
|---|---|
| I01–I04 | Finds the same 14 voxels after input reversal, oblique rotation or a change to nominal thickness. |
| I05 | Keeps both individual sizes and counts the shared location once. The union falls from 0.042 to 0.039 mL. |
| I06–I09 | Withholds the entire result for a missing CT reference, duplicate segment on a plane, rotated SEG grid or irregular spacing. |
| I10–I12 | Reopens clean synthetic files, checks metadata and all references, and recovers the same measurements even with zero OCR hits. |
| I13–I14 | Blocks a mask extending into annotated anatomy and an identifier reintroduced after writing. |

## 2. Establish what every frame means

Follow [geometry and measure](../src/clinical_evidence/modalities/imaging.py). First check
patient and issuer within the supplied pair, study, distinct series, frame of
reference, SOP classes, instance IDs and file meta. This checks internal
consistency only. Cross-source patient matching still needs a trusted crosswalk.

For a [DICOM image plane](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_C.7.6.2.html),
take the row and column directions from ImageOrientationPatient. Check unit
length and orthogonality, then normalize their cross product. Project each
ImagePositionPatient onto that normal and sort by the projection. On an
oblique scan, the change in patient Z alone can understate the distance.
Use the median adjacent center distance only after validating every gap.
Nominal SliceThickness can differ from center spacing.

Require positive finite spacing, shared orientation and pixel measures,
matching dimensions and no lateral drift. Direction and in-plane spacing
agreement use absolute tolerances of 1e-6 and 1e-6 mm respectively. Position
uses 0.001 mm per axis, gap agreement uses 0.001 mm, and relative tolerance
is zero. A regular but systematically subsampled stack may still look regular
without an independent acquisition manifest.

Each frame must reference one known CT instance in the declared series
and one defined segment. The frame's physical position must match that CT.
The key is (segment number, sorted CT plane). Multiple segments can share a
plane, but a repeated key blocks measurement. A sparse SEG can omit planes.
This path supports native Explicit VR Little Endian, single-frame 16-bit CT
and aligned binary SEG. Unsupported layouts, fractional masks, inconsistent
grids and unknown labels go to review. No resampling is attempted.

## 3. Count distinct tumor coordinates

Decode the [continuous one-bit stream](https://dicom.nema.org/medical/dicom/current/output/chtml/part05/chapter_8.html)
before reshaping it into frames. Use the reviewed
[TCIA collection labels](https://www.cancerimagingarchive.net/collection/colorectal-liver-metastases/)
to select individual Tumor_x segments. Exclude the liver, remnant and vessels.
A segment is the annotation unit, even if its pixels form disconnected islands.
Empty tumor segments block the result.

For each CT plane accumulate the number of tumor masks covering each pixel.
Count locations with at least one hit for the union and at least two for
overlap. This handles [overlapping segments](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_C.8.20.2.html)
without allocating a full CT volume per tumor. A declared absence of overlap
is checked across all masks. Keep full precision until display.

```text
voxel mm³ = row spacing × column spacing × center spacing
volume mL = foreground voxels × voxel mm³ / 1000
```

The selected pair has 21 CT slices, 82 SEG frames and 20 referenced CT
instances. Its voxel volume is 0.765625 × 0.765625 × 7.5 = 4.3963623046875 mm³.
The local demo reports each lesion as [segment, nonempty planes, voxels, mL].

| Segment | Nonempty planes | Voxels | Volume (mL) |
|---|---:|---:|---:|
| 5 | 1 | 101 | 0.444 |
| 6 | 3 | 416 | 1.829 |
| 7 | 5 | 3,005 | 13.211 |
| Union | | 3,522 | 15.484 |

No tumor voxels overlap in this pair. The opt-in test independently uses
pydicom's pixel decoder and a dense 3D union. Agreement checks the computation.
It says nothing about the clinical accuracy of the contours. Segment 5 is
especially sensitive to the 7.5 mm through-plane sampling. The model stores
the source handle, revision, extractor version, derived origin, grid and frame
references. Clinical dates and availability require a separate source manifest.
Data credit and acquisition details are in [Day 1](setup-and-provenance.md#inputs-and-provenance).

## 4. Verify a separate synthetic privacy boundary

The [privacy exercise](../src/clinical_evidence/privacy/imaging_privacy.py) accepts
only two exact sets of synthetic bytes, pinned with the locked pydicom writer.
It rebuilds objects from allowed fields, drops private data, nested descriptions,
icons and overlays, applies the demo's seven-day shift and replaces identifiers.
One fresh in-memory UID map per transformation keeps nested references and file
meta consistent. Class and transfer syntax UIDs keep their meaning. Repeated
runs make different UIDs. There is no persistent identity service.

The reserved six-row header contains a planted ID7 glyph. The writer physically
clears the entire band on each CT. I12 supplies no OCR detections. No OCR engine
is needed for this known layout. A mask touching any annotation blocks the pair.
The verifier reopens the bytes, independently enumerates permitted edits,
checks a one-to-one UID replacement, compares all other pixels and metadata
byte for byte, and repeats measurement. The test catches even trailing bytes.

The [DICOM confidentiality profile](https://dicom.nema.org/medical/dicom/current/output/chtml/part15/chapter_E.html)
and [Clean Pixel Data option](https://dicom.nema.org/medical/dicom/current/output/chtml/part15/sect_E.3.html)
inform this exercise. It demonstrates a narrow control without claiming
conformance. The real CTs lack BurnedInAnnotation. Their pixel safety remains
unknown. All real DICOM export stays blocked regardless of metadata flags.


## Incomplete inputs and parser diagnostics

The adapter accepts a single complete SEG. It rejects all concatenation
indicators and any functional group present both in the shared item and a
frame. Sparse frames remain valid. A structurally consistent missing frame
without a concatenation marker may be indistinguishable from an intentionally
empty plane. Source completeness still requires a trusted upstream manifest.

Pydicom can log an identifier before it emits a warning. The local reader and
synthetic verifier contain both channels through lazy decoding and remeasurement.
The guard temporarily replaces pydicom handlers, including existing child
loggers with their own handlers or disabled propagation. It retains only a
warning flag. A warning or error blocks the result. Logging and warning
settings are restored on exit. Both affect the process, so use isolated
workers and avoid concurrent logging configuration changes. The [adversarial checks](../tests/test_dicom_guard.py)
use synthetic markers and partial objects only.

```sh
uv run --no-sync pytest -q tests/test_dicom_guard.py
```

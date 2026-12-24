import json
import warnings
from pathlib import Path

import pytest

pytest.importorskip("pydicom")
pytest.importorskip("numpy")

from clinical_evidence.demos.imaging_fixture import encode, render, reopen
from clinical_evidence.modalities.imaging import ImagingReview, measure
from clinical_evidence.privacy.imaging_privacy import sanitize, verify
from clinical_evidence.privacy.privacy import Blocked

ROOT = Path(__file__).resolve().parents[1] / "fixtures/imaging/v1"


@pytest.fixture
def raw():
    return render(json.loads((ROOT / "inputs.json").read_bytes()), "baseline")


def test_first_of_two_instances_is_not_a_complete_tumor_volume(raw):
    _, seg = reopen(raw)
    seg.ConcatenationUID = "2.25.123"
    seg.InConcatenationNumber = 1
    seg.InConcatenationTotalNumber = 2
    seg.ConcatenationFrameOffsetNumber = 0
    del seg.PerFrameFunctionalGroupsSequence[2]
    seg.NumberOfFrames = 3
    seg.PixelData = seg.PixelData[:128] + seg.PixelData[192:]
    with pytest.raises(ImagingReview, match="unsupported_concatenation"):
        measure(*reopen((*raw[:-1], encode(seg))), source="synthetic", revision=1)


@pytest.mark.parametrize(
    "macro",
    [
        "SegmentIdentificationSequence",
        "PlanePositionSequence",
        "DerivationImageSequence",
    ],
)
def test_functional_groups_are_disjoint(raw, macro):
    ct, seg = reopen(raw)
    setattr(
        seg.SharedFunctionalGroupsSequence[0],
        macro,
        getattr(seg.PerFrameFunctionalGroupsSequence[0], macro),
    )
    with pytest.raises(ImagingReview, match="unsupported_layout"):
        measure(ct, seg, source="synthetic", revision=1)


def test_invalid_uid_stays_inside_verifier(raw, capsys, caplog):
    clean = sanitize(raw)
    uid = reopen(clean)[1].StudyInstanceUID.encode()
    marker = b"PRIVATE-MARKER"
    bad = tuple(blob.replace(uid, marker.ljust(len(uid), b"X")) for blob in clean)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with pytest.raises(Blocked, match="artifact_changed") as error:
            verify(raw, bad)
    out, err = capsys.readouterr()
    assert marker.decode() not in out + err + caplog.text + str(error.value) + "".join(
        str(w.message) for w in caught
    )


def test_local_decoder_warning_is_private_and_filter_restored(
    monkeypatch, caplog, tmp_path
):
    import logging

    from pydicom.misc import warn_and_log

    from clinical_evidence.demos import imaging_demo

    def corrupt(*args):
        warn_and_log("DATA-MARKER")

    monkeypatch.setattr(imaging_demo, "_members", corrupt)
    with pytest.raises(ImagingReview, match="invalid_archive"):
        imaging_demo.local(tmp_path)
    assert "DATA-MARKER" not in caplog.text
    logging.getLogger("pydicom").warning("filter restored")
    assert "filter restored" in caplog.text


@pytest.mark.parametrize("configured", [False, True])
def test_child_diagnostics_stay_private_and_logging_recovers(configured, caplog):
    import io
    import logging

    from clinical_evidence.modalities.imaging import restricted_parser

    child = logging.getLogger("pydicom.pixels.decoders.base")
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    if configured:
        child.addHandler(handler)
    try:
        with pytest.raises(ValueError, match="^parser_warning$"), restricted_parser():
            child.warning("CHILD-MARKER")
        assert "CHILD-MARKER" not in caplog.text + stream.getvalue()
        child.warning("outside")
        assert "outside" in caplog.text
        assert ("outside" in stream.getvalue()) == configured
    finally:
        child.removeHandler(handler)


def test_late_segment_parse_failure_is_redacted(raw, monkeypatch):
    from clinical_evidence.modalities import imaging

    def malformed(_):
        raise ValueError("PRIVATE-MARKER")

    monkeypatch.setattr(imaging, "_tumors", malformed)
    with pytest.raises(ImagingReview, match="^invalid_dicom$"):
        measure(*reopen(raw), source="synthetic", revision=1)


def test_archive_checks_actual_bytes_before_materializing(tmp_path, monkeypatch):
    from io import BytesIO
    from zipfile import ZipFile

    from clinical_evidence.demos import imaging_demo

    archive = tmp_path / "test.zip"
    with ZipFile(archive, "w") as out:
        out.writestr("a.dcm", b"x")

    class Oversized(BytesIO):
        def read(self, size=-1):
            assert 0 < size <= 2
            return super().read(size)

    monkeypatch.setattr(ZipFile, "open", lambda *args: Oversized(b"xx"))
    with pytest.raises(ImagingReview, match="archive_limit"):
        imaging_demo._members(archive, 1)

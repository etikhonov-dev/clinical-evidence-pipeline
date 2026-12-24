import json
import os
import zlib
from pathlib import Path

import pytest

from clinical_evidence.demos.ocr_demo import FULL
from clinical_evidence.demos.privacy_fixture import reference, scan
from clinical_evidence.extraction.clinical import Span
from clinical_evidence.modalities.alignment import PixelBox, reconstruct
from clinical_evidence.modalities.ocr import _run, read_page
from clinical_evidence.privacy.privacy import Blocked
from clinical_evidence.privacy.privacy_pdf import (
    image_pdf,
    mask,
    padded,
    pixels,
    sanitize,
    verify_pdf,
)

ROOT = Path(__file__).resolve().parents[1] / "fixtures/privacy/v1"
ROWS = json.loads((ROOT / "inputs.json").read_bytes())
GOLD = json.loads((ROOT / "answers.json").read_bytes())
ocr = pytest.mark.skipif(
    os.getenv("TEST_OCR") != "1", reason="requires Poppler and English OCR"
)


def test_mask_is_half_open_and_clips_padding():
    box = PixelBox(left=1, top=0, right=2, bottom=2)
    assert padded(box, 4, 3, 300) == PixelBox(left=0, top=0, right=4, bottom=3)
    assert mask(bytes(range(12)), 4, 3, [box]) == bytes(
        [0, 255, 2, 3, 4, 255, 6, 7, 8, 9, 10, 11]
    )
    with pytest.raises(Blocked):
        mask(b"short", 4, 3, [box])
    with pytest.raises(Blocked):
        mask(bytes(4), 1, 4, [box])
    assert (
        padded(PixelBox(left=20, top=20, right=30, bottom=30), 100, 100, 400).left
        < padded(PixelBox(left=20, top=20, right=30, bottom=30), 100, 100, 200).left
    )


@ocr
@pytest.mark.parametrize("i", [7, 8, 9])
def test_blanking_uses_drawing_geometry_even_if_ocr_misses(i):
    row = ROWS[i]["scan"]
    pdf = scan(row)
    aligned = read_page(pdf, FULL)
    if row.get("hidden"):
        assert (
            row["hidden"].encode()
            in _run("extract", ["pdftotext", "-", "-"], pdf).stdout
        )
        assert row["author"].encode() in _run("inspect", ["pdfinfo", "-"], pdf).stdout
    if row.get("omit_left_ocr"):
        aligned = reconstruct(
            aligned.page.model_copy(
                update={
                    "words": tuple(w for w in aligned.page.words if w.box.left >= 660)
                }
            )
        )
        assert row["identifier"] not in aligned.text
    result = sanitize(pdf, aligned, clinical=row["clinical"])
    assert result.reading == GOLD[i]["reading"]
    assert result.masks == (0 if i == 9 else 1)
    assert not _run("extract", ["pdftotext", "-", "-"], result.pdf).stdout.strip()
    assert b"AUTHOR-" not in result.pdf and b"HIDDEN-" not in result.pdf
    # Inspect the actual embedded pixels, independently of the rendering/OCR path.
    plane = zlib.decompress(
        result.pdf.split(b"/FlateDecode", 1)[1].split(b"stream\n", 1)[1]
    )
    assert len(plane) == 450000
    original = pixels(pdf)
    assert any(original[y * 1500 : y * 1500 + 660] != b"\xff" * 660 for y in range(300))
    for y in range(300):
        start = y * 1500
        assert plane[start : start + 660] == b"\xff" * 660
        assert plane[start + 660 : start + 1500] == original[start + 660 : start + 1500]
    assert plane == reference(row["clinical"])


@ocr
def test_fail_closed_on_drift_hidden_objects_and_tampering():
    row = ROWS[7]["scan"]
    pdf = scan(row)
    aligned = read_page(pdf, FULL)
    clinical = row["clinical"]
    clean = reference(clinical)
    dirty = bytearray(clean)
    dirty[2] = 0
    for candidate in (
        pdf,
        image_pdf(bytes(dirty)),
        image_pdf(clean) + b"%hidden",
        image_pdf(clean).replace(b"/Catalog", b"/Catalog /Names << >>"),
    ):
        with pytest.raises(Blocked):
            verify_pdf(candidate, clinical)
    for altered in (pdf + b" ", scan(dict(row, clinical="Serum CEA 98 ng/mL"))):
        with pytest.raises(Blocked):
            sanitize(altered, aligned, clinical=clinical)
    changed = scan(dict(row, clinical="Serum CEA 98 ng/mL"))
    with pytest.raises(Blocked, match="unexpected_pixels"):
        sanitize(changed, read_page(changed, FULL), clinical=clinical)
    with pytest.raises(Blocked):
        sanitize(
            pdf,
            reconstruct(aligned.page.model_copy(update={"render_warning": True})),
            clinical=clinical,
        )
    with pytest.raises(Blocked):
        sanitize(
            pdf,
            aligned,
            clinical=clinical,
            extra=(
                Span(
                    start=aligned.text.index("CEA"), end=aligned.text.index("CEA") + 3
                ),
            ),
        )
    with pytest.raises(Blocked):
        sanitize(pdf, aligned, clinical="unknown")


@ocr
def test_independent_pixel_check_catches_a_defective_writer(monkeypatch):
    from clinical_evidence.privacy import privacy_pdf

    clean = reference(ROWS[7]["scan"]["clinical"])
    dirty = image_pdf(b"\x00" + clean[1:])
    # Simulate the same defect in both calls to the serializer.
    monkeypatch.setattr(privacy_pdf, "image_pdf", lambda _: dirty)
    with pytest.raises(Blocked, match="embedded_pixels"):
        verify_pdf(dirty, ROWS[7]["scan"]["clinical"])


@ocr
@pytest.mark.parametrize(
    "old,new", [(b"360 72]", b"360 73]"), (b"/Count 1", b"/Count 2")]
)
def test_bad_page_count_or_geometry(old, new):
    pdf = scan(ROWS[7]["scan"])
    assert old in pdf
    with pytest.raises(Blocked, match="unsupported_page"):
        pixels(pdf.replace(old, new))


@ocr
def test_same_writer_cannot_leave_an_author_or_hidden_layer(monkeypatch):
    from clinical_evidence.privacy import privacy_pdf

    clean = reference(ROWS[7]["scan"]["clinical"])
    dirty = image_pdf(clean, hidden="hidden", author="author")
    monkeypatch.setattr(privacy_pdf, "image_pdf", lambda _: dirty)
    with pytest.raises(Blocked, match="unexpected_resources"):
        verify_pdf(dirty, ROWS[7]["scan"]["clinical"])

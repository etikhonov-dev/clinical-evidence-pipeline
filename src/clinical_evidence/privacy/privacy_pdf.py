"""One fixed synthetic template. Real clinical PDFs remain restricted."""

import re
import zlib
from dataclasses import dataclass, field
from hashlib import sha256
from math import ceil

from ..demos.ocr_demo import FULL
from ..demos.privacy_fixture import HEIGHT, WIDTH, image_pdf, pixels, reference
from ..extraction.clinical import Span
from ..modalities.alignment import AlignedText, PixelBox, reconstruct
from ..modalities.ocr import _run, read_page
from .privacy import Blocked, detect, merge

LEFT = 660


def padded(box: PixelBox, width: int, height: int, dpi: int) -> PixelBox:
    margin = ceil(dpi / 50)  # 0.02 inches
    return PixelBox(
        left=max(0, box.left - margin),
        top=max(0, box.top - margin),
        right=min(width, box.right + margin),
        bottom=min(height, box.bottom + margin),
    )


def mask(plane: bytes, width: int, height: int, boxes) -> bytes:
    if len(plane) != width * height:
        raise Blocked("invalid_plane")
    data = bytearray(plane)
    for box in boxes:
        if box.right > width or box.bottom > height:
            raise Blocked("invalid_box")
        for y in range(box.top, box.bottom):
            data[y * width + box.left : y * width + box.right] = b"\xff" * (
                box.right - box.left
            )
    return bytes(data)


@dataclass(frozen=True, slots=True)
class VerifiedScan:
    pdf: bytes = field(repr=False)
    reading: str = field(repr=False)
    masks: int


_FORBIDDEN = re.compile(
    rb"/(?:Info|Metadata|Annots|EmbeddedFiles|Font|Names|Prev|OpenAction|JavaScript|AcroForm|XFA)"
    rb"(?=$|[\x00\t\n\f\r ()<>\[\]{}/%])"
)


def _check_metadata(candidate):
    report = _run("inspect", ["pdfinfo", "-"], candidate)
    fields = dict(
        line.split(b":", 1) for line in report.stdout.splitlines() if b":" in line
    )
    required = {
        b"Pages": b"1",
        b"Custom Metadata": b"no",
        b"Metadata Stream": b"no",
        b"JavaScript": b"no",
        b"Form": b"none",
        b"Encrypted": b"no",
    }
    descriptive = {
        b"Title",
        b"Subject",
        b"Keywords",
        b"Author",
        b"Creator",
        b"Producer",
        b"CreationDate",
        b"ModDate",
    }
    if (
        report.stderr
        or descriptive.intersection(fields)
        or any(fields.get(k, b"").strip() != v for k, v in required.items())
    ):
        raise Blocked("unexpected_resources")


def verify_pdf(candidate: bytes, clinical: str) -> str:
    try:
        return _verify_pdf(candidate, clinical)
    except Blocked:
        raise
    except (ValueError, RuntimeError, OSError):
        raise Blocked("unverified_pdf") from None


def _verify_pdf(candidate: bytes, clinical: str) -> str:
    # Strict byte equality to a new, canonical image-only document excludes extra
    # objects, history and trailing payloads. Also inspect with external readers.
    if candidate != image_pdf(reference(clinical)):
        raise Blocked("unexpected_pdf")
    # Independent inspection of this one writer's lossless plane. A shared
    # serialization bug could otherwise corrupt both sides of the comparison.
    marker = b"/Filter /FlateDecode /Length "
    if candidate.count(marker) != 1 or candidate.count(b"/Subtype /Image") != 1:
        raise Blocked("unexpected_resources")
    length, separator, stream = candidate.split(marker, 1)[1].partition(
        b" >>\nstream\n"
    )
    if not separator or not re.fullmatch(rb"[0-9]{1,7}", length):
        raise Blocked("invalid_stream")
    size = int(length)
    if not stream[size:].startswith(b"\nendstream\nendobj\n"):
        raise Blocked("invalid_stream")
    decoder = zlib.decompressobj()
    try:
        plane = decoder.decompress(stream[:size], WIDTH * HEIGHT + 1)
    except zlib.error:
        raise Blocked("invalid_stream") from None
    if not decoder.eof or decoder.unused_data or plane != reference(clinical):
        raise Blocked("embedded_pixels")
    # The canonical writer never escapes PDF names. Exclude compressed bytes
    # from structural checks, including accidental name-shaped pixel data.
    structure = candidate[: len(candidate) - len(stream)] + stream[size:]
    if _FORBIDDEN.search(structure) or b"#" in structure:
        raise Blocked("unexpected_resources")
    _check_metadata(candidate)
    text = _run("check text", ["pdftotext", "-", "-"], candidate)
    if text.stderr or text.stdout.strip():
        raise Blocked("hidden_text")
    result = read_page(candidate, FULL, psm=7)
    if result.page.ocr_warning or result.page.render_warning or result.text != clinical:
        raise Blocked("unverified_reading")
    return result.text


def sanitize(
    pdf: bytes, aligned: AlignedText, *, clinical: str, extra: tuple[Span, ...] = ()
) -> VerifiedScan:
    try:
        return _sanitize(pdf, aligned, clinical, extra)
    except Blocked:
        raise
    except (ValueError, RuntimeError, OSError):
        raise Blocked("untrusted_alignment") from None


def _sanitize(pdf, aligned, clinical, extra):
    p = aligned.page
    if (
        p.pdf_sha256 != sha256(pdf).hexdigest()
        or (p.width, p.height, p.dpi, p.region) != (WIDTH, HEIGHT, 300, FULL)
        or p.render_warning
        or p.ocr_warning
        or reconstruct(p) != aligned
    ):
        raise Blocked("untrusted_alignment")
    spans = [r.span for r in merge(detect(aligned.text), len(aligned.text))]
    boxes = set()
    for span in (*spans, *extra):
        try:
            words = aligned.words_for(Span.model_validate(span))
        except ValueError:
            raise Blocked("invalid_interval") from None
        for word in words:
            box = padded(word.box, WIDTH, HEIGHT, p.dpi)
            if box.right > LEFT:
                raise Blocked("clinical_overlap")
            boxes.add(box)
    # The entire nonclinical region is suppressed, even without any OCR words.
    region = PixelBox(left=0, top=0, right=LEFT, bottom=HEIGHT)
    plane = mask(pixels(pdf), WIDTH, HEIGHT, [*boxes, region])
    if plane != reference(clinical):
        raise Blocked("unexpected_pixels")
    candidate = image_pdf(plane)
    return VerifiedScan(candidate, verify_pdf(candidate, clinical), len(boxes))

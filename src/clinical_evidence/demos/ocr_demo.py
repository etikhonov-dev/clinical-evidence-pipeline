"""Generate an invented raster-only lab report. DEV uses only its selected region."""

import argparse
import json
import zlib
from pathlib import Path

from clinical_evidence.evaluation.annotation import DEV_SHA, Region, encode, sha
from clinical_evidence.extraction.clinical import OCRBox
from clinical_evidence.modalities.numeric import StructuredCEA, compare_cea, verify_scan
from clinical_evidence.modalities.ocr import _run, read_page

FULL = OCRBox(page=1, left=0, top=0, right=1000, bottom=1000)
ROOT = Path.cwd()


def _stream(body, attributes=b""):
    return (
        b"<< "
        + attributes
        + b" /Length %d >>\nstream\n" % len(body)
        + body
        + b"\nendstream"
    )


def _pdf(resource, content, asset, *, info=None):
    """Fixed 5 x 1 inch synthetic fixture. No external content or file input."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 360 72] /Resources << "
        + resource
        + b" >> /Contents 4 0 R >>",
        _stream(content),
        asset,
    ]
    if info is not None:
        objects.append(info)
    size = len(objects) + 1
    pdf = b"%PDF-1.4\n"
    xref = b"xref\n0 %d\n0000000000 65535 f \n" % size
    for i, obj in enumerate(objects, 1):
        xref += b"%010d 00000 n \n" % len(pdf)
        pdf += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    return (
        pdf
        + xref
        + b"trailer\n<< /Size %d /Root 1 0 R%s >>\nstartxref\n%d\n%%%%EOF\n"
        % (size, b" /Info 6 0 R" if info is not None else b"", len(pdf))
    )


def synthetic_pdf():
    original = _pdf(
        b"/Font << /F 5 0 R >>",
        b"BT /F 14 Tf 14 29 Td (Accession LAB-234   Serum CEA   9.8 ng/mL) Tj ET",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    )
    image = _run(
        "fixture render",
        ["pdftoppm", "-singlefile", "-r", "300", "-gray", "-"],
        original,
    ).stdout
    header = b"P5\n1500 300\n255\n"
    if not image.startswith(header) or len(image) != len(header) + 450000:
        raise ValueError("unexpected synthetic raster")
    asset = _stream(
        zlib.compress(image[len(header) :]),
        b"/Type /XObject /Subtype /Image /Width 1500 /Height 300 /ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode",
    )
    return _pdf(b"/XObject << /Scan 5 0 R >>", b"q 360 0 0 72 0 0 cm /Scan Do Q", asset)


def dev_region(frozen: Path, pdf: bytes) -> OCRBox:
    """Check snapshot integrity locally. No label objects go to the pipeline."""
    snapshot = json.loads(frozen.read_bytes())
    digest = snapshot.pop("sha256")
    if sha(pdf) != DEV_SHA or digest != sha(encode(snapshot)):
        raise ValueError("changed reference or DEV input")
    (raw,) = snapshot["study"]["reports"]["DEV"]["regions"]
    region = Region.model_validate(raw)
    if region.page != 1:
        raise ValueError("unexpected DEV page")
    left, top, right, bottom = region.box
    return OCRBox(page=1, left=left, top=top, right=right, bottom=bottom)


def dev():
    pdf = (ROOT / ".local/dev.pdf").read_bytes()
    region = dev_region(ROOT / ".local/annotation-v1/frozen.json", pdf)
    for dpi in (200, 300):
        a = read_page(pdf, region, dpi=dpi)
        print(
            "DEV",
            dpi,
            "dpi",
            len(a.page.words),
            "words",
            len(a.text),
            "characters",
            "render_warning",
            a.page.render_warning,
            "ocr_warning",
            a.page.ocr_warning,
        )


def demo():
    pdf = synthetic_pdf()
    row = StructuredCEA(
        accession="LAB-234", test="Serum CEA", value="9.8", unit="ng/mL"
    )
    check = verify_scan(
        pdf,
        FULL,
        row,
        expected_sha256=sha(pdf),
        trusted_pair=True,
        document_id="synthetic-scan",
        revision=1,
        origin="synthetic",
    )
    for reading in check.readings:
        print(
            "Synthetic",
            reading.transcript.page.dpi,
            "dpi, numeric confidence",
            reading.numeric_confidence,
        )
    if check.review or check.resolved is None:
        raise SystemExit(f"Synthetic scan requires review ({check.review})")
    first = check.readings[0]
    (value,) = [
        m for m in first.linked.extraction.mentions if m.entity.kind == "MEASUREMENT"
    ]
    print(f"Agreement {check.resolved} ng/mL at [{value.span.start}, {value.span.end})")
    for word, box in zip(
        first.transcript.words_for(value.span), value.span.boxes, strict=True
    ):
        print(f"Page {box.page} pixels {word.box} normalized {box}")
    conflict = compare_cea(
        "Accession LAB-234 Serum CEA 98 ng/mL",
        row,
        trusted_pair=True,
        document_id="synthetic-injection",
        revision=1,
        origin="synthetic",
    )
    if conflict.review != "value_conflict" or conflict.resolved is not None:
        raise SystemExit("Unsafe conflict handling")
    print("Injected transcript", conflict.review, "resolved measurements 0")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dev", action="store_true", help="private DEV crop, aggregate output only"
    )
    if parser.parse_args().dev:
        try:
            dev()
        except (ValueError, TypeError, KeyError, OSError, RuntimeError):
            raise SystemExit("DEV unavailable or requires review") from None
    else:
        demo()

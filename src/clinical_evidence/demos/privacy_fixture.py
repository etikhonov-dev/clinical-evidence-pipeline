"""Drawing recipe for a single invented 5 by 1 inch lab template. No real inputs."""

import re
import zlib
from functools import lru_cache

from ..modalities.ocr import _run
from ..privacy.privacy import Blocked
from .ocr_demo import _pdf, _stream

WIDTH, HEIGHT = 1500, 300
CLINICAL = "Serum CEA 9.8 ng/mL"
FONT = b"/Font << /F << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >>"


def pixels(pdf: bytes) -> bytes:
    try:
        return _pixels(pdf)
    except Blocked:
        raise
    except (OSError, RuntimeError, ValueError):
        raise Blocked("unsupported_input") from None


def _pixels(pdf: bytes) -> bytes:
    if len(pdf) > 64 * 1024 * 1024 or not pdf.startswith(b"%PDF-"):
        raise Blocked("unsupported_input")
    info = _run("inspect", ["pdfinfo", "-"], pdf)
    if (
        info.stderr
        or not re.search(rb"(?m)^Pages:\s+1$", info.stdout)
        or not re.search(rb"(?m)^Page size:\s+360 x 72 pts\b", info.stdout)
    ):
        raise Blocked("unsupported_page")
    result = _run(
        "render",
        [
            "pdftoppm",
            "-r",
            "300",
            "-gray",
            "-singlefile",
            "-W",
            "1501",
            "-H",
            "301",
            "-",
        ],
        pdf,
    )
    header = b"P5\n1500 300\n255\n"
    if (
        result.stderr
        or not result.stdout.startswith(header)
        or len(result.stdout) != len(header) + WIDTH * HEIGHT
    ):
        raise Blocked("unsupported_render")
    return result.stdout[len(header) :]


def image_pdf(plane: bytes, *, hidden="", author="") -> bytes:
    if len(plane) != WIDTH * HEIGHT:
        raise Blocked("invalid_plane")
    asset = _stream(
        zlib.compress(plane),
        b"/Type /XObject /Subtype /Image /Width 1500 /Height 300 /ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode",
    )
    resources = b"/XObject << /Scan 5 0 R >>"
    content = b"q 360 0 0 72 0 0 cm /Scan Do Q"
    info = None
    if hidden:
        resources += b" " + FONT
        content += b" BT /F 10 Tf 3 Tr 20 55 Td (" + _literal(hidden) + b") Tj ET"
    if author:
        info = b"<< /Author (" + _literal(author) + b") >>"
    return _pdf(resources, content, asset, info=info)


def _literal(value):
    if not re.fullmatch(r"[a-zA-Z0-9. /-]{1,48}", value):
        raise Blocked("unsupported_fixture")
    return value.encode("ascii")


def scan(recipe: dict) -> bytes:
    def draw(x, value):
        return b"BT /F 14 Tf %d 29 Td (" % x + _literal(value) + b") Tj ET\n"

    content = draw(165, recipe["clinical"])
    if recipe.get("identifier"):
        content += draw(14, recipe["identifier"])
    original = _pdf(
        b"/Font << /F 5 0 R >>",
        content,
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    )
    return image_pdf(
        pixels(original),
        hidden=recipe.get("hidden", ""),
        author=recipe.get("author", ""),
    )


@lru_cache(maxsize=1)
def reference(clinical: str) -> bytes:
    # Render a separate trusted clinical-only input through the same scan generation.
    if clinical != CLINICAL:
        raise Blocked("unknown_template")
    return pixels(scan({"clinical": clinical}))

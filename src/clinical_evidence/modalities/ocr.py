"""One local PDF page at a time. Never log bytes, TSV or engine diagnostics."""

import os
import re
import subprocess
from hashlib import sha256

from ..extraction.clinical import OCRBox
from .alignment import AlignedText, OCRPage, OCRWord, PixelBox, reconstruct

MAX_EDGE = 5000
HEADER = [
    "level",
    "page_num",
    "block_num",
    "par_num",
    "line_num",
    "word_num",
    "left",
    "top",
    "width",
    "height",
    "conf",
    "text",
]


def _run(stage, cmd, data):
    try:
        return subprocess.run(
            cmd,
            input=data,
            capture_output=True,
            check=True,
            timeout=30,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        )
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError(f"{stage} failed or timed out") from None


def _render_issue(stderr: bytes):
    """Classify only recognized messages. No source attribution or safety waiver."""
    if not stderr:
        return None
    lines = stderr.splitlines()
    prefix = rb"Syntax Error(?: \(\d+\))?: "
    if all(
        re.fullmatch(prefix + rb"Missing 'endstream' or incorrect stream length", line)
        for line in lines
    ):
        return "stream_length"
    if all(re.fullmatch(prefix + rb"Bad JPEG data", line) for line in lines):
        return "image_decode"
    return "unknown"


def _crop(pgm: bytes, region: OCRBox):
    # Poppler's binary PGM. No whitespace stripping in the pixel payload.
    match = re.match(rb"P5\n([1-9]\d{0,4}) ([1-9]\d{0,4})\n255\n", pgm)
    if not match:
        raise ValueError("invalid raster header")
    width, height = map(int, match.groups())
    pixels = memoryview(pgm)[match.end() :]
    if max(width, height) > MAX_EDGE or len(pixels) != width * height:
        raise ValueError("unsupported raster dimensions or length")
    box = PixelBox.from_region(region, width, height)
    header = f"P5\n{box.right - box.left} {box.bottom - box.top}\n255\n".encode()
    data = b"".join(
        pixels[y * width + box.left : y * width + box.right]
        for y in range(box.top, box.bottom)
    )
    return width, height, box, header + data


def _words(tsv: bytes, crop: PixelBox):
    rows = iter(tsv.decode("utf-8").splitlines())
    if next(rows, "").split("\t") != HEADER:
        raise ValueError
    seen_page = False
    for line in rows:
        fields = line.split("\t")
        if len(fields) != 12 or not all(
            c.isascii() and c.isdigit() for c in fields[:10]
        ):
            raise ValueError
        level, page, block, para, row, index, x, y, w, h = map(int, fields[:10])
        confidence = float(fields[10])
        if page != 1 or level not in range(1, 6) or (not seen_page and level != 1):
            raise ValueError
        if level == 1:
            if seen_page or (x, y, w, h) != (
                0,
                0,
                crop.right - crop.left,
                crop.bottom - crop.top,
            ):
                raise ValueError
            seen_page = True
        if level != 5:
            if fields[11] or confidence != -1:
                raise ValueError
            continue
        local = PixelBox(left=x, top=y, right=x + w, bottom=y + h)
        box = crop.place(local)
        if not 0 <= confidence <= 100 or min(block, para, row, index) < 1:
            raise ValueError
        # Page segmentation can represent a divider as a blank level-5 word.
        if not fields[11].strip():
            continue
        yield OCRWord(
            text=fields[11],
            confidence=confidence,
            order=(block, para, row, index),
            box=box,
        )


def read_page(
    pdf: bytes, region: OCRBox, *, dpi: int = 300, psm: int = 6
) -> AlignedText:
    """Supply a full-page region for a supported synthetic scan, a frozen crop for pathology."""
    if not pdf.startswith(b"%PDF-") or len(pdf) > 64 * 1024 * 1024:
        raise ValueError("unsupported PDF input")
    if (
        type(dpi) is not int
        or dpi not in (100, 200, 300, 400)
        or type(psm) is not int
        or psm not in (4, 6, 7)
    ):
        raise ValueError("unsupported OCR configuration")
    region = OCRBox.model_validate(region)
    n = str(region.page)
    # Render one extra pixel at the cap to detect truncation instead of normalizing a partial page.
    limit = str(MAX_EDGE + 1)
    rendered = _run(
        "render",
        [
            "pdftoppm",
            "-f",
            n,
            "-l",
            n,
            "-singlefile",
            "-gray",
            "-r",
            str(dpi),
            "-W",
            limit,
            "-H",
            limit,
            "-",
        ],
        pdf,
    )
    width, height, crop, payload = _crop(rendered.stdout, region)
    result = _run(
        "OCR",
        [
            "tesseract",
            "stdin",
            "stdout",
            "-l",
            "eng",
            "--dpi",
            str(dpi),
            "--psm",
            str(psm),
            "tsv",
        ],
        payload,
    )
    try:
        page = OCRPage(
            page=region.page,
            width=width,
            height=height,
            dpi=dpi,
            words=tuple(_words(result.stdout, crop)),
            render_warning=bool(rendered.stderr),
            render_issue=_render_issue(rendered.stderr),
            ocr_warning=bool(result.stderr),
            pdf_sha256=sha256(pdf).hexdigest(),
            region=region,
            psm=psm,
        )
    except ValueError:
        raise ValueError("empty or invalid OCR output") from None
    return reconstruct(page)

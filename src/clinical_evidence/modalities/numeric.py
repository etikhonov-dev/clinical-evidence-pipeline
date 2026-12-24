"""Conservative agreement for one explicit serum CEA row in a trusted pair."""

import re
from dataclasses import dataclass, field
from decimal import Decimal
from hashlib import sha256
from itertools import pairwise

from pydantic import Field

from ..extraction.clinical import OCRBox, Record
from ..extraction.relations import LinkResult
from .alignment import AlignedText, extract_page, extract_transcript
from .ocr import read_page


class StructuredCEA(Record):
    accession: str = Field(repr=False, pattern=r"^[A-Za-z0-9][A-Za-z0-9-]{0,63}$")
    test: str = Field(repr=False)
    value: str = Field(repr=False, pattern=r"^[0-9]+(\.[0-9]+)?$", max_length=64)
    unit: str = Field(repr=False)


@dataclass(frozen=True, slots=True)
class Comparison:
    structured: StructuredCEA = field(repr=False)
    linked: LinkResult = field(repr=False)
    observed: Decimal | None = field(repr=False)
    review: str | None
    numeric_confidence: float | None
    transcript: AlignedText | str = field(repr=False)

    @property
    def resolved(self):
        return None if self.review else self.observed


_HEADER = re.compile(r"Accession[ \t]+([A-Za-z0-9][A-Za-z0-9-]{0,63})[ \t]+")
_TEST = re.compile(r"Serum[ \t]+CEA[ \t]+")
_VALUE = re.compile(r"[0-9]+(?:\.[0-9]+)?(?=[ \t]|$)")


def _screen(text, row, trusted_pair, graph):
    header = _HEADER.match(text)
    if (
        trusted_pair is not True
        or not header
        or header[1] != row.accession
        or len(re.findall(r"\bAccession\b", text, re.IGNORECASE)) != 1
    ):
        return "identity_conflict"
    test = _TEST.match(text, header.end())
    if not test or row.test != "Serum CEA" or "\n" in text or "\r" in text:
        return "ambiguous_link"
    value = _VALUE.match(text, test.end())
    if not value:
        return "unreadable_value"
    suffix = text[value.end() :].strip(" \t")
    if suffix.startswith((".", ",")) or re.match(r"(?:[^\w]+\s*)?[0-9]", suffix):
        return "unreadable_value"
    if re.match(r"ng/m[Ll]\s+", suffix):
        return "ambiguous_link"
    if row.unit != "ng/mL" or suffix not in ("ng/mL", "ng/ml"):
        return "unknown_unit"
    links = [r for f in graph.facts for r in f.relations if r.kind == "HAS_RESULT"]
    if graph.reviews or len(links) != 1 or len(graph.facts) != 2:
        return "ambiguous_link"
    for fact in graph.facts:
        a = fact.assertion
        if (a.polarity, a.certainty, a.temporality, a.experiencer) != (
            "positive",
            "definite",
            "current",
            "patient",
        ):
            return "ambiguous_link"
        if any(c.start < header.end() for c in a.cues):
            return "ambiguous_link"
    if any(m.span.start < header.end() for m in graph.mentions):
        return "ambiguous_link"
    target = next(m for m in graph.mentions if m.id == links[0].target)
    if (
        target.span.start != value.start()
        or target.entity.unit != "ng/mL"
        or target.entity.value != Decimal(value[0])
    ):
        return "ambiguous_link"
    if target.entity.value != Decimal(row.value):
        return "value_conflict"
    return None


def compare_cea(
    transcript: AlignedText | str,
    structured: StructuredCEA,
    *,
    trusted_pair: bool,
    document_id: str,
    revision: int,
    origin: str,
    model=None,
) -> Comparison:
    """The caller establishes patient, issuer, collection and revision compatibility first."""
    structured = StructuredCEA.model_validate(structured)
    scan = isinstance(transcript, AlignedText)
    text = transcript.text if scan else transcript
    header = _HEADER.match(text)
    # A transport identifier is never clinical evidence. Keep offsets identical
    # for the model, rules and later lookup against the original OCR words.
    start = header.end() if header else 0
    run = extract_page if scan else extract_transcript
    linked = run(
        transcript,
        skip_prefix=start,
        document_id=document_id,
        revision=revision,
        origin=origin,
        kind="ocr",
        model=model,
    )
    graph = linked.extraction
    review = _screen(text, structured, trusted_pair, graph)
    if scan and not review:
        # A Tesseract line ID alone cannot rule out interleaved rows or columns.
        boxes = [w.box for w in transcript.page.words]
        if max(b.top for b in boxes) >= min(b.bottom for b in boxes) or any(
            a.right > b.left for a, b in pairwise(boxes)
        ):
            review = "ambiguous_link"
    measurements = [m for m in graph.mentions if m.entity.kind == "MEASUREMENT"]
    observed = confidence = None
    if len(measurements) == 1:
        measurement = measurements[0]
        observed = measurement.entity.value
        if scan:
            confidence = transcript.words_for(measurement.span)[0].confidence
    if (
        scan
        and not review
        and (transcript.page.render_warning or transcript.page.ocr_warning)
    ):
        review = "document_warning"
    return Comparison(structured, linked, observed, review, confidence, transcript)


@dataclass(frozen=True, slots=True)
class ScanCheck:
    readings: tuple[Comparison, ...] = field(repr=False)
    review: str | None
    retry_failed: bool = False

    @property
    def resolved(self):
        return None if self.review else self.readings[0].resolved


def verify_scan(
    pdf: bytes,
    region: OCRBox,
    structured: StructuredCEA,
    *,
    expected_sha256: str,
    trusted_pair: bool,
    document_id: str,
    revision: int,
    origin: str,
    model=None,
) -> ScanCheck:
    """One bounded alternate render. A conflict survives a successful reread."""
    if sha256(pdf).hexdigest() != expected_sha256:
        raise ValueError("PDF revision checksum mismatch")

    def compare(page):
        return compare_cea(
            page,
            structured,
            trusted_pair=trusted_pair,
            document_id=document_id,
            revision=revision,
            origin=origin,
            model=model,
        )

    first = compare(read_page(pdf, region, dpi=300))
    weak = first.numeric_confidence is not None and first.numeric_confidence < 80
    if first.review not in ("value_conflict", "unreadable_value") and (
        first.review or not weak
    ):
        return ScanCheck((first,), first.review)
    try:
        retry = read_page(pdf, region, dpi=400)
    except (ValueError, RuntimeError):
        return ScanCheck((first,), first.review or "retry_failed", retry_failed=True)
    second = compare(retry)
    review = first.review or second.review
    if second.review == "identity_conflict":
        review = second.review
    return ScanCheck((first, second), review)

"""Private, page-local OCR evidence. All rectangles and text ranges are half-open."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from typing import Annotated, Literal, Self

from pydantic import Field, field_validator, model_validator

from ..extraction.clinical import OCRBox, Record, Span

Positive = Annotated[int, Field(gt=0)]


class PixelBox(Record):
    left: int = Field(ge=0)
    top: int = Field(ge=0)
    right: Positive
    bottom: Positive

    @model_validator(mode="after")
    def area(self) -> Self:
        if self.left >= self.right or self.top >= self.bottom:
            raise ValueError("empty pixel rectangle")
        return self

    @classmethod
    def from_region(cls, box: OCRBox, width: int, height: int) -> Self:
        return cls(
            left=box.left * width // 1000,
            top=box.top * height // 1000,
            right=(box.right * width + 999) // 1000,
            bottom=(box.bottom * height + 999) // 1000,
        )

    def place(self, local: "PixelBox") -> "PixelBox":
        if (
            self.left + local.right > self.right
            or self.top + local.bottom > self.bottom
        ):
            raise ValueError("word outside crop")
        return PixelBox(
            left=self.left + local.left,
            top=self.top + local.top,
            right=self.left + local.right,
            bottom=self.top + local.bottom,
        )

    def normalized(self, page: int, width: int, height: int) -> OCRBox:
        if self.right > width or self.bottom > height:
            raise ValueError("word outside page")
        return OCRBox(
            page=page,
            left=self.left * 1000 // width,
            top=self.top * 1000 // height,
            right=(self.right * 1000 + width - 1) // width,
            bottom=(self.bottom * 1000 + height - 1) // height,
        )


class OCRWord(Record):
    text: str = Field(repr=False, min_length=1)
    confidence: float = Field(ge=0, le=100, allow_inf_nan=False)
    order: tuple[Positive, Positive, Positive, Positive]
    box: PixelBox

    @field_validator("text")
    @classmethod
    def token(cls, value):
        if not value.isprintable() or any(c.isspace() for c in value):
            raise ValueError("invalid OCR token")
        return value


class OCRPage(Record):
    page: Positive
    width: Positive
    height: Positive
    dpi: Positive
    words: tuple[OCRWord, ...] = Field(min_length=1, repr=False)
    render_warning: bool = False
    render_issue: Literal["stream_length", "image_decode", "unknown"] | None = None
    ocr_warning: bool = False
    pdf_sha256: str | None = Field(default=None, repr=False, pattern=r"^[a-f0-9]{64}$")
    region: OCRBox | None = None
    psm: Positive | None = None

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.render_issue and not self.render_warning:
            raise ValueError("unflagged render warning")
        crop = None
        if self.region:
            if self.region.page != self.page:
                raise ValueError("region and page disagree")
            crop = PixelBox.from_region(self.region, self.width, self.height)
        previous = None
        for word in self.words:
            if crop and not (
                crop.left <= word.box.left
                and word.box.right <= crop.right
                and crop.top <= word.box.top
                and word.box.bottom <= crop.bottom
            ):
                raise ValueError("word outside selected region")
            if word.box.right > self.width or word.box.bottom > self.height:
                raise ValueError("word outside rendered page")
            if previous and word.order <= previous:
                raise ValueError("invalid OCR reading order")
            previous = word.order
        return self


@dataclass(frozen=True, slots=True)
class AlignedText:
    page: OCRPage
    text: str = field(repr=False)
    starts: tuple[int, ...] = field(repr=False)
    ends: tuple[int, ...] = field(repr=False)

    def words_for(self, span: Span) -> tuple[OCRWord, ...]:
        if span.end > len(self.text):
            raise ValueError("span outside transcript")
        words = self.page.words[
            bisect_right(self.ends, span.start) : bisect_left(self.starts, span.end)
        ]
        if not words:
            raise ValueError("no word covers span")
        return words

    def locate(self, span: Span) -> Span:
        p = self.page
        boxes = tuple(
            w.box.normalized(p.page, p.width, p.height) for w in self.words_for(span)
        )
        if span.boxes and span.boxes != boxes:
            raise ValueError("inconsistent source coordinates")
        return Span(start=span.start, end=span.end, boxes=boxes)


def reconstruct(page: OCRPage) -> AlignedText:
    """Preserve engine order. Never search the transcript for a repeated value."""
    page = OCRPage.model_validate(page)
    chunks, starts, ends = [], [], []
    pos = 0
    prev = None
    for word in page.words:
        if prev:
            if word.order[:2] != prev[:2]:
                sep = "\n\n"
            elif word.order[:3] != prev[:3]:
                sep = "\n"
            else:
                sep = " "
            chunks.append(sep)
            pos += len(sep)
        starts.append(pos)
        chunks.append(word.text)
        pos += len(word.text)
        ends.append(pos)
        prev = word.order
    return AlignedText(page, "".join(chunks), tuple(starts), tuple(ends))


def extract_transcript(
    text: str,
    *,
    document_id: str,
    revision: int,
    origin: str,
    kind: str,
    model=None,
    skip_prefix: int = 0,
):
    """Same NLP path for an injected transcript and an actual scan."""
    from ..extraction.assertion import detect_assertions
    from ..extraction.clinical import Source
    from ..extraction.relations import link
    from ..extraction.rules import recognize

    if kind not in ("pathology", "ocr"):
        raise ValueError("unsupported OCR source")
    if not 0 <= skip_prefix <= len(text):
        raise ValueError("invalid prefix")
    # Keep offsets identical when excluding transport fields from clinical NLP.
    if skip_prefix:
        text = " " * skip_prefix + text[skip_prefix:]
    source = Source(
        document_id=document_id,
        revision=revision,
        origin=origin,
        kind=kind,
        text_length=len(text),
        extractor_version="ocr-rules-v1" if model is None else "ocr-hybrid-v1",
    )
    if model is None:
        recognized = recognize(text, source, ocr=True)
    else:
        from ..extraction.hybrid import recognize_hybrid

        recognized = recognize_hybrid(text, source, model, ocr=True).recognition
    return link(text, detect_assertions(text, source, recognized))


def extract_page(
    aligned: AlignedText,
    *,
    document_id: str,
    revision: int,
    origin: str,
    kind: str,
    model=None,
    skip_prefix: int = 0,
):
    """Run from one immutable transcript and attach boxes only after resolution."""
    from dataclasses import replace

    from ..extraction.clinical import ExtractionResult

    if aligned != reconstruct(aligned.page):
        raise ValueError("transcript or offsets do not match page")
    result = extract_transcript(
        aligned.text,
        document_id=document_id,
        revision=revision,
        origin=origin,
        kind=kind,
        model=model,
        skip_prefix=skip_prefix,
    )
    graph = result.extraction

    def positioned(item):
        return item.model_copy(update={"cues": tuple(map(aligned.locate, item.cues))})

    mentions = tuple(
        m.model_copy(update={"span": aligned.locate(m.span)}) for m in graph.mentions
    )
    facts = tuple(
        f.model_copy(
            update={
                "assertion": positioned(f.assertion),
                "relations": tuple(map(positioned, f.relations)),
            }
        )
        for f in graph.facts
    )
    # Revalidate the entire graph, including every copied nested record.
    extraction = ExtractionResult(
        source=graph.source, mentions=mentions, facts=facts, reviews=graph.reviews
    )
    trace = tuple(
        replace(
            t, candidate=replace(t.candidate, relation=positioned(t.candidate.relation))
        )
        for t in result.trace
    )
    return replace(result, extraction=extraction, trace=trace)

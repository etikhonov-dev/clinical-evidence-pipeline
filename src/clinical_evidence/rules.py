"""Local mention detection. Text and intermediate tokens stay restricted."""

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from itertools import chain
from typing import Literal

from . import lexicon
from .clinical import (
    Anatomy,
    Entity,
    Key,
    Measurement,
    Mention,
    Procedure,
    Record,
    Review,
    Source,
    Span,
    Specimen,
    Temporal,
)


@dataclass(frozen=True, slots=True)
class Token:
    key: str = field(repr=False)
    start: int
    end: int


def tokenize(text: str) -> tuple[Token, ...]:
    """Only fold lookup keys. Word boundaries and offsets belong to the source."""
    return tuple(
        Token(m[0].casefold(), m.start(), m.end())
        for m in re.finditer(r"\w+|[^\w\s]", text)
    )


class Candidate(Record):
    span: Span
    entity: Entity
    detector: Key


# One soft wrap is allowed inside a flexure name. Keep the original offsets.
_FLEXURE_GAP = (
    r"(?:[ \t\u00a0]*[-‐‑–—][ \t\u00a0]*(?:\r?\n[ \t]*)?"
    r"|[ \t\u00a0]*\r?\n[ \t]*|[ \t\u00a0]+)"
)
_FLEXURE_SUFFIX = re.compile(rf"{_FLEXURE_GAP}flexure\b", re.IGNORECASE)
# Unknown punctuation or a paragraph break cannot establish a bowel site,
# but still precludes treating the adjective alone as a liver site.
FLEXURE_CONTEXT = re.compile(r"\W+flexure\b", re.IGNORECASE)


def dictionary(
    text: str, tokens: tuple[Token, ...], *, ocr: bool
) -> Iterator[Candidate]:
    """Try every phrase start. Leave nested hits for the shared resolver."""
    i = 0
    while i < len(tokens):
        first = tokens[i]
        if first.key in {"hepatic", "splenic"} and (
            suffix := _FLEXURE_SUFFIX.match(text, first.end)
        ):
            yield Candidate(
                span=Span(start=first.start, end=suffix.end()),
                entity=lexicon.ALIASES[first.key, "flexure"],
                detector=lexicon.VERSION,
            )
            i += 1
            continue
        if first.key == "hepatic" and FLEXURE_CONTEXT.match(text, first.end):
            i += 1
            continue
        if ocr and i + 2 < len(tokens):
            last = tokens[i + 2]
            gap = text[first.end : last.start]
            if re.fullmatch(r"[-‐]\r?\n[ \t]*", gap):
                joined = lexicon.ALIASES.get((first.key + last.key,))
                if joined:
                    yield Candidate(
                        span=Span(start=first.start, end=last.end),
                        entity=joined,
                        detector="dictionary-join-v1",
                    )
                    i += 3
                    continue
        keys = []
        for j in range(i, min(i + lexicon.MAX_WORDS, len(tokens))):
            token = tokens[j]
            if j > i and not re.fullmatch(
                r"[ \t\u00a0]+", text[tokens[j - 1].end : token.start]
            ):
                break
            keys.append(token.key)
            if entity := lexicon.ALIASES.get(tuple(keys)):
                yield Candidate(
                    span=Span(start=first.start, end=token.end),
                    entity=entity,
                    detector=lexicon.VERSION,
                )
        i += 1


# Only scalar sizes and CEA values are representable. Never recover the tail of
# a range, an inequality, a damaged decimal or a multi-dimensional expression.
_H = r"[ \t\u00a0]"
_UNIT = rf"(?:mm|cm|ng{_H}*/{_H}*m[Ll])"
_NUMBER = re.compile(
    rf"(?<![\w.,])(?:(?i:CEA)(?:{_H}*[:=]{_H}*|{_H}+))?"
    r"(?P<number>[0-9]+(?:\.[0-9]+)?)(?![0-9]|[.,][0-9])"
    rf"(?:{_H}*(?P<unit>{_UNIT})\b)?"
)
_UNSUPPORTED_PREFIX = re.compile(
    rf"(?:[<>≤≥±+−–—×/~≈-]|\bx|\d(?:\s*{_UNIT})?\s*(?:x|to|by))\s*\Z", re.IGNORECASE
)
_DAMAGED_PREFIX = re.compile(rf"(?<![\w/.-])(?:\d+{_H}*[.,]\s*|\d{_H}+)\Z")
_SEPARATE_NUMBER = re.compile(
    rf"(?:\b(?:19|20)\d{{2}}[.,]\s*|\b(?:series|lesion|image|slice){_H}+\d+){_H}*\Z",
    re.IGNORECASE | re.MULTILINE,
)
_LIST_MARKER = re.compile(rf"^{_H}*\d+\.{_H}+\Z", re.MULTILINE)
_DIMENSION_SUFFIX = re.compile(r"\s*(?:[±−–—×/-]|(?:x|to|by)\b)\s*\d", re.IGNORECASE)
_BROKEN_NUMBER = re.compile(r"\s*(?:[.,]\s*)?\d")
_COMPOUND_UNIT = re.compile(rf"{_H}*[/^²³]")
_DATE = re.compile(
    rf"(?<![\w/.-])(?:19|20)[0-9]{{2}}(?:-[0-9]{{2}}-[0-9]{{2}})?(?![\w/-]|\.\d|{_H}*{_UNIT}\b)"
)
_NON_YEAR = re.compile(rf"(?:[<>≤≥±~≈]|\bCEA{_H}*[:=]?){_H}*\Z", re.IGNORECASE)
_SEGMENT = re.compile(
    r"\b(?:segment[ \t]+([IVX]+)[ \t]+(?:of[ \t]+(?:the[ \t]+)?)?(?:liver|hepatic)"
    r"|(?:liver|hepatic)[ \t]+segment[ \t]+([IVX]+))\b",
    re.IGNORECASE,
)


def _values(text: str) -> Iterator[Candidate]:
    for m in _NUMBER.finditer(text):
        start = m.start("number")
        unit = m["unit"]
        if not unit and start == m.start():
            continue
        if (
            not unit
            and m.end() < len(text)
            and (text[m.end()].isalnum() or text[m.end()] == "_")
        ):
            continue
        if _DIMENSION_SUFFIX.match(text, m.end()) or (
            not unit and _BROKEN_NUMBER.match(text, m.end())
        ):
            continue
        # Bound the lookbehind work even for documents with many measurements.
        before = start
        while before and text[before - 1].isspace():
            before -= 1
        left = max(0, before - 64)
        if _UNSUPPORTED_PREFIX.search(text, left, start):
            continue
        if (
            _DAMAGED_PREFIX.search(text, left, start)
            and not _SEPARATE_NUMBER.search(text, left, start)
            and not (
                unit
                and not re.fullmatch(r"(?:19|20)\d{2}", m["number"])
                and _LIST_MARKER.search(text, left, start)
            )
        ):
            continue
        if _COMPOUND_UNIT.match(text, m.end()) or (
            not unit and re.match(rf"{_H}*{_UNIT}", text[m.end() : m.end() + 64])
        ):
            continue
        if unit and unit.startswith("ng"):
            unit = "ng/mL"
        yield Candidate(
            span=Span(start=start, end=m.end()),
            entity=Measurement(value=Decimal(m["number"]), unit=unit),
            detector="scalar-v1",
        )


_LIVER_SITE = (
    r"(?:liver|hepatic)[ \t]+segment[ \t]+(?:VIII|VII|VI|IV|V|III|II|I)"
    r"|(?:right|left)[ \t]+lobe[ \t]+of[ \t]+(?:the[ \t]+)?(?:liver|hepatic)"
    rf"|liver|hepatic(?!{FLEXURE_CONTEXT.pattern})"
)
_BOWEL_SITE = (
    r"(?:ascending|descending|transverse|right|left|distal|proximal)[ \t]+colon"
    rf"|(?:hepatic|splenic){_FLEXURE_GAP}flexure"
    r"|rectosigmoid(?:[ \t]+junction)?"
    r"|sigmoid(?:[ \t]+|[-‐‑])colon|sigmoid|cecum|caecum|ileocecal"
    r"|colon|rectum|colorectal|bowel"
)
# Benign colorectal surgical attachments never establish a bowel specimen alone;
# they are permitted only when coordinated with an explicit bowel subsite.
_BOWEL_ATTACH = (
    r"(?:terminal[ \t]+|distal[ \t]+)?ileum|appendix|mesentery|mesocolon"
    r"|pericolic[ \t]+fat|omentum"
)
_BOWEL_ITEM = rf"(?:{_BOWEL_SITE}|{_BOWEL_ATTACH})"
_BOWEL_JOIN = (
    r"(?:,[ \t]+(?:and[ \t]+)?|[ \t]+and[ \t]+|[ \t]+with[ \t]+(?:attached[ \t]+)?)"
)
_BOWEL_GROUP = (
    rf"(?:(?:{_BOWEL_ATTACH}){_BOWEL_JOIN}){{0,3}}"
    rf"(?:{_BOWEL_SITE})"
    rf"(?:{_BOWEL_JOIN}{_BOWEL_ITEM}){{0,4}}"
)
_OTHER_SITE = r"lymph(?:[ \t]+|[-‐‑])nodes?|nodes?|margins?"
_SITE = rf"(?:{_LIVER_SITE}|{_BOWEL_SITE}|{_OTHER_SITE})"
# Use the same boundary grammar for both ownership and mention detection. Keep the
# printed punctuation in the source span, including the opening parenthesis.
_MARKER = re.compile(
    r"(?m)(?:^[ \t]*|(?P<inline>(?<=[.;])[ \t]+))"
    r"(?P<label>(?P<wrapped>\()?(?P<part>[A-Za-z]|\d+|\?)"
    r"(?(wrapped)\)|(?:[.):]|[ \t]+-[ \t]+|\?[.):]?)))"
    r"[ \t]*(?![\d.])"
)
_VALID_PART = re.compile(r"[A-Z]|[1-9]|1[0-9]|2[0-6]")
_TISSUE = re.compile(
    rf"(?:(?P<bowel>{_BOWEL_GROUP})|(?P<liver>{_LIVER_SITE})|(?P<other>{_OTHER_SITE}))\b",
    re.IGNORECASE,
)
_COMMON_PROC = (
    r"(?:(?:core(?:[ \t]+needle)?|needle|wedge|excisional)[ \t]+)?"
    r"(?:biopsy|resection|excision)"
)
_BOWEL_MOD = (
    r"(?:(?:extended[ \t]+)?(?:right|left)|subtotal|total|transverse|partial|segmental)"
)
_STANDALONE_BOWEL_PROC = (
    rf"(?:(?:{_BOWEL_MOD}[ \t]+)?(?:hemi)?colectomy"
    r"|(?:(?:ultra)?low[ \t]+)?anterior[ \t]+resection"
    r"|abdominoperineal[ \t]+resection"
    r"|(?:total[ \t]+)?proctocolectomy|proctectomy|sigmoidectomy|ileocolectomy)"
)
_BOWEL_PROC = rf"(?:{_STANDALONE_BOWEL_PROC}|polypectomy|(?:transanal[ \t]+|local[ \t]+)?excision)"
_LIVER_MOD = r"(?:(?:extended[ \t]+)?(?:right|left)|partial|central)"
_STANDALONE_LIVER_PROC = (
    rf"(?:(?:{_LIVER_MOD}[ \t]+)?(?:hepatic[ \t]+)?hepatectomy"
    rf"|(?:{_LIVER_MOD}[ \t]+)?hepatic[ \t]+(?:lobectomy|segmentectomy|"
    r"bisegmentectomy|trisegmentectomy|sectionectomy|wedge[ \t]+resection))"
)
_LIVER_PROC = (
    rf"(?:{_STANDALONE_LIVER_PROC}"
    rf"|(?:{_LIVER_MOD}[ \t]+)?(?:hepatic[ \t]+)?(?:lobectomy|segmentectomy|"
    r"bisegmentectomy|trisegmentectomy|sectionectomy|metastasectomy)"
    r"|wedge[ \t]+resection)"
)
_BOWEL_WITH_SITE_PROC = rf"(?:{_BOWEL_PROC}|{_COMMON_PROC})"
_LIVER_WITH_SITE_PROC = rf"(?:{_LIVER_PROC}|{_COMMON_PROC})"
_ANY_PROC = rf"(?:{_BOWEL_PROC}|{_LIVER_PROC}|{_COMMON_PROC})"
_PROCEDURE_LEAD = re.compile(
    rf"(?:{_ANY_PROC}|\w+[ \t]+{_COMMON_PROC})\b", re.IGNORECASE
)
# Permit one wrapped line between tissue and procedure, never a paragraph.
_GAP = r"(?:[ \t]+|[ \t]*\r?\n[ \t]*)"
_SPECIMEN_SUFFIX = r"(?:[ \t]+specimen)?"
_HEADER = re.compile(
    rf"(?:the[ \t]+)?(?:"
    rf"(?P<bowel_first>{_BOWEL_GROUP}),?{_GAP}{_BOWEL_WITH_SITE_PROC}"
    rf"|{_BOWEL_WITH_SITE_PROC}[ \t]+of[ \t]+(?:the[ \t]+)?(?P<bowel_last>{_BOWEL_GROUP})"
    rf"|(?P<liver_first>{_LIVER_SITE}),?{_GAP}{_LIVER_WITH_SITE_PROC}"
    rf"|{_LIVER_WITH_SITE_PROC}[ \t]+of[ \t]+(?:the[ \t]+)?(?P<liver_last>{_LIVER_SITE})"
    rf"|(?P<other_first>{_OTHER_SITE}),?{_GAP}{_COMMON_PROC}"
    rf"|{_COMMON_PROC}[ \t]+of[ \t]+(?:the[ \t]+)?(?P<other_last>{_OTHER_SITE})"
    rf"|(?P<bowel_proc>{_STANDALONE_BOWEL_PROC})"
    rf"|(?P<liver_proc>{_STANDALONE_LIVER_PROC})"
    rf"){_SPECIMEN_SUFFIX}"
    r"\b(?=[ \t]*(?:[:.;]|\r?$|(?:shows|demonstrates|reveals)\b"
    r"|(?:negative|positive|suspicious)[ \t]+for\b))",
    re.IGNORECASE | re.MULTILINE,
)
# A marked part can stand on its own. Do not recover a truncated prefix
# of a multi-site header or a rejected/mismatched procedure phrase.
_INCOMPLETE = re.compile(
    rf"[ \t]*(?:,[ \t]*)?(?:and\b|or\b|[/&]|{_ANY_PROC}\b|\w+ectomy\b"
    rf"|(?:{_SITE})\b(?![ \t]+(?:clear|negative|positive|involved|uninvolved)\b))",
    re.IGNORECASE,
)


def _headers(text):
    for line in re.finditer(r"(?m)^[ \t]*(?=\S)", text):
        if header := _HEADER.match(text, line.end()):
            yield header


def _markers(text):
    for marker in _MARKER.finditer(text):
        if text[marker.start("label") : marker.start("label") + 4].casefold() in {
            "e.g.",
            "i.e.",
        }:
            continue
        # Inline list numbers need evidence of a specimen heading.
        if (
            marker["inline"]
            and marker["part"].isdigit()
            and not (
                _HEADER.match(text, marker.end())
                or _TISSUE.match(text, marker.end())
                or _PROCEDURE_LEAD.match(text, marker.end())
            )
        ):
            continue
        yield marker


def part_boundaries(text: str) -> set[int]:
    """A fresh header ends the previous part even if no new owner is accepted."""
    markers = tuple(_markers(text))
    boundaries = {m.start("label") for m in markers}
    boundaries.update(h.start() for h in _headers(text))
    # A missing line break can also hide an unmarked procedure. Do not
    # split between the part label and its own tissue.
    bodies = {m.end() for m in markers}
    for gap in re.finditer(r"(?<=[.;])[ \t]+", text):
        if gap.end() not in bodies and _HEADER.match(text, gap.end()):
            boundaries.add(gap.end())
    return boundaries


def _specimens(text: str) -> Iterator[Candidate]:
    """The caller supplies the selected pathology diagnosis section only."""
    markers = tuple(_markers(text))
    if markers:
        for marker in markers:
            part = marker["part"].upper()
            if "?" in marker["label"] or not _VALID_PART.fullmatch(part):
                continue
            start = marker.start("label")
            header = _HEADER.match(text, marker.end())
            if header:
                yield _from_header(start, header, part)
            elif (site := _TISSUE.match(text, marker.end())) and not _INCOMPLETE.match(
                text, site.end()
            ):
                yield _from_tissue(start, site, part)
    else:
        for header in _headers(text):
            yield _from_header(header.start(), header, "unmarked")


def _from_tissue(start: int, tissue: re.Match[str], part: str) -> Candidate:
    if tissue["bowel"]:
        site = "bowel"
    elif tissue["liver"]:
        site = "liver"
    else:
        raw = tissue["other"].casefold()
        site = "node" if "node" in raw else "margin"
    return _specimen_entity(start, tissue.end(), site, part)


def _from_header(start: int, header: re.Match[str], part: str) -> Candidate:
    for group, fixed_site in (
        ("bowel_first", "bowel"),
        ("bowel_last", "bowel"),
        ("bowel_proc", "bowel"),
        ("liver_first", "liver"),
        ("liver_last", "liver"),
        ("liver_proc", "liver"),
    ):
        if header[group]:
            return _specimen_entity(start, header.end(group), fixed_site, part)
    group = "other_first" if header["other_first"] else "other_last"
    raw = header[group].casefold()
    site = "node" if "node" in raw else "margin"
    return _specimen_entity(start, header.end(group), site, part)


def _specimen_entity(start: int, end: int, site: str, part: str) -> Candidate:
    return Candidate(
        span=Span(start=start, end=end),
        entity=Specimen(part=part, site=site),
        detector="specimen-v4",
    )


def specialized(text: str, *, pathology: bool) -> Iterator[Candidate]:
    values = tuple(_values(text))
    yield from values
    numeric_starts = {v.span.start for v in values}
    for m in _DATE.finditer(text):
        if m.start() in numeric_starts or (
            len(m[0]) == 4 and _NON_YEAR.search(text, max(0, m.start() - 64), m.start())
        ):
            continue
        if len(m[0]) > 4:
            try:
                date.fromisoformat(m[0])
            except ValueError:
                continue
        yield Candidate(
            span=Span(start=m.start(), end=m.end()),
            entity=Temporal(name="year" if len(m[0]) == 4 else "date"),
            detector="calendar-v1",
        )
    for m in _SEGMENT.finditer(text):
        segment = (m[1] or m[2]).upper()
        if segment in {"I", "II", "III", "IV", "V", "VI", "VII", "VIII"}:
            yield Candidate(
                span=Span(start=m.start(), end=m.end()),
                entity=Anatomy(site="liver", segment=segment),
                detector="segment-v1",
            )
    if pathology:
        yield from _specimens(text)


class Suppressed(Record):
    candidate: Candidate
    reason: Literal["partial_token", "less_specific"]


class Recognition(Record):
    """Pending alternatives remain addressable, but reviews block their use in facts."""

    mentions: tuple[Mention, ...]
    reviews: tuple[Review, ...]
    suppressed: tuple[Suppressed, ...]


def _position(c: Candidate):
    return c.span.start, -c.span.end


def partial_word(text: str, offset: int) -> bool:
    def word(ch):
        return ch.isalnum() or ch == "_"

    return 0 < offset < len(text) and word(text[offset - 1]) and word(text[offset])


def _refines(outer: Entity, inner: Entity) -> bool:
    if not isinstance(outer, Anatomy) or not isinstance(inner, Anatomy):
        return False
    return (
        outer == inner
        or (outer.site == "sigmoid_colon" and inner.site == "colon")
        or (
            outer.segment is not None
            and inner.site == "liver"
            and inner.segment is None
        )
    )


def _overlaps(hits):
    """Sorted by start, longest first at a shared start. Touching is disjoint."""
    active = []
    for i, current in enumerate(hits):
        active = [j for j in active if hits[j].span.end > current.span.start]
        for j in active:
            yield j, i
        active.append(i)


def _merge(mid: str, group: list[Candidate]) -> Mention:
    # Preserve the precision read from the text when another detector rounds
    # trailing zeros. This preference only applies after numeric equality.
    first = next((c for c in group if c.detector == "scalar-v1"), group[0])
    boxes = {box for c in group for box in c.span.boxes}
    ordered = sorted(boxes, key=lambda b: (b.page, b.top, b.left, b.bottom, b.right))
    return Mention(
        id=mid,
        span=Span(start=first.span.start, end=first.span.end, boxes=tuple(ordered)),
        entity=first.entity,
        detectors=tuple(sorted({c.detector for c in group})),
    )


def _compatible(specimen: Specimen, anatomy: Anatomy) -> bool:
    if specimen.site == "bowel":
        return anatomy.site in {
            "bowel",
            "colon",
            "sigmoid_colon",
            "colorectal",
            "rectum",
        }
    return specimen.site == anatomy.site


def resolve(text: str, candidates: Iterable[Candidate]) -> Recognition:
    """Resolve candidates for one immutable text revision, independent of detector order."""
    by_identity = {}
    suppressed = []
    for c in sorted(
        candidates,
        key=lambda c: (
            *_position(c),
            c.entity.model_dump_json(),
            c.detector,
            c.span.model_dump_json(),
        ),
    ):
        if c.span.end > len(text):
            raise ValueError("span outside source text")
        if partial_word(text, c.span.start) or partial_word(text, c.span.end):
            suppressed.append(Suppressed(candidate=c, reason="partial_token"))
        else:
            by_identity.setdefault((_position(c), c.entity), []).append(c)

    groups = list(by_identity.values())
    representatives = [g[0] for g in groups]
    redundant = set()
    for i, j in _overlaps(representatives):
        outer, inner = representatives[i], representatives[j]
        if (
            outer.span.end >= inner.span.end
            and _position(outer) != _position(inner)
            and _refines(outer.entity, inner.entity)
        ):
            redundant.add(j)

    mentions = []
    for i, group in enumerate(groups):
        if i in redundant:
            suppressed.extend(
                Suppressed(candidate=c, reason="less_specific") for c in group
            )
        else:
            mentions.append(_merge(f"m{len(mentions) + 1}", group))

    pending = set()
    for i, j in _overlaps(mentions):
        outer, inner = mentions[i], mentions[j]
        if (
            outer.span.start == inner.span.start
            and outer.span.end == inner.span.end
            and isinstance(inner.entity, Specimen)
        ):
            outer, inner = inner, outer
        if (
            isinstance(outer.entity, Specimen)
            and outer.span.end >= inner.span.end
            and (
                (
                    isinstance(inner.entity, Anatomy)
                    and _compatible(outer.entity, inner.entity)
                )
                or (
                    any(d.startswith("specimen-") for d in outer.detectors)
                    and isinstance(inner.entity, Procedure)
                    and inner.entity.name in {"biopsy", "resection"}
                    and text[inner.span.start : inner.span.end].casefold()
                    == inner.entity.name
                )
            )
        ):
            continue
        pending.update((i, j))
    reviews = []
    for i, m in enumerate(mentions):
        if i in pending:
            reviews.append(Review(focus=m.id, reason="uncertain_context"))
        elif isinstance(m.entity, Measurement) and m.entity.unit is None:
            reviews.append(Review(focus=m.id, reason="unknown_unit"))
    return Recognition(
        mentions=tuple(mentions), reviews=tuple(reviews), suppressed=tuple(suppressed)
    )


def recognize(
    text: str, source: Source, *, ocr: bool = False, extra: Iterable[Candidate] = ()
) -> Recognition:
    """Supply one exact source text. For pathology, use the selected diagnosis region."""
    if len(text) != source.text_length:
        raise ValueError("source text length mismatch")
    hits = chain(
        dictionary(text, tokenize(text), ocr=ocr or source.kind == "ocr"),
        specialized(text, pathology=source.kind == "pathology"),
        extra,
    )
    return resolve(text, hits)
